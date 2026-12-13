"""Things that touch the OS sit behind an interface so tests never open real windows."""

from __future__ import annotations

import webbrowser
from typing import Protocol


class Opener(Protocol):
    def open_url(self, url: str) -> None: ...


class SystemOpener:
    def open_url(self, url: str) -> None:
        webbrowser.open(url)
