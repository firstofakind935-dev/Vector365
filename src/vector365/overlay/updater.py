"""Built-in updater: finds a newer release on GitHub and installs it.

Flow: check() asks the GitHub API for the latest release of this repo. If its version
is newer than ours and it carries the installer (vector365-setup-X.Y.Z.exe), the app
offers it. download() fetches the installer into %TEMP% (checking size and, when GitHub
gives one, the SHA-256 digest), then install() starts it silently and the app quits:
Inno Setup closes the old app, replaces the files and starts the new one.

Only installers attached to releases of this repository are ever used. Running from
source (not the installed exe) there's nothing to replace, so the app just links to
the release page.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from vector365 import __version__

REPO = "firstofakind935-dev/Vector365"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
ASSET_NAME = re.compile(r"^vector365-setup-(\d+\.\d+\.\d+)\.exe$")
USER_AGENT = "vector365-updater"
CHECK_EVERY_S = 6 * 3600


def parse_version(text: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    return tuple(int(g) for g in m.groups()) if m else None   # type: ignore[return-value]


@dataclass(frozen=True)
class Release:
    version: str          # "1.1.0"
    page: str             # release page on GitHub
    url: str              # installer download
    size: int
    sha256: str | None    # hex, when GitHub reports a digest
    notes: str


def pick_release(data: dict, current: str = __version__) -> Release | None:
    """The release in a GitHub API response if it's newer than `current` and has our
    installer; otherwise None."""
    if data.get("draft") or data.get("prerelease"):
        return None
    version = parse_version(str(data.get("tag_name", "")))
    have = parse_version(current)
    if version is None or have is None or version <= have:
        return None
    for asset in data.get("assets") or []:
        m = ASSET_NAME.match(str(asset.get("name", "")))
        url = str(asset.get("browser_download_url", ""))
        if not m or parse_version(m.group(1)) != version or not url.startswith(DOWNLOAD_PREFIX):
            continue
        digest = str(asset.get("digest") or "")
        sha = digest[len("sha256:"):].lower() if digest.startswith("sha256:") else None
        return Release(".".join(map(str, version)), str(data.get("html_url", "")), url,
                       int(asset.get("size") or 0), sha, str(data.get("body") or ""))
    return None


def _get(url: str, timeout: float):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout)


def check(timeout: float = 10.0, fetch=_get) -> Release | None:
    """Newer release, or None (also when GitHub can't be reached)."""
    try:
        with fetch(LATEST_URL, timeout) as resp:
            return pick_release(json.load(resp))
    except Exception:
        return None


class DownloadError(Exception):
    pass


def download(release: Release, dest_dir: str | os.PathLike | None = None,
             progress: Callable[[int, int], None] | None = None, fetch=_get) -> Path:
    """Fetch the installer; returns its path. Raises DownloadError if it's incomplete or
    doesn't match GitHub's checksum (the partial file is removed)."""
    if not release.url.startswith(DOWNLOAD_PREFIX):
        raise DownloadError("not a vector365 release download")
    folder = Path(dest_dir or tempfile.gettempdir()) / "vector365-update"
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / f"vector365-setup-{release.version}.exe"
    part = final.with_suffix(".part")
    sha = hashlib.sha256()
    done = 0
    try:
        with fetch(release.url, 30.0) as resp, open(part, "wb") as out:
            total = release.size or int(resp.headers.get("Content-Length") or 0)
            while chunk := resp.read(256 * 1024):
                out.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if release.size and done != release.size:
            raise DownloadError(f"download incomplete ({done} of {release.size} bytes)")
        if release.sha256 and sha.hexdigest() != release.sha256:
            raise DownloadError("download doesn't match GitHub's checksum")
        part.replace(final)
        return final
    except DownloadError:
        part.unlink(missing_ok=True)
        raise
    except Exception as e:
        part.unlink(missing_ok=True)
        raise DownloadError(f"download failed: {e}") from e


def can_self_update() -> bool:
    """Only the installed exe can replace itself."""
    return bool(getattr(sys, "frozen", False)) and sys.platform == "win32"


def install_command(installer: Path) -> list[str]:
    # /SILENT: a progress window only, no questions. The installer closes this app,
    # replaces the files and starts the new version (see packaging/vector365.iss).
    return [str(installer), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"]


def install(installer: Path) -> None:
    """Start the installer detached; the caller quits the app straight after."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(install_command(installer), creationflags=flags, close_fds=True)


class Updates:
    """Background check/download for the UI, which polls `state` from its timer.
    States: idle -> available (release) -> downloading (progress 0-1) -> ready (installer
    path) | failed (error). Network work runs on short-lived threads; nothing blocks the UI."""

    def __init__(self, check_fn=check, download_fn=download) -> None:
        import threading
        self._lock = threading.Lock()
        self._check_fn, self._download_fn = check_fn, download_fn
        self.state = "idle"
        self.release: Release | None = None
        self.progress = 0.0
        self.installer: Path | None = None
        self.error = ""

    def _run(self, fn) -> None:
        import threading
        threading.Thread(target=fn, daemon=True, name="vector365-update").start()

    def start_check(self) -> None:
        with self._lock:
            if self.state not in ("idle", "available", "failed"):
                return

        def work():
            found = self._check_fn()
            with self._lock:
                if found is not None and self.state in ("idle", "available", "failed"):
                    self.release, self.state = found, "available"
        self._run(work)

    def start_download(self) -> None:
        with self._lock:
            if self.release is None or self.state not in ("available", "failed"):
                return
            self.state, self.progress, self.error = "downloading", 0.0, ""
            release = self.release

        def on_progress(done: int, total: int) -> None:
            self.progress = done / total if total else 0.0

        def work():
            try:
                path = self._download_fn(release, progress=on_progress)
            except DownloadError as e:
                with self._lock:
                    self.state, self.error = "failed", str(e)
                return
            with self._lock:
                self.state, self.installer = "ready", path
        self._run(work)
