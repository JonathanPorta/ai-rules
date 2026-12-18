"""Refuse a consumer file that is not a regular file before it is opened.

Opening a FIFO for reading blocks until a writer appears, and reading a device
or socket is never what the generator wants, so every consumer-side read of a
config or manifest goes through ``require_regular`` first. A symlink to a
regular file passes (``stat`` follows it); the rules about symlinked
destinations are enforced by the planner, not here.
"""

from __future__ import annotations

import os
import stat
from typing import Optional

from .errors import BlockedError

_KINDS = (
    (stat.S_ISFIFO, "FIFO (named pipe)"),
    (stat.S_ISSOCK, "socket"),
    (stat.S_ISCHR, "character device"),
    (stat.S_ISBLK, "block device"),
    (stat.S_ISDIR, "directory"),
)


def kind_name(mode: int) -> str:
    for test, name in _KINDS:
        if test(mode):
            return name
    return "special file"


def special_kind(path: str) -> Optional[str]:
    """The type name of ``path`` when it exists and is neither regular nor a directory, else ``None``."""
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return None
    if stat.S_ISREG(mode) or stat.S_ISDIR(mode):
        return None
    return kind_name(mode)


def require_regular(path: str, label: str) -> None:
    """Raise ``BlockedError`` (exit 3) when ``path`` exists and is not a regular file. A missing path passes through
    as ``FileNotFoundError`` so callers keep their own handling."""
    mode = os.stat(path).st_mode
    if not stat.S_ISREG(mode):
        raise BlockedError("cannot read %s: it is a %s, not a regular file; nothing was changed. "
                           "Move it aside, then rerun generate" % (label, kind_name(mode)))
