"""Discord login from the overlay (spec 4.1).

`LoginListener` opens a one-shot HTTP listener on 127.0.0.1 at a free port. The
browser goes to the relay's /auth/login?port=N; after Discord, the relay redirects
the browser to http://127.0.0.1:N/callback?token=... and the listener hands the
token back. `dev_login` asks a dev-mode relay for a token directly (playtesting).
"""
from __future__ import annotations

import json
import threading
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

_DONE_PAGE = (b"<!doctype html><meta charset=utf-8><title>vector365</title>"
              b"<body style='font-family:sans-serif;background:#1e1f22;color:#eee;text-align:center;padding-top:15%'>"
              b"<h2>Logged in to vector365</h2><p>You can close this tab and go back to the overlay.</p>")


class LoginListener:
    def __init__(self) -> None:
        self.token: str | None = None
        self._got = threading.Event()
        listener = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 (http.server API)
                url = urllib.parse.urlparse(self.path)
                token = urllib.parse.parse_qs(url.query).get("token", [""])[0]
                if url.path != "/callback" or not token:
                    self.send_response(404)
                    self.end_headers()
                    return
                listener.token = token
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(_DONE_PAGE)
                listener._got.set()

            def log_message(self, *args):  # keep the token out of the console
                pass

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def login_url(self, relay_url: str) -> str:
        return f"{relay_url.rstrip('/')}/auth/login?port={self.port}"

    def open_browser(self, relay_url: str) -> None:
        webbrowser.open(self.login_url(relay_url))

    def wait(self, timeout: float | None = None) -> str | None:
        self._got.wait(timeout)
        return self.token

    @property
    def done(self) -> bool:
        return self._got.is_set()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def dev_login(relay_url: str, name: str, role: str, discord_id: str | None = None) -> str:
    """Token from a relay started with RELAY_DEV_AUTH=1. Raises OSError if unavailable."""
    query = urllib.parse.urlencode({"discord_id": discord_id or f"dev-{name.lower()}", "name": name, "role": role})
    with urllib.request.urlopen(f"{relay_url.rstrip('/')}/auth/dev-token?{query}", timeout=5) as resp:
        return json.load(resp)["token"]
