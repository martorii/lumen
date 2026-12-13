from __future__ import annotations

import argparse
import os
import secrets
import socket
from pathlib import Path

import uvicorn

from .app import HOST, create_app
from .db import DEFAULT_DATA_DIR, Database
from .doctor import run_doctor
from .opener import Opener, SystemOpener
from .settings import SettingsStore


def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])


def main(argv: list[str] | None = None, opener: Opener | None = None) -> None:
    parser = argparse.ArgumentParser(prog="lumen")
    parser.add_argument("--dev", action="store_true", help="allow the Vite dev origin")
    parser.add_argument("command", nargs="?", choices=["doctor"], help="run a diagnostic")
    parser.add_argument("--port", type=int, default=int(os.environ.get("LUMEN_PORT", "0")))
    args = parser.parse_args(argv)
    data_dir = Path(os.environ.get("LUMEN_DATA_DIR") or DEFAULT_DATA_DIR)

    if args.command == "doctor":
        raise SystemExit(run_doctor(SettingsStore.open(data_dir).load()))

    dev = args.dev and os.environ.get("LUMEN_DEV") == "1"
    port = args.port or free_port()
    token = os.environ.get("LUMEN_TOKEN") or secrets.token_urlsafe(32)
    url = f"http://{HOST}:{port}/?token={token}"
    print(f"Lumen is running at {url}", flush=True)
    system_opener = opener or SystemOpener()
    if os.environ.get("LUMEN_NO_BROWSER") != "1":
        system_opener.open_url(url)
    app = create_app(token, port, dev, database=Database(data_dir), opener=system_opener)
    uvicorn.run(app, host=HOST, port=port, log_level="warning")
