"""THE SEAM between input handling and rendering/writing.

This module is a stub. A later task replaces the body of ``run_engine`` with
the real renderer, change planner and applier. The CLI validates everything
(usage, root, config discovery, parsing, resolution, wizard answers and the
``init`` save rules) before calling it, so invalid input exits 2 before any
write. The caller prints the config diff for ``init``; the engine handles the
generated files and, in ``apply`` mode, saves ``config_save`` together with
them as one operation.

    run_engine(mode, *, catalog, resolved, consumer_root, package_root,
               config_save=None, stdout, stderr) -> int

``mode`` is ``"apply"``, ``"dry-run"`` or ``"check"``. The return value is the
process exit code (0 ok or clean check, 1 drift, 3 blocked).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, TextIO

from .errors import BlockedError


@dataclass(frozen=True)
class ConfigSave:
    """A config file to save with the outputs (``init`` only)."""

    path: Path
    content: str
    existed: bool


def run_engine(mode: str, *, catalog: Any, resolved: Any, consumer_root: Path, package_root: Path,
               config_save: Optional[ConfigSave] = None, stdout: TextIO, stderr: TextIO) -> int:
    raise BlockedError("rendering is not connected yet")
