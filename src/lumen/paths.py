"""The safety boundary: nothing outside an added root is ever read or changed."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

# Always hidden, in addition to every dotfile and the configurable names in Settings.
BUILTIN_IGNORED = frozenset({"node_modules", "__pycache__"})


class PathNotAllowed(Exception):
    """The path is outside every root, is hidden, or is not a valid path."""


def ignored_names(extra: str = "") -> frozenset[str]:
    extras = {name.strip() for name in extra.split(",") if name.strip()}
    return BUILTIN_IGNORED | extras


def is_ignored(name: str, ignore: frozenset[str]) -> bool:
    return name.startswith(".") or name in ignore


def safe_path(roots: Iterable[Path], raw: str, ignore: frozenset[str]) -> tuple[Path, Path]:
    """Resolve `raw` and return (resolved path, its root), or raise PathNotAllowed.

    The path is fully resolved (symlinks followed) before the containment check, so a symlink
    that points outside the root is rejected. `..` components are refused outright.
    """
    if not raw or "\0" in raw:
        raise PathNotAllowed("empty or invalid path")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise PathNotAllowed("path must be absolute")
    if ".." in candidate.parts:
        raise PathNotAllowed("'..' is not allowed")
    resolved = candidate.resolve(strict=False)
    for root in roots:
        if resolved == root or root in resolved.parents:
            hidden = [p for p in resolved.relative_to(root).parts if is_ignored(p, ignore)]
            if hidden:
                raise PathNotAllowed(f"'{hidden[0]}' is hidden")
            return resolved, root
    raise PathNotAllowed("path is outside every root")
