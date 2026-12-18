"""Exit codes and error types shared by every generator module.

Exit-code contract for the new commands (`init`, `generate`):

    0  success, or a clean `--check`
    1  drift detected under `--check`
    2  invalid input or usage
    3  blocked writes, missing runtime, or I/O failures

Legacy `install.sh` and `setup.sh` exit codes are untouched by this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence

EXIT_OK = 0
EXIT_DRIFT = 1
EXIT_USAGE = 2
EXIT_BLOCKED = 3


@dataclass(frozen=True)
class Diagnostic:
    """One reportable input problem.

    source   -- filename or CLI argument the value came from
    path     -- dotted field path, e.g. ``workflows.shared-local``
    value    -- offending value, already rendered as text
    allowed  -- permitted values, when the set is closed
    hint     -- a suggested fix the user can act on
    message  -- one-line description of what is wrong
    """

    message: str
    source: Optional[str] = None
    path: Optional[str] = None
    value: Optional[str] = None
    allowed: Sequence[str] = field(default_factory=tuple)
    hint: Optional[str] = None

    def render(self) -> str:
        parts: List[str] = []
        where = self.source or "input"
        if self.path:
            where = f"{where}: {self.path}"
        parts.append(f"{where}: {self.message}")
        if self.value is not None:
            parts.append(f"  value:   {self.value}")
        if self.allowed:
            parts.append("  allowed: " + ", ".join(self.allowed))
        if self.hint:
            parts.append(f"  fix:     {self.hint}")
        return "\n".join(parts)


class GeneratorError(Exception):
    """Base class. ``exit_code`` is what the CLI returns."""

    exit_code = EXIT_BLOCKED

    def __init__(self, message: str = "", diagnostics: Optional[Sequence[Diagnostic]] = None):
        super().__init__(message)
        self.diagnostics: List[Diagnostic] = list(diagnostics or [])

    def render(self) -> str:
        lines = [d.render() for d in self.diagnostics]
        text = str(self)
        if text:
            lines.insert(0, text)
        return "\n".join(lines)


class UsageError(GeneratorError):
    """Invalid input or usage: exit 2. Raised before any write."""

    exit_code = EXIT_USAGE


class BlockedError(GeneratorError):
    """Blocked write, unsafe overwrite, missing runtime, or I/O failure: exit 3."""

    exit_code = EXIT_BLOCKED
