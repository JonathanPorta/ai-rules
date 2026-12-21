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

from dataclasses import dataclass, field
import os
import re
import shlex
from pathlib import Path
from typing import Any, Optional, Sequence, TextIO

from .apply import execute, load_journal, recover
from .errors import EXIT_BLOCKED, EXIT_DRIFT, EXIT_OK, BlockedError
from .gitignored import warn_ignored
from .lock import Busy, Unavailable, writer_lock
from .manifest import JOURNAL_REL, MANIFEST_REL, load_manifest
from .plan import UNCHANGED, Plan, build_plan
from .render import ITEM_RE, render


@dataclass(frozen=True)
class ConfigSave:
    """A config file to save with the outputs (``init`` only)."""

    path: Path
    content: str
    existed: bool
    # Bytes of the existing file as init read them (None: the file did not exist). The save is
    # refused when the file no longer matches. Not part of equality.
    preimage: Optional[bytes] = field(default=None, compare=False)


@dataclass(frozen=True)
class ConfigInput:
    """The config file this run read (``content`` None: it did not exist). Checked at plan time and before writes."""

    path: Path
    content: Optional[bytes]
    link: Optional[str] = None  # the symlink target string when the config is reached through a symlink


def repair_command(consumer_root: Path, package_root: Path, options: Sequence[str] = ()) -> str:
    """The command that repairs drift. ``options`` are the input and root options the check ran with, repeated
    (shell-quoted, in the order given) so the repair applies the configuration that was checked. Without
    ``--project-root`` and without options the line is exactly ``<install.sh> generate``."""
    installed = (Path(consumer_root) / ".ai-rules").resolve()
    tail = "".join(" " + shlex.quote(option) for option in options)
    if Path(package_root).resolve() == installed and "--project-root" not in options:
        return ".ai-rules/install.sh generate" + tail  # relative: run from the consumer root
    return "%s generate%s" % (shlex.quote(str(Path(package_root).resolve() / "install.sh")), tail)


_OPTIONAL_HEADING_RE = re.compile(r"^##\s+Optional Rules\s*$", re.M)
_LIST_LABEL_RE = re.compile(r"^\s*\*\*(Available|Enabled):\*\*\s*$")


def legacy_optional_selection(package_root: Path) -> dict:
    """``{rule source: enabled}`` from the package ``AGENTS.md`` Optional Rules lists.

    Legacy forks chose optional rules by moving items between the Available
    and Enabled lists. Marker comment lines are ignored; a rule in neither
    list has no legacy selection.
    """
    try:
        text = (Path(package_root) / "AGENTS.md").read_text(encoding="utf-8")  # package-side read
    except (OSError, UnicodeDecodeError):
        return {}
    heading = _OPTIONAL_HEADING_RE.search(text)
    if heading is None:
        return {}
    section = text[heading.end():]
    nxt = re.search(r"^## ", section, re.M)
    if nxt:
        section = section[:nxt.start()]
    selection: dict = {}
    current = None
    for line in section.split("\n"):
        label = _LIST_LABEL_RE.match(line)
        if label:
            current = label.group(1) == "Enabled"
            continue
        match = ITEM_RE.match(line)
        if match and current is not None:
            selection[match.group(2)] = current
    return selection


def optional_rule_conflicts(catalog: Any, resolved: Any, package_root: Path) -> str:
    """A blocking message when the legacy lists and an implicit config value disagree, else ``""``."""
    legacy = legacy_optional_selection(package_root)
    problems = []
    for rule in catalog.rules:
        if rule.section != "optional" or rule.source not in legacy:
            continue
        key = "rules." + rule.id
        source = resolved.sources.get(key, "default")
        if source == "cli" or source == "interactive" or source.startswith("file:"):
            continue
        current = bool(resolved.config.get("rules", {}).get(rule.id))
        wanted = legacy[rule.source]
        if current == wanted:
            continue
        word = {True: "true", False: "false"}
        problems.append(
            "  %s: the legacy Optional Rules list in AGENTS.md has it %s, but the config (%s) would make it %s.\n"
            "    keep the legacy choice: add `%s: %s` under `rules:` in your config, or run with --set %s=%s\n"
            "    confirm the new value:  add `%s: %s` under `rules:` in your config, or run with --set %s=%s"
            % (rule.id, "enabled" if wanted else "available (off)", source, "enabled" if current else "off",
               rule.id, word[wanted], key, word[wanted], rule.id, word[current], key, word[current]))
    if not problems:
        return ""
    return ("the legacy Optional Rules selection in %s conflicts with the config; nothing was changed. "
            "Replacing the active route would silently change which optional rules apply:\n%s\n"
            "Choose explicitly for each rule above, then rerun generate."
            % (Path(package_root) / "AGENTS.md", "\n".join(problems)))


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
               config_save: Optional[ConfigSave] = None, stdout: TextIO, stderr: TextIO,
               config_input: Optional[ConfigInput] = None, repair_options: Sequence[str] = (), warn_ignored_paths: bool = True) -> int:
    if mode != "apply":
        return _run_engine(mode, catalog=catalog, resolved=resolved, consumer_root=consumer_root, package_root=package_root,
                           config_save=config_save, stdout=stdout, stderr=stderr, config_input=config_input,
                           repair_options=repair_options, warn_ignored_paths=warn_ignored_paths)
    # A writer owns the consumer from before crash recovery until everything is done, so a second
    # writer can never mistake a live run's journal for an interrupted one.
    try:
        with writer_lock(str(consumer_root)):
            return _run_engine(mode, catalog=catalog, resolved=resolved, consumer_root=consumer_root, package_root=package_root,
                               config_save=config_save, stdout=stdout, stderr=stderr, config_input=config_input,
                               repair_options=repair_options, warn_ignored_paths=warn_ignored_paths)
    except Busy:
        stderr.write("blocked: another ai-rules run is writing to this repository; nothing was changed. "
                     "Wait for it to finish, then run the command again.\n")
        return EXIT_BLOCKED
    except Unavailable as exc:
        stderr.write("blocked: cannot lock this repository for writing (%s); nothing was changed. "
                     "The filesystem may not support locks; run the command from a checkout on a local disk.\n" % exc.reason)
        return EXIT_BLOCKED


def _run_engine(mode: str, *, catalog: Any, resolved: Any, consumer_root: Path, package_root: Path,
                config_save: Optional[ConfigSave], stdout: TextIO, stderr: TextIO,
                config_input: Optional[ConfigInput], repair_options: Sequence[str], warn_ignored_paths: bool) -> int:
    root = str(consumer_root)
    desired = render(catalog, Path(package_root), resolved.config)
    old = load_manifest(Path(consumer_root), Path(package_root))
    journal = os.path.lexists(os.path.join(root, JOURNAL_REL))
    if journal and mode in ("dry-run", "check"):
        load_journal(root)  # an unusable journal is blocked (3), not reported as plain drift
    if mode == "apply":
        recover(root, stderr)
        old = load_manifest(Path(consumer_root), Path(package_root))
        journal = False
    if mode in ("apply", "dry-run") and old is None:
        clash = optional_rule_conflicts(catalog, resolved, Path(package_root))
        if clash:
            stderr.write("blocked: " + clash + "\n")
            return EXIT_BLOCKED
    force_copy = os.environ.get("AI_RULES_FORCE_COPY_FALLBACK") == "1"
    try:
        plan = build_plan(Path(consumer_root), desired, old, config_save, package_root=Path(package_root),
                          config=resolved.config, force_copy=force_copy, config_input=config_input)
    except OSError as exc:
        where = getattr(exc, "filename", None)
        raise BlockedError("cannot read %s: %s; nothing was changed. Fix its permissions or move it aside, "
                           "then rerun generate" % (os.path.relpath(where, root) if where and os.path.isabs(where)
                                                    else where or "a file in the consumer", exc.strerror or exc))

    managed = set(desired) | {MANIFEST_REL}
    if config_save is not None:
        managed.add(os.path.relpath(str(config_save.path), root))
    if warn_ignored_paths:
        warn_ignored(Path(consumer_root), managed, stderr)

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
            if plan.release_note:
                stderr.write("notice: the manifest was rendered by release %s and the installed package is %s; "
                             "nothing else differs (no action needed)\n" % plan.release_note)
            return EXIT_OK
        stdout.write("drift detected:\n")
        if journal:
            stdout.write("  %s: an interrupted generate left a journal [apply reports recovery steps]\n" % JOURNAL_REL)
        for a in drift:
            if a.kind == "config":
                continue
            flag = " [blocked on apply]" if a.action == "conflict" else ""
            stdout.write("  %s: %s - %s%s\n" % (a.path, a.action, a.reason, flag))
        stdout.write("repair: %s\n" % repair_command(Path(consumer_root), Path(package_root), repair_options))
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
