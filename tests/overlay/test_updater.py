import hashlib
import io
import json
import tomllib
from contextlib import contextmanager
from pathlib import Path

import pytest

import vector365
from vector365.overlay import updater
from vector365.overlay.updater import DownloadError, Release, check, download, parse_version, pick_release

URL = "https://github.com/firstofakind935-dev/Vector365/releases/download/v1.2.0/vector365-setup-1.2.0.exe"


def api(tag="v1.2.0", name="vector365-setup-1.2.0.exe", url=URL, size=100, digest=None, **extra):
    asset = {"name": name, "browser_download_url": url, "size": size}
    if digest:
        asset["digest"] = digest
    return {"tag_name": tag, "html_url": "https://github.com/x/releases/tag/" + tag, "body": "notes",
            "draft": False, "prerelease": False, "assets": [asset], **extra}


def test_version_matches_pyproject():
    data = tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
    assert vector365.__version__ == data["project"]["version"]


def test_parse_version():
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert parse_version("1.10.0") > parse_version("1.9.9")
    assert parse_version("v1.2") is None and parse_version("latest") is None


def test_newer_release_with_installer_is_offered():
    r = pick_release(api(digest="sha256:ABC"), current="1.0.0")
    assert r == Release("1.2.0", "https://github.com/x/releases/tag/v1.2.0", URL, 100, "abc", "notes")


@pytest.mark.parametrize("data", [
    api(tag="v1.0.0", name="vector365-setup-1.0.0.exe"),                      # same version
    api(tag="v0.9.0", name="vector365-setup-0.9.0.exe"),                      # older
    api(name="vector365-1.2.0.zip"),                                          # no installer
    api(name="vector365-setup-1.1.0.exe"),                                    # installer of another version
    api(url="https://evil.example/vector365-setup-1.2.0.exe"),                # not from this repo
    api(draft=True), api(prerelease=True),
    {"message": "API rate limit exceeded"},
])
def test_nothing_offered(data):
    assert pick_release(data, current="1.0.0") is None


@contextmanager
def fake_resp(body: bytes, headers=None):
    r = io.BytesIO(body)
    r.headers = headers or {}
    yield r


def test_check_reads_github_and_survives_errors():
    def fetch(url, timeout):
        assert url == updater.LATEST_URL
        big = "https://github.com/firstofakind935-dev/Vector365/releases/download/v99.0.0/vector365-setup-99.0.0.exe"
        return fake_resp(json.dumps(api(tag="v99.0.0", name="vector365-setup-99.0.0.exe", url=big)).encode())
    assert check(fetch=fetch, timeout=1).version == "99.0.0"

    def broken(url, timeout):
        raise OSError("offline")
    assert check(fetch=broken) is None


def test_download_checks_size_and_checksum(tmp_path):
    body = b"x" * 1000
    good = Release("1.2.0", "", URL, len(body), hashlib.sha256(body).hexdigest(), "")
    seen = []
    path = download(good, tmp_path, progress=lambda d, t: seen.append((d, t)),
                    fetch=lambda url, timeout: fake_resp(body))
    assert path.read_bytes() == body and path.name == "vector365-setup-1.2.0.exe"
    assert seen[-1] == (1000, 1000)

    bad_sum = Release("1.2.0", "", URL, len(body), "0" * 64, "")
    with pytest.raises(DownloadError, match="checksum"):
        download(bad_sum, tmp_path / "b", fetch=lambda url, timeout: fake_resp(body))
    assert not list((tmp_path / "b" / "vector365-update").iterdir())     # partial file removed

    short = Release("1.2.0", "", URL, 2000, None, "")
    with pytest.raises(DownloadError, match="incomplete"):
        download(short, tmp_path / "c", fetch=lambda url, timeout: fake_resp(body))


def test_download_refuses_other_hosts(tmp_path):
    with pytest.raises(DownloadError):
        download(Release("1.2.0", "", "https://evil.example/x.exe", 1, None, ""), tmp_path,
                 fetch=lambda url, timeout: fake_resp(b"x"))


def test_install_command_is_silent():
    cmd = updater.install_command(Path("C:/t/vector365-setup-1.2.0.exe"))
    assert cmd[0].endswith("vector365-setup-1.2.0.exe") and "/SILENT" in cmd and "/CLOSEAPPLICATIONS" in cmd


def _wait(cond, timeout=2.0):
    import time
    end = time.time() + timeout
    while time.time() < end and not cond():
        time.sleep(0.01)
    assert cond()


def test_updates_check_download_ready(tmp_path):
    rel = Release("9.0.0", "", URL, 3, None, "")
    up = updater.Updates(check_fn=lambda: rel,
                         download_fn=lambda r, progress: (progress(3, 3), tmp_path / "setup.exe")[1])
    up.start_download()                       # nothing found yet: ignored
    assert up.state == "idle"
    up.start_check()
    _wait(lambda: up.state == "available")
    assert up.release == rel
    up.start_download()
    _wait(lambda: up.state == "ready")
    assert up.installer == tmp_path / "setup.exe" and up.progress == 1.0


def test_updates_failed_download_can_retry():
    rel = Release("9.0.0", "", URL, 3, None, "")
    calls = []

    def dl(r, progress):
        calls.append(1)
        raise DownloadError("download doesn't match GitHub's checksum")
    up = updater.Updates(check_fn=lambda: rel, download_fn=dl)
    up.start_check()
    _wait(lambda: up.state == "available")
    up.start_download()
    _wait(lambda: up.state == "failed")
    assert "checksum" in up.error
    up.start_download()
    _wait(lambda: len(calls) == 2)


def test_no_release_stays_idle():
    up = updater.Updates(check_fn=lambda: None)
    up.start_check()
    import time
    time.sleep(0.05)
    assert up.state == "idle" and up.release is None
