"""Run the relay:  python -m vector365.relay   (listens on $PORT, default 8000)."""
import logging
import os

import uvicorn

from .app import create_app


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # access_log off: websocket URLs carry the login token, which must not end up in logs.
    uvicorn.run(create_app(), host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")),
                access_log=False)


if __name__ == "__main__":
    main()
