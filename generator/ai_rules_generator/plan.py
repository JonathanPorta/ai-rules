"""Change planning: old manifest x current disk x desired file map.

``build_plan`` is a pure read. Every path is validated independently of the
manifest (bounded to expected relative paths under the consumer, no symlinked
parents, no unexpected types, no duplicated markers). Each path gets one
action with a reason; ``conflict`` means apply would refuse to write.

Actions: create, update, unchanged, adopt, insert, retarget, replace, remove,
release, conflict.
"""

from __future__ import annotations

import difflib
import errno
import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import GENERATED_DIR
from .errors import BlockedError
from .safefile import read_regular
from .filemap import BlockEntry, FileMap, begin_marker, end_marker, render_block_text
from .markers import strip_markers
from .manifest import (
    JOURNAL_REL,
    MANIFEST_REL,
    Manifest,
    allowed_destination,
    build_manifest,
    is_release_tag,
    path_problem,
    sha256_bytes,
    source_version,
)

LEGACY_MARKER = "<!-- ai-rules-reference -->"
LEGACY_REFERENCE = ".ai-rules/AGENTS.md"
# An active reference to the legacy entry point: `.ai-rules/AGENTS.md`, but not `.ai-rules-generated/AGENTS.md` or
# a longer name that merely ends in it.
LEGACY_REFERENCE_RE = re.compile(r"(?<![\w-])" + re.escape(LEGACY_REFERENCE))
_REGION_BEGIN = "<!-- ai-rules:generated:begin"
_REGION_END = "<!-- ai-rules:generated:end"
LEGACY_NATIVE_TARGET = "../../.ai-rules/.github/agents/implementer-cloud.agent.md"
LEGACY_AGENT_SOURCE = ".github/agents/implementer-cloud.agent.md"
LEGACY_STUBS = {
    "claude": ("CLAUDE.md", "templates/platform-stubs/claude.md"),
    "cursor": (".cursor/rules/ai-rules.mdc", "templates/platform-stubs/cursor.mdc"),
    "windsurf": (".windsurf/rules/ai-rules.md", "templates/platform-stubs/windsurf.md"),
    "copilot": (".github/copilot-instructions.md", "templates/platform-stubs/copilot.md"),
    "amp": ("AGENTS.md", "templates/platform-stubs/amp.md"),
}
LEGACY_SKILL_DIRS = {".claude/skills": ("claude", "claude"), ".windsurf/skills": ("windsurf", "windsurf"),
                     ".github/skills": ("copilot", "copilot")}
SKILL_DIR_RE = re.compile(r"^\.(?:claude|windsurf|github)/skills$")

UNCHANGED = "unchanged"
CONFLICT = "conflict"
RELEASE = "release"


@dataclass
class Action:
    path: str
    kind: str  # file | block | symlink | copy | config | manifest
    action: str
    reason: str
    abs: str = ""
    old_bytes: Optional[bytes] = None
    new_bytes: Optional[bytes] = None
    old_link: Optional[str] = None
    new_link: Optional[str] = None
    mode: Optional[int] = None
    pre: str = "absent"
    delete: bool = False
    copy_source: Optional[str] = None  # desired path whose bytes back a fallback copy
    created_dirs_ok: bool = True

    @property
    def is_link_op(self) -> bool:
        return self.kind == "symlink" and self.action in ("create", "retarget", "replace")

    @property
    def writes(self) -> bool:
        return self.action not in (UNCHANGED, CONFLICT, RELEASE)


def fingerprint(path: str) -> str:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "absent"
    except NotADirectoryError:
        return "other"  # a parent is a file: nothing can exist here
    # any other OSError (permission, I/O) means "cannot tell": it propagates and the run is blocked (exit 3)
    if stat.S_ISLNK(st.st_mode):
        return "link:" + os.readlink(path)
    if stat.S_ISREG(st.st_mode):
        try:
            data = read_regular(path, follow_symlinks=False)  # nonblocking, verified on the descriptor
        except BlockedError:
            return "other"  # swapped for a FIFO, device or socket since the lstat
        except OSError as exc:
            if exc.errno == errno.ELOOP:  # swapped for a symlink since the lstat
                return "link:" + os.readlink(path)
            raise
        return "file:" + sha256_bytes(data)
    if stat.S_ISDIR(st.st_mode):
        return "dir"
    return "other"


def _dec(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def _enc(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


# ------------------------------------------------------------------ regions


def find_region(text: str, block_id: str) -> Tuple[str, Optional[Tuple[int, int]], str]:
    """``("none"|"ok"|"bad", span, detail)``; the span covers markers and trailing newline."""
    bm, em = begin_marker(block_id), end_marker(block_id)
    begins: List[int] = []
    ends: List[int] = []
    pos = 0
    for line in text.splitlines(True):
        stripped = line.strip()
        if stripped == bm:
            begins.append(pos)
        elif stripped == em:
            ends.append(pos + len(line))
        pos += len(line)
    total = text.count(bm) + text.count(em)
    if total == 0:
        return "none", None, ""
    if total != len(begins) + len(ends):
        return "bad", None, "a marker for %r is not alone on its line" % block_id
    if len(begins) != 1 or len(ends) != 1:
        return "bad", None, "%d begin and %d end markers for %r (expected exactly one pair)" % (
            len(begins), len(ends), block_id)
    if begins[0] >= ends[0]:
        return "bad", None, "the end marker for %r comes before its begin marker" % block_id
    return "ok", (begins[0], ends[0]), ""


def _normalize_region(region: str) -> str:
    return region.rstrip("\n") + "\n"


def frontmatter_end(text: str) -> int:
    """Offset just after a leading YAML frontmatter block, or 0."""
    if not (text.startswith("---\n") or text.startswith("---\r\n")):
        return 0
    pos = text.index("\n") + 1
    for line in text[pos:].splitlines(True):
        pos += len(line)
        if line.rstrip("\r\n") in ("---", "..."):
            return pos
    return 0


def _legacy_prefix_len(text: str, legacy: str) -> Optional[int]:
    stub = legacy.rstrip("\n")
    if stub and text.startswith(stub):
        rest = text[len(stub):]
        if rest == "" or rest.startswith("\n"):
            return len(stub)
    return None


def legacy_references(text: str, delimiter: str = "") -> List[Tuple[int, str]]:
    """``(line number, line)`` for every active legacy reference in the user's part of ``text``.

    One detector for selected and deselected platforms. A line counts when it carries the legacy marker, is the
    stub's closing delimiter line, or mentions ``.ai-rules/AGENTS.md``. Lines inside the generator's own managed
    block never count.
    """
    found: List[Tuple[int, str]] = []
    inside = False
    for number, line in enumerate(text.split("\n"), 1):
        if _REGION_BEGIN in line:
            inside = True
        if not inside and (LEGACY_MARKER in line or LEGACY_REFERENCE_RE.search(line)
                           or (delimiter.strip() and line.strip() == delimiter.strip())):
            found.append((number, line.rstrip("\r")))
        if inside and _REGION_END in line:
            inside = False
    return found


def _legacy_message(path: str, text: str, legacy: str) -> str:
    lines = text.split("\n")
    marker_line = next((i + 1 for i, l in enumerate(lines) if LEGACY_MARKER in l), 1)
    delimiter = [l for l in legacy.rstrip("\n").split("\n") if l.strip()][-1] if legacy.strip() else ""
    delim_line = next((i + 1 for i, l in enumerate(lines) if delimiter and l.strip() == delimiter.strip()), None)
    start = 1 if text.startswith("---") else marker_line
    span = "lines %d-%d" % (start, delim_line) if delim_line else "from line %d" % start
    return ("%s contains the legacy ai-rules stub (marker %s) but it was customized, so it cannot be adopted "
            "automatically. The customized legacy stub is %s. Delete those stub lines (keep your own text "
            "below them) or restore them exactly as the legacy setup wrote them, then rerun generate"
            % (path, LEGACY_MARKER, span))


# --------------------------------------------------------------------- plan


@dataclass
class Plan:
    root: str
    desired: FileMap
    config: Dict[str, Any]
    package_root: Path
    actions: List[Action] = field(default_factory=list)
    entries: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    preconditions: List[Tuple[str, str, str]] = field(default_factory=list)  # (abs path, rel path, expected state)
    release_note: Optional[Tuple[str, str]] = None  # (recorded, installed) when only the release tag differs

    @property
    def conflicts(self) -> List[Action]:
        return [a for a in self.actions if a.action == CONFLICT]

    @property
    def has_changes(self) -> bool:
        return any(a.action != UNCHANGED for a in self.actions)

    @property
    def drifted(self) -> List[Action]:
        return [a for a in self.actions if a.action != UNCHANGED]

    def manifest_bytes(self, outcomes: Optional[Dict[str, str]] = None, version: Optional[str] = None) -> bytes:
        """The manifest for the planned end state; ``outcomes`` maps a path to ``"copy"``."""
        entries = []
        for path, entry in self.entries.items():
            if outcomes and outcomes.get(path) == "copy":
                src = self.desired[path].fallback_copy_of
                entry = {"path": path, "kind": "copy", "sha256": sha256_bytes(self.desired[src].content),
                         "copy_of": src}
            entries.append(entry)
        return build_manifest(self.desired, self.config, self.package_root, entries, version)

    def render_preview(self) -> str:
        out: List[str] = []
        for a in self.actions:
            if a.action == UNCHANGED or a.kind == "config":
                continue
            out.append("## %s: %s (%s)\n" % (a.path, a.action, a.reason))
            if a.action == RELEASE:
                out.append("release: %s (left in place, no longer managed)\n" % a.path)
            elif a.action == CONFLICT:
                out.append("blocked: %s\n" % a.reason)
            elif a.action == "remove" and a.delete and a.old_link is None:
                out.append(unified(a.path, a.old_bytes, None))
            elif a.kind == "symlink":
                if a.old_link is not None and a.action == "remove":
                    out.append("unlink: %s -> %s\n" % (a.path, a.old_link))
                else:
                    if a.old_link is not None:
                        out.append("unlink: %s -> %s\n" % (a.path, a.old_link))
                    elif a.old_bytes is not None:
                        out.append("replace file: %s (%d bytes) with a link\n" % (a.path, len(a.old_bytes)))
                    out.append("link: %s -> %s\n" % (a.path, a.new_link))
            else:
                out.append(unified(a.path, a.old_bytes, a.new_bytes))
        return "".join(out)


def unified(path: str, old: Optional[bytes], new: Optional[bytes]) -> str:
    diff = difflib.unified_diff(
        _dec(old).splitlines(True) if old is not None else [],
        _dec(new).splitlines(True) if new is not None else [],
        fromfile="a/" + path if old is not None else "/dev/null",
        tofile="b/" + path if new is not None else "/dev/null",
    )
    return "".join(l if l.endswith("\n") else l + "\n" for l in diff)


def _parent_problem(root: str, rel: str) -> Optional[str]:
    current = root
    for part in rel.split("/")[:-1]:
        current = os.path.join(current, part)
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(st.st_mode):
            return "parent directory %s is a symlink" % os.path.relpath(current, root)
        if not stat.S_ISDIR(st.st_mode):
            return "parent %s is not a directory" % os.path.relpath(current, root)
    return None


def _read(path: str) -> bytes:
    """A consumer file (never a symlink or special file), read through the shared nonblocking helper."""
    return read_regular(path, follow_symlinks=False)


def _read_package(path: str) -> bytes:
    with open(path, "rb") as handle:  # package-side read
        return handle.read()


def _legacy_link_target(path: str) -> Optional[str]:
    parent, _, name = path.rpartition("/")
    if SKILL_DIR_RE.match(parent):
        return "../../.ai-rules/skills/" + name
    if path == ".github/agents/implementer-cloud.agent.md":
        return LEGACY_NATIVE_TARGET
    return None


class _Builder:
    def __init__(self, root: str, desired: FileMap, old: Optional[Manifest], package_root: Path,
                 force_copy: bool, config: Dict[str, Any]) -> None:
        self.root = root
        self.desired = desired
        self.old = old.entries if old else {}
        self.package_root = Path(package_root)
        self.force_copy = force_copy
        self.plan = Plan(root=root, desired=desired, config=config, package_root=self.package_root)

    def add(self, action: Action) -> Action:
        self.plan.actions.append(action)
        return action

    def conflict(self, path: str, kind: str, reason: str) -> Action:
        return self.add(Action(path=path, kind=kind, action=CONFLICT, reason=reason, abs=os.path.join(self.root, path)))

    # -- desired entries -------------------------------------------------

    def desired_entry(self, path: str) -> None:
        entry = self.desired[path]
        abs_path = os.path.join(self.root, path)
        problem = None if allowed_destination(path, self.desired) else "destination is not an allowed generator path"
        problem = problem or _parent_problem(self.root, path)
        if problem:
            self.conflict(path, entry.kind, problem)
            self.plan.entries[path] = self._template(path)
            return
        if entry.kind == "file":
            self._file(path, abs_path, entry)
        elif entry.kind == "block":
            self._block(path, abs_path, entry)
        else:
            self._link(path, abs_path, entry)

    def _template(self, path: str, created_file: bool = False,
                  seps: Tuple[str, str] = ("", "")) -> Dict[str, Any]:
        entry = self.desired[path]
        if entry.kind == "file":
            return {"path": path, "kind": "file", "sha256": sha256_bytes(entry.content)}
        if entry.kind == "block":
            region = render_block_text(entry)
            template = {"path": path, "kind": "block", "block_id": entry.block_id,
                        "sha256": sha256_bytes(region.encode("utf-8")), "created_file": created_file}
            # The bytes this tool itself added just before the begin marker and just after the end marker line.
            # Recorded only when there are some, so an entry without separators is byte-identical to older ones.
            if seps[0]:
                template["separator_before"] = seps[0]
            if seps[1]:
                template["separator_after"] = seps[1]
            return template
        return {"path": path, "kind": "symlink", "target": entry.target}

    def _file(self, path: str, abs_path: str, entry: Any) -> None:
        self.plan.entries[path] = self._template(path)
        old = self.old.get(path)
        pre = fingerprint(abs_path)
        base = dict(path=path, kind="file", abs=abs_path, pre=pre, mode=entry.mode)
        if pre == "absent":
            self.add(Action(action="create", reason="missing", new_bytes=entry.content, **base))
            return
        if not pre.startswith("file:"):
            self.conflict(path, "file", "a %s exists where a generated file is expected; it is never deleted"
                          % ("symlink" if pre.startswith("link:") else "directory or special file"))
            return
        data = _read(abs_path)
        mode = stat.S_IMODE(os.lstat(abs_path).st_mode)
        base["mode"] = mode
        if data == entry.content:
            self.add(Action(action=UNCHANGED, reason="up to date", old_bytes=data, new_bytes=data, **base))
        elif old is not None and old.get("kind") == "file" and sha256_bytes(data) == old["sha256"]:
            self.add(Action(action="update", reason="stale generated file", old_bytes=data,
                            new_bytes=entry.content, **base))
        elif old is not None:
            self.conflict(path, "file", "generated file was modified locally; edit outside managed content "
                          "or delete it and rerun generate")
        else:
            self.conflict(path, "file", "a file you own already exists at this generator path and is not "
                          "in the manifest; move or delete it, then rerun generate")

    def _block(self, path: str, abs_path: str, entry: BlockEntry) -> None:
        self.plan.entries[path] = self._template(path)
        old = self.old.get(path)
        pre = fingerprint(abs_path)
        region_text = render_block_text(entry)
        want = sha256_bytes(region_text.encode("utf-8"))
        base = dict(path=path, kind="block", abs=abs_path, pre=pre, mode=0o644)
        if pre == "absent":
            self.plan.entries[path] = self._template(path, created_file=True, seps=(entry.new_file_prefix, ""))
            self.add(Action(action="create", reason="missing",
                            new_bytes=_enc(entry.new_file_prefix + region_text), **base))
            return
        if not pre.startswith("file:"):
            self.conflict(path, "block", "an existing %s is not a regular file, so no managed block can "
                          "be written there" % ("symlink" if pre.startswith("link:") else "directory or special file"))
            return
        data = _read(abs_path)
        base["mode"] = stat.S_IMODE(os.lstat(abs_path).st_mode)
        text = _dec(data)
        status, span, detail = find_region(text, entry.block_id)
        if status == "bad":
            self.conflict(path, "block", "%s: %s; fix the markers by hand (keep exactly one pair) and rerun"
                          % (path, detail))
            return
        if status == "ok":
            assert span is not None
            raw = text[span[0]:span[1]]
            region = _normalize_region(raw)
            have = sha256_bytes(region.encode("utf-8", "surrogateescape"))
            created = bool(old and old.get("kind") == "block" and old.get("created_file"))
            kept = (old.get("separator_before", ""), old.get("separator_after", "")) \
                if old and old.get("kind") == "block" else ("", "")
            self.plan.entries[path] = self._template(path, created_file=created, seps=kept)
            if have == want:
                self.add(Action(action=UNCHANGED, reason="up to date", old_bytes=data, new_bytes=data, **base))
                return
            if old is not None and old.get("kind") == "block" and old.get("sha256") == have:
                replacement = region_text if raw.endswith("\n") else region_text.rstrip("\n")
                new = text[:span[0]] + replacement + text[span[1]:]
                self.add(Action(action="update", reason="stale managed block", old_bytes=data,
                                new_bytes=_enc(new), **base))
                return
            self.conflict(path, "block", "edits within managed content in %s: the region between the %s markers "
                          "differs from what generate wrote. Move your changes outside the markers (above the "
                          "begin line or below the end line), then rerun generate; or delete the region to have "
                          "it rewritten" % (path, entry.block_id))
            return
        # No markers at all.
        if LEGACY_MARKER in text:
            cut = _legacy_prefix_len(text, entry.legacy_template) if entry.legacy_template else None
            if cut is not None:
                rest = text[cut:]
                if rest.startswith("\n"):
                    rest = rest[1:]
                new = entry.new_file_prefix + region_text + rest
                self.plan.entries[path] = self._template(path, seps=(entry.new_file_prefix, ""))
                self.add(Action(action="adopt", reason="exact legacy stub replaced by a managed block",
                                old_bytes=data, new_bytes=_enc(new), **base))
                return
            self.conflict(path, "block", _legacy_message(path, text, entry.legacy_template or ""))
            return
        if data == b"":  # only a zero-byte file is empty; whitespace is the user's content
            self.plan.entries[path] = self._template(path, created_file=False, seps=(entry.new_file_prefix, ""))
            self.add(Action(action="insert", reason="empty file", old_bytes=data,
                            new_bytes=_enc(entry.new_file_prefix + region_text), **base))
            return
        legacy_stub = entry.legacy_template or ""
        stub_lines = [l for l in legacy_stub.rstrip("\n").split("\n") if l.strip()]
        stale = legacy_references(text, stub_lines[-1] if stub_lines else "")
        if stale and old is None:
            shown = "; ".join("line %d: `%s`" % (n, l.strip()) for n, l in stale[:5])
            self.conflict(path, "block",
                          "%s still has an active reference to the legacy ai-rules entry point (%s), which would "
                          "load the full legacy rule set and bypass the configured route. It is preserved and "
                          "nothing was changed. Delete the line, or repoint it at "
                          ".ai-rules-generated/AGENTS.md, keep your own text, then rerun generate" % (path, shown))
            return
        fm = frontmatter_end(text)
        if fm:
            head, rest = text[:fm], text[fm:]
            added = ""
            if not head.endswith("\n"):  # a closer at the very end of the file: the block starts on its own line
                added = "\r\n" if "\r\n" in head else "\n"
            new = head + added + region_text + ("\n" + rest if rest else "")
            self.plan.entries[path] = self._template(path, seps=(added, "\n" if rest else ""))
        else:
            new = entry.new_file_prefix + region_text + "\n" + text
            self.plan.entries[path] = self._template(path, seps=(entry.new_file_prefix, "\n"))
        self.add(Action(action="insert", reason="managed block added to your file", old_bytes=data,
                        new_bytes=_enc(new), **base))

    def _link(self, path: str, abs_path: str, entry: Any) -> None:
        self.plan.entries[path] = self._template(path)
        old = self.old.get(path)
        pre = fingerprint(abs_path)
        base = dict(path=path, kind="symlink", abs=abs_path, pre=pre, new_link=entry.target)
        source = entry.fallback_copy_of
        gen = self.desired[source].content if source and source in self.desired else None
        if self.force_copy and gen is not None:
            base["copy_source"] = source
        if pre == "absent":
            self.add(Action(action="create", reason="missing link", **base))
            return
        if pre.startswith("link:"):
            target = pre[5:]
            if target == entry.target:
                self.add(Action(action=UNCHANGED, reason="up to date", old_link=target, **base))
            elif target == _legacy_link_target(path):
                self.add(Action(action="retarget", reason="verified legacy link", old_link=target, **base))
            elif old is not None and old.get("kind") == "symlink" and old.get("target") == target:
                self.add(Action(action="retarget", reason="stale generated link", old_link=target, **base))
            else:
                self.conflict(path, "symlink", "a symlink to %s that this tool does not own is in the way; "
                              "remove or repoint it, then rerun" % target)
            return
        if pre.startswith("file:") and gen is not None:
            data = _read(abs_path)
            base["old_bytes"] = data
            recorded = old is not None and old.get("kind") == "copy" and old.get("sha256") == sha256_bytes(data)
            if data == gen and old is not None and old.get("kind") == "copy":
                self.plan.entries[path] = {"path": path, "kind": "copy", "sha256": sha256_bytes(gen),
                                           "copy_of": source}
                self.add(Action(action=UNCHANGED, reason="verified copy up to date", **base))
            elif data == gen:
                self.add(Action(action="replace", reason="unrecorded copy equal to the generated file", **base))
            elif recorded:
                self.add(Action(action="replace", reason="stale verified copy", **base))
            elif data in self._legacy_agents():
                self.add(Action(action="replace", reason="known unmodified legacy copy", **base))
            else:
                self.conflict(path, "symlink", "a file with different content is at this link path; it is never "
                              "overwritten. Move it aside and rerun")
            return
        self.conflict(path, "symlink", "a %s is at this link path; it is never deleted. Move it aside and "
                      "rerun" % ("regular file" if pre.startswith("file:") else "directory or special file"))

    def _legacy_agents(self) -> List[bytes]:
        """The legacy profile as shipped before markers (current source, marker lines stripped) and as it is now."""
        try:
            current = _read_package(str(self.package_root / LEGACY_AGENT_SOURCE))
        except OSError:
            return []
        baseline = strip_markers(current.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")
        return [current] if baseline == current else [baseline, current]

    # -- legacy entry points that are not selected --------------------------

    def legacy_inventory(self, config: Dict[str, Any]) -> None:
        """First adoption: a verified legacy stub or link that the config does not select must not stay active."""
        platforms = list(config.get("platforms", []) or [])
        for name, (dest, template) in LEGACY_STUBS.items():
            if dest in self.desired:
                continue
            problem = None if allowed_destination(dest) else "x"
            problem = problem or _parent_problem(self.root, dest)
            abs_path = os.path.join(self.root, dest)
            if problem or not fingerprint(abs_path).startswith("file:"):
                continue
            try:
                legacy = _dec(_read_package(str(self.package_root / template)))
            except OSError:
                continue
            text = _dec(_read(abs_path))
            delimiter = [l for l in legacy.rstrip("\n").split("\n") if l.strip()][-1]
            exact = LEGACY_MARKER in text and _legacy_prefix_len(text, legacy) is not None
            if not exact:
                if not legacy_references(text, delimiter):
                    continue  # no legacy marker, delimiter or reference: a user file, left alone
                want = json.dumps(sorted(set(platforms) | {name}))
                self.conflict(dest, "block",
                              "%s is a customized legacy ai-rules stub for %s, which this config does not select. "
                              "It is preserved, but it would stay active and point at the legacy package "
                              "(%s) instead of the configured route, so adoption is blocked and nothing was "
                              "changed. Resolve it yourself, by either of two ways. (1) Select the platform "
                              "(config line `platforms: %s`, or run with --set 'platforms=%s'); the stub is then "
                              "a customized legacy stub of a selected platform and needs the manual migration "
                              "below. (2) Do the manual migration: %s"
                              % (dest, name, LEGACY_REFERENCE, want, want,
                                 _legacy_message(dest, text, legacy) if LEGACY_MARKER in text else
                                 "delete the lines that reference `%s` (or repoint them at the generated route "
                                 ".ai-rules-generated/AGENTS.md), keep your own text, then rerun generate"
                                 % LEGACY_REFERENCE))
                continue
            stub_lines = legacy.rstrip("\n").count("\n") + 1
            want = json.dumps(sorted(set(platforms) | {name}))
            self.conflict(dest, "block",
                          "%s is an unmodified legacy ai-rules stub for %s, which this config does not select. It "
                          "would stay active and point at the legacy package, bypassing the new routing. Resolve it "
                          "yourself, nothing was changed: either select the platform (config line `platforms: %s`, "
                          "or run with --set 'platforms=%s'), or delete the stub lines 1-%d (from the %s line "
                          "through the line `%s`) and keep your own text below them, then rerun generate"
                          % (dest, name, want, want, stub_lines, LEGACY_MARKER,
                             [l for l in legacy.rstrip("\n").split("\n") if l.strip()][-1]))
        for dest, (platform, owner) in LEGACY_SKILL_DIRS.items():
            base = os.path.join(self.root, dest)
            if _parent_problem(self.root, dest + "/x") is not None or not os.path.isdir(base) \
                    or os.path.islink(base):
                continue
            for name in sorted(os.listdir(base)):
                path = dest + "/" + name
                if path in self.desired or not allowed_destination(path):
                    continue
                abs_path = os.path.join(self.root, path)
                if fingerprint(abs_path) != "link:../../.ai-rules/skills/" + name:
                    continue
                fixes = []
                if owner not in platforms:
                    want = json.dumps(sorted(set(platforms) | {owner}))
                    fixes.append("select the platform (config line `platforms: %s`, or --set 'platforms=%s')"
                                 % (want, want))
                if not config.get("skills", True):
                    fixes.append("turn skills on (config line `skills: true`, or --set skills=true)")
                if not fixes:
                    fixes.append("select the skill (see the skills setting in the settings reference)")
                self.conflict(path, "symlink",
                              "%s is a legacy skill link to ../../.ai-rules/skills/%s that this config does not "
                              "select. It would stay active and bypass the new routing. Resolve it yourself, "
                              "nothing was changed: either %s, or delete the link (rm %s) and rerun generate"
                              % (path, name, " and ".join(fixes), path))
        agent = LEGACY_AGENT_SOURCE
        if agent not in self.desired and allowed_destination(agent) and _parent_problem(self.root, agent) is None:
            pre = fingerprint(os.path.join(self.root, agent))
            legacy_link = pre == "link:" + LEGACY_NATIVE_TARGET
            legacy_copy = pre.startswith("file:") and _read(os.path.join(self.root, agent)) in self._legacy_agents()
            if legacy_link or legacy_copy:
                self.conflict(agent, "symlink",
                              "%s is the legacy native agent %s that this config does not select. It would stay "
                              "active and bypass the new routing. Resolve it yourself, nothing was changed: either "
                              "select it (config lines `platforms` including copilot and `agents:` with "
                              "`implementer-cloud: true`, or --set agents.implementer-cloud=true), or delete "
                              "the %s (rm %s) and rerun generate"
                              % (agent, "link" if legacy_link else "copy", "link" if legacy_link else "file", agent))

    # -- removals ----------------------------------------------------------

    def removal(self, path: str, old: Dict[str, Any]) -> None:
        abs_path = os.path.join(self.root, path)
        kind = old["kind"]
        pre = fingerprint(abs_path)
        base = dict(path=path, kind=kind if kind != "copy" else "symlink", abs=abs_path, pre=pre)
        if not allowed_destination(path):
            self.conflict(path, kind, "manifest path is outside the allowed generator destinations")
            return
        problem = _parent_problem(self.root, path)
        if problem:
            self.conflict(path, kind, problem)
            return
        if pre == "absent":
            self.add(Action(action=RELEASE, reason="already gone; dropped from the manifest", **base))
            return
        if kind == "file" and pre == "file:" + old["sha256"] or kind == "copy" and pre == "file:" + old["sha256"]:
            data = _read(abs_path)
            self.add(Action(action="remove", reason="no longer selected", old_bytes=data, delete=True, **base))
            return
        if kind == "symlink" and pre == "link:" + old["target"]:
            self.add(Action(action="remove", reason="no longer selected", old_link=old["target"], delete=True,
                            **base))
            return
        if kind == "block" and pre.startswith("file:"):
            data = _read(abs_path)
            text = _dec(data)
            status, span, detail = find_region(text, old["block_id"])
            if status == "ok":
                assert span is not None
                have = sha256_bytes(_normalize_region(text[span[0]:span[1]]).encode("utf-8", "surrogateescape"))
                if have == old["sha256"]:
                    before, after = text[:span[0]], text[span[1]:]
                    # Take back only the separator bytes this tool recorded adding, and only while they are still
                    # adjacent to the markers. An entry without a record (an older manifest) strips nothing.
                    sep_before, sep_after = old.get("separator_before", ""), old.get("separator_after", "")
                    if sep_before and before.endswith(sep_before):
                        before = before[:len(before) - len(sep_before)]
                    if sep_after and after.startswith(sep_after):
                        after = after[len(sep_after):]
                    new = before + after
                    base["mode"] = stat.S_IMODE(os.lstat(abs_path).st_mode)
                    if old.get("created_file") and new == "":
                        self.add(Action(action="remove", reason="no longer selected; generated file removed",
                                        old_bytes=data, delete=True, **base))
                    else:
                        self.add(Action(action="remove", reason="no longer selected; managed block removed",
                                        old_bytes=data, new_bytes=_enc(new), **base))
                    return
        self.add(Action(action=RELEASE, reason="no longer selected but modified since generation; "
                        "left untouched and dropped from the manifest", **base))


def input_state(content: Optional[bytes], link: Optional[str] = None) -> str:
    """The fingerprint form of a config input: its bytes as read, or ``None`` for 'did not exist'.

    ``link`` is the symlink target string when the config was reached through a symlink; the state then records
    both the link and the hash of the bytes it led to.
    """
    if content is None:
        return "absent"
    if link is not None:
        return "config-link:%s|file:%s" % (link, sha256_bytes(content))
    return "file:" + sha256_bytes(content)


def config_state(path: str) -> str:
    """``fingerprint`` for a config input: a symlink to a regular file is the link string plus the target's hash."""
    try:
        if stat.S_ISLNK(os.lstat(path).st_mode):
            link = os.readlink(path)
            if stat.S_ISREG(os.stat(path).st_mode):
                return "config-link:%s|file:%s" % (link, sha256_bytes(read_regular(path)))
    except (FileNotFoundError, NotADirectoryError):
        pass
    return fingerprint(path)


def _release_only(plan: Plan, recorded_bytes: bytes, copies: Dict[str, str]) -> Optional[Tuple[str, str]]:
    """``(recorded, installed)`` when the recorded manifest differs from the planned one in nothing but the
    release tag: every other action is unchanged, both tags are valid and differ, and the planned manifest with
    the recorded tag substituted is byte-identical to the recorded file. Anything else is ``None``."""
    if any(a.action != UNCHANGED for a in plan.actions):
        return None
    try:
        recorded = json.loads(recorded_bytes.decode("utf-8"))["source"]["version"]
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    installed = source_version(plan.package_root)
    if not (is_release_tag(recorded) and is_release_tag(installed)) or recorded == installed:
        return None
    if plan.manifest_bytes(copies, version=recorded) != recorded_bytes:
        return None
    return recorded, installed


def build_plan(consumer_root: Path, desired: FileMap, old_manifest: Optional[Manifest], config_save: Any = None,
               *, package_root: Optional[Path] = None, config: Optional[Dict[str, Any]] = None,
               force_copy: bool = False, config_input: Any = None) -> Plan:
    root = str(consumer_root)
    package_root = Path(package_root) if package_root is not None else Path(".")
    builder = _Builder(root, desired, old_manifest, package_root, force_copy, config or {})
    for path in sorted(desired):
        builder.desired_entry(path)
    for path in sorted(builder.old):
        if path not in desired:
            builder.removal(path, builder.old[path])
    if old_manifest is None:
        builder.legacy_inventory(config or {})
    plan = builder.plan
    # Entries of released (modified) removals are already absent from plan.entries.
    if config_save is not None:
        target = str(config_save.path)
        rel = os.path.relpath(target, root)
        pre = fingerprint(target)
        new = config_save.content.encode("utf-8")
        preimage = getattr(config_save, "preimage", None)
        existed = bool(getattr(config_save, "existed", False))
        expect = None
        if existed and preimage is not None:
            expect = "file:" + sha256_bytes(preimage)
        elif not existed:
            expect = "absent"
        if pre.startswith("link:"):
            plan.actions.append(Action(
                path=rel, kind="config", action=CONFLICT, abs=target, pre=pre,
                reason="%s is a symlink to %s; init does not replace a symlink or write through it. Edit the "
                       "target file by hand, or run init with --config naming a regular file" % (rel, pre[5:])))
        elif expect is not None and pre != expect:
            plan.actions.append(Action(
                path=rel, kind="config", action=CONFLICT, abs=target, pre=pre,
                reason="%s changed since init read it (another editor or process wrote it); it is not "
                       "overwritten and nothing was written. Review its current content, then rerun init" % rel))
        elif pre == "absent":
            plan.actions.append(Action(path=rel, kind="config", action="create", reason="new config file",
                                       abs=target, new_bytes=new, mode=0o644, pre=pre))
        elif pre.startswith("file:"):
            data = _read(target)
            if data == new:
                plan.actions.append(Action(path=rel, kind="config", action=UNCHANGED, reason="up to date",
                                           abs=target, old_bytes=data, new_bytes=data, pre=pre))
            else:
                plan.actions.append(Action(path=rel, kind="config", action="update", reason="config changed",
                                           abs=target, old_bytes=data, new_bytes=new,
                                           mode=stat.S_IMODE(os.lstat(target).st_mode), pre=pre))
        else:
            plan.actions.append(Action(path=rel, kind="config", action=CONFLICT,
                                       reason="the config path is not a regular file", abs=target, pre=pre))
    if config_input is not None and config_save is None:  # a saved config carries its own preimage check
        target = str(config_input.path)
        expect = input_state(config_input.content, getattr(config_input, "link", None))
        rel = os.path.relpath(target, root)
        plan.preconditions.append((target, rel, expect))
        have = config_state(target)
        if have != expect and not any(a.kind == "config" and a.action == CONFLICT for a in plan.actions):
            plan.actions.append(Action(
                path=rel, kind="config", action=CONFLICT, abs=target, pre=have,
                reason="%s changed since it was read (another editor or process wrote it); generation would use "
                       "a configuration that is no longer on disk and nothing was written. Review its current "
                       "content, then rerun" % rel))
    manifest_abs = os.path.join(root, MANIFEST_REL)
    mpre = fingerprint(manifest_abs)
    copies = {a.path: "copy" for a in plan.actions if force_copy and a.is_link_op and a.copy_source}
    mbytes = plan.manifest_bytes(copies)
    mproblem = _parent_problem(root, MANIFEST_REL)
    if mproblem:
        plan.actions.append(Action(path=MANIFEST_REL, kind="manifest", action=CONFLICT, reason=mproblem,
                                   abs=manifest_abs, pre=mpre))
    elif mpre == "absent":
        plan.actions.append(Action(path=MANIFEST_REL, kind="manifest", action="create", reason="manifest missing",
                                   abs=manifest_abs, new_bytes=mbytes, mode=0o644, pre=mpre))
    elif mpre == "file:" + sha256_bytes(mbytes):
        plan.actions.append(Action(path=MANIFEST_REL, kind="manifest", action=UNCHANGED, reason="up to date",
                                   abs=manifest_abs, old_bytes=mbytes, new_bytes=mbytes, pre=mpre, mode=0o644))
    elif mpre.startswith("file:") and (note := _release_only(plan, _read(manifest_abs), copies)):
        # Only the release that last rendered these files differs: keep the recorded manifest as it is.
        plan.release_note = note
        recorded = _read(manifest_abs)
        plan.actions.append(Action(path=MANIFEST_REL, kind="manifest", action=UNCHANGED, reason="up to date",
                                   abs=manifest_abs, old_bytes=recorded, new_bytes=recorded, pre=mpre,
                                   mode=stat.S_IMODE(os.lstat(manifest_abs).st_mode)))
    elif mpre.startswith("file:"):
        plan.actions.append(Action(path=MANIFEST_REL, kind="manifest", action="update", reason="manifest stale",
                                   abs=manifest_abs, old_bytes=_read(manifest_abs), new_bytes=mbytes, pre=mpre,
                                   mode=stat.S_IMODE(os.lstat(manifest_abs).st_mode)))
    else:
        plan.actions.append(Action(path=MANIFEST_REL, kind="manifest", action=CONFLICT,
                                   reason="the manifest path is not a regular file", abs=manifest_abs, pre=mpre))
    return plan


__all__ = ["Action", "Plan", "build_plan", "fingerprint", "unified", "JOURNAL_REL", "GENERATED_DIR", "path_problem"]
