"""Read consumer files without ever blocking on, or reading from, a special file.

Opening a FIFO for reading blocks until a writer appears, and reading a device
or socket is never what the generator wants. ``read_regular`` is the one way
the generator reads a consumer-side file: it opens the path nonblocking,
verifies the *opened descriptor* is a regular file, and reads from that
descriptor, so a file swapped for a FIFO between a check and the read cannot
hang the run. A symlink to a regular file passes by default (the open follows
it); the rules about symlinked destinations are enforced by the planner.

Package-side reads (templates, the catalog, ``.version``, the package
``AGENTS.md``) are not consumer inputs and are exempt; they are marked
``# package-side read`` where they happen.
"""

from __future__ import annotations

import errno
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


_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


def _refuse(label: str, mode: int) -> BlockedError:
    return BlockedError("cannot read %s: it is a %s, not a regular file; nothing was changed. "
                        "Move it aside, then rerun generate" % (label, kind_name(mode)))


def read_regular(path: str, *, follow_symlinks: bool = True, dir_fd: Optional[int] = None,
                 label: Optional[str] = None) -> bytes:
    """All bytes of the regular file at ``path``; ``BlockedError`` (exit 3) when it is any other kind of file.

    ``FileNotFoundError`` and other ``OSError`` values propagate for the caller's own handling. With
    ``follow_symlinks=False`` a symlink fails with ``ELOOP`` (``O_NOFOLLOW``).
    """
    path = str(path)
    flags = os.O_RDONLY | _O_NONBLOCK | _O_CLOEXEC | (0 if follow_symlinks else _O_NOFOLLOW)
    try:
        fd = os.open(path, flags, dir_fd=dir_fd) if dir_fd is not None else os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ENXIO:  # a socket (or a device without a backing object) cannot be opened
            try:
                mode = os.stat(path, dir_fd=dir_fd).st_mode if dir_fd is not None else os.stat(path).st_mode
            except OSError:
                raise exc
            if not stat.S_ISREG(mode):
                raise _refuse(label or path, mode)
        raise
    try:
        mode = os.fstat(fd).st_mode
        if not stat.S_ISREG(mode):
            raise _refuse(label or path, mode)
        chunks = []
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)
