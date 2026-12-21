"""Warn when Git ignores a path the generator manages.

A global or repository ignore rule that covers a generated path leaves it out of
``git add``, so a fresh clone sees drift the author never does. The check is
advisory: it never raises and never changes an exit code.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Iterable, List, NamedTuple, TextIO

TROUBLESHOOTING_URL = "https://jonathanporta.github.io/ai-rules/troubleshooting/#ignored-path"


class IgnoredPath(NamedTuple):
    path: str
    source: str
    line: str
    pattern: str


def parse_check_ignore(output: bytes) -> List[IgnoredPath]:
    """Parse ``git check-ignore -v -z`` output; negated (``!``) matches are not ignored."""
    fields = output.split(b"\0")
    if fields and fields[-1] == b"":
        fields.pop()
    found: List[IgnoredPath] = []
    for i in range(0, len(fields) - len(fields) % 4, 4):
        source, line, pattern, path = (f.decode("utf-8", "replace") for f in fields[i:i + 4])
        if pattern.startswith("!"):
            continue
        found.append(IgnoredPath(path, source, line, pattern))
    return found


def ignored_paths(root: Path, paths: Iterable[str]) -> List[IgnoredPath]:
    """The given consumer-relative paths that Git ignores and does not track; ``[]`` when unknown."""
    names = sorted(set(paths))
    if not names:
        return []
    try:
        proc = subprocess.run(
            ["git", "check-ignore", "-v", "-z", "--stdin"], cwd=str(root),
            input="".join(n + "\0" for n in names).encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    if proc.returncode != 0:
        return []
    return parse_check_ignore(proc.stdout)


def warning_text(found: List[IgnoredPath]) -> str:
    if not found:
        return ""
    lines = ["warning: git ignores these generated paths, so a commit will leave them out:\n"]
    for item in found:
        lines.append("  %s  (%s:%s: %s)\n" % (item.path, item.source, item.line, item.pattern))
    lines.append("see %s\n" % TROUBLESHOOTING_URL)
    return "".join(lines)


def warn_ignored(root: Path, paths: Iterable[str], stderr: TextIO) -> None:
    """Write the warning to ``stderr`` when Git ignores any of ``paths``; never raises."""
    try:
        text = warning_text(ignored_paths(root, paths))
        if text:
            stderr.write(text)
    except Exception:  # advisory only: a failed check must not change the outcome
        pass
