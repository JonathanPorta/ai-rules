"""One writer per consumer repository: an advisory lock held on the consumer root directory itself.

The lock is a kernel ``flock`` on a read-only descriptor of the directory, so no file is created
(nothing can show up in ``git status`` or the manifest) and it vanishes with the process, however it
ends. Descriptors are close-on-exec, so child processes such as ``git`` never inherit it.
"""

from __future__ import annotations

import errno
import os
from contextlib import contextmanager
from typing import Iterator, TextIO

try:
    import fcntl
except ImportError:  # pragma: no cover - platforms without fcntl
    fcntl = None  # type: ignore[assignment]

NO_LOCK_WARNING = "warning: this filesystem does not support locking; overlapping runs are not prevented\n"
_WOULD_BLOCK = (errno.EAGAIN, errno.EWOULDBLOCK)


class Busy(Exception):
    """Another process holds the writer lock for this consumer."""


@contextmanager
def writer_lock(root: str, stderr: TextIO) -> Iterator[None]:
    """Hold the exclusive writer lock on ``root``; raise ``Busy`` at once if it is taken.

    Where locking is unavailable the run proceeds unlocked with one warning on ``stderr``.
    """
    fd = -1
    locked = False
    try:
        if fcntl is not None:
            try:
                fd = os.open(str(root), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except OSError as exc:
                if exc.errno in _WOULD_BLOCK:
                    raise Busy() from exc
        if not locked:
            stderr.write(NO_LOCK_WARNING)
        yield
    finally:
        if fd >= 0:
            os.close(fd)  # closing the descriptor releases the lock
