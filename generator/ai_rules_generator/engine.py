"""THE SEAM between input handling and rendering/writing.

``run_engine`` renders the expected file map, plans the change against the
old manifest and the disk (``plan.py``) and either previews, checks or applies
it (``apply.py``, manifest last). The CLI validates everything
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
import os
import shlex
from pathlib import Path
from typing import Any, Optional, TextIO

from .apply import execute, recover
from .errors import EXIT_BLOCKED, EXIT_DRIFT, EXIT_OK, BlockedError
from .manifest import JOURNAL_REL, load_manifest
from .plan import UNCHANGED, Plan, build_plan
from .render import render


@dataclass(frozen=True)
class ConfigSave:
    """A config file to save with the outputs (``init`` only)."""

    path: Path
    content: str
    existed: bool


def repair_command(consumer_root: Path, package_root: Path) -> str:
    installed = (Path(consumer_root) / ".ai-rules").resolve()
    if Path(package_root).resolve() == installed:
        return ".ai-rules/install.sh generate"
    return "%s generate" % shlex.quote(str(Path(package_root).resolve() / "install.sh"))


def _summary(plan: Plan, verb: str) -> str:
    counts = {"create": 0, "update": 0, "remove": 0, "unchanged": 0, "release": 0}
    for a in plan.actions:
        if a.action == UNCHANGED:
            counts["unchanged"] += 1
        elif a.action == "create":
            counts["create"] += 1
        elif a.action in ("update", "adopt", "insert", "retarget", "replace"):
            counts["update"] += 1
        elif a.action == "remove":
            counts["remove"] += 1
        elif a.action == "release":
            counts["release"] += 1
    names = ("created", "updated", "removed") if not verb else ("would create", "would update", "would remove")
    text = "%s %d, %s %d, %s %d, unchanged %d" % (
        names[0], counts["create"], names[1], counts["update"], names[2], counts["remove"], counts["unchanged"])
    if counts["release"]:
        text += ", released %d" % counts["release"]
    return text


def _conflict_lines(plan: Plan) -> str:
    return "".join("  %s: %s\n" % (a.path, a.reason) for a in plan.conflicts)


def run_engine(mode: str, *, catalog: Any, resolved: Any, consumer_root: Path, package_root: Path,
               config_save: Optional[ConfigSave] = None, stdout: TextIO, stderr: TextIO) -> int:
    root = str(consumer_root)
    desired = render(catalog, Path(package_root), resolved.config)
    old = load_manifest(Path(consumer_root))
    journal = os.path.lexists(os.path.join(root, JOURNAL_REL))
    if mode == "apply":
        recover(root, stderr)
        old = load_manifest(Path(consumer_root))
        journal = False
    force_copy = os.environ.get("AI_RULES_FORCE_COPY_FALLBACK") == "1"
    plan = build_plan(Path(consumer_root), desired, old, config_save, package_root=Path(package_root),
                      config=resolved.config, force_copy=force_copy)

    if mode == "dry-run":
        if journal:
            stderr.write("notice: an interrupted generate left %s; apply will complete or report it\n" % JOURNAL_REL)
        preview = plan.render_preview()
        stdout.write(preview if preview else "no changes\n")
        stdout.write(_summary(plan, "dry-run") + "\n")
        if plan.conflicts:
            stderr.write("blocked: apply would refuse these paths; nothing is overwritten:\n" + _conflict_lines(plan))
            return EXIT_BLOCKED
        return EXIT_OK

    if mode == "check":
        drift = plan.drifted
        if not drift and not journal:
            stdout.write("ok: generated files, managed blocks, links and manifest match the config\n")
            return EXIT_OK
        stdout.write("drift detected:\n")
        if journal:
            stdout.write("  %s: an interrupted generate left a journal [apply reports recovery steps]\n" % JOURNAL_REL)
        for a in drift:
            if a.kind == "config":
                continue
            flag = " [blocked on apply]" if a.action == "conflict" else ""
            stdout.write("  %s: %s - %s%s\n" % (a.path, a.action, a.reason, flag))
        stdout.write("repair: %s\n" % repair_command(Path(consumer_root), Path(package_root)))
        return EXIT_DRIFT

    if mode != "apply":
        raise BlockedError("unknown engine mode %r" % mode)
    if plan.conflicts:
        stderr.write("blocked: refusing to write; nothing was changed. These paths cannot be updated safely:\n"
                     + _conflict_lines(plan))
        return EXIT_BLOCKED
    for a in plan.actions:
        if a.action == "release":
            stderr.write("notice: %s is no longer managed and was left in place\n" % a.path)
    counts = execute(plan, root, stderr)
    line = "created %d, updated %d, removed %d, unchanged %d" % (
        counts["created"], counts["updated"], counts["removed"], counts["unchanged"])
    if counts.get("released"):
        line += ", released %d" % counts["released"]
    stdout.write(line + "\n")
    return EXIT_OK
