"""One writer per consumer repository: an advisory lock held on the consumer root directory itself.

The lock is a kernel ``flock`` on a read-only descriptor of the directory, so no file is created
(nothing can show up in ``git status`` or the manifest) and it vanishes with the process, however it
ends. Descriptors are close-on-exec, so child processes such as ``git`` never inherit it.

A run that cannot take the lock is refused: ``Busy`` when another writer holds it, ``Unavailable``
when the lock cannot be established at all (no ``flock``, an unopenable root, a filesystem without
lock support). The context manager never yields without holding the lock.
"""

from __future__ import annotations

import errno
import os
from contextlib import contextmanager
from typing import Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - platforms without fcntl
    fcntl = None  # type: ignore[assignment]

_WOULD_BLOCK = (errno.EAGAIN, errno.EWOULDBLOCK)


class Busy(Exception):
    """Another process holds the writer lock for this consumer."""


class Unavailable(Exception):
    """The writer lock cannot be established here; ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@contextmanager
def writer_lock(root: str) -> Iterator[None]:
    """Hold the exclusive writer lock on ``root``; raise ``Busy`` or ``Unavailable`` before yielding."""
    if fcntl is None:
        raise Unavailable("this platform has no flock")
    fd = -1
    try:
        try:
            fd = os.open(str(root), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in _WOULD_BLOCK:
                raise Busy() from exc
            raise Unavailable((os.strerror(exc.errno) if exc.errno else str(exc)).lower()) from exc
        yield
    finally:
        if fd >= 0:
            os.close(fd)  # closing the descriptor releases the lock
