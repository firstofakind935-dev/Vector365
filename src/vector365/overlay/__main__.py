"""Start the overlay.

    python -m vector365.overlay                       normal start (Discord login)
    python -m vector365.overlay --dev Tom controller  dev relay login (RELAY_DEV_AUTH=1 relays only)
    python -m vector365.overlay --relay http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import logging
import sys

from PyQt6.QtWidgets import QApplication, QMessageBox

from vector365.shared.world import World

from .app import LoginDialog, OverlayApp
from .login import dev_login
from .settings import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vector365")
    parser.add_argument("--relay", help="relay address, e.g. https://relay.example")
    parser.add_argument("--dev", nargs=2, metavar=("NAME", "ROLE"),
                        help="log in to a dev relay as NAME with ROLE (observer/controller/supervisor)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    qapp = QApplication(sys.argv[:1])
    qapp.setQuitOnLastWindowClosed(False)
    settings = Settings.load()
    if args.relay:
        settings.relay_url = args.relay.rstrip("/")

    def discord_login() -> str | None:
        dlg = LoginDialog(settings.relay_url)
        dlg.exec()
        return dlg.token

    def get_token() -> str | None:
        if args.dev:
            try:
                return dev_login(settings.relay_url, args.dev[0], args.dev[1])
            except OSError as e:
                QMessageBox.critical(None, "vector365", f"Couldn't get a dev login from {settings.relay_url}:\n{e}")
                return None
        return discord_login()

    token = settings.token if not args.dev and settings.token else get_token()
    if not token:
        return 1
    if not args.dev:
        settings.token = token
        settings.save()

    app = OverlayApp(qapp, settings, World.load(), token, relogin=get_token)
    app.start()
    return qapp.exec()


if __name__ == "__main__":
    sys.exit(main())
