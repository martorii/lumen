"""Things that touch the OS sit behind an interface so tests never open real windows."""

from __future__ import annotations

import subprocess
import webbrowser
from pathlib import Path
from typing import Protocol


class Opener(Protocol):
    def open_url(self, url: str) -> None: ...
    def open_path(self, path: Path) -> None: ...
    def reveal_path(self, path: Path) -> None: ...


class SystemOpener:
    def open_url(self, url: str) -> None:
        webbrowser.open(url)

    def open_path(self, path: Path) -> None:
        subprocess.run(["open", str(path)], check=False)

    def reveal_path(self, path: Path) -> None:
        subprocess.run(["open", "-R", str(path)], check=False)
