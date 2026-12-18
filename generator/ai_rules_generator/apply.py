"""Apply a plan: preflight, journal, staged atomic writes, rollback, manifest last.

Test hooks (documented, environment only):

* ``AI_RULES_FORCE_COPY_FALLBACK=1``  write a verified copy instead of a link
  for the native agent, as if symlink creation had failed.
* ``AI_RULES_FAIL_AFTER=<n>``         raise an I/O failure after ``n`` writes.
* ``AI_RULES_SKIP_ROLLBACK=1``        with a failure, leave the journal and
  staged files behind, as a crashed run would.

Nothing here runs Git, prompts or touches the network.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import secrets
import stat
from typing import Any, Dict, List, Optional, TextIO, Tuple

from . import GENERATED_DIR
from .errors import BlockedError
from .manifest import JOURNAL_REL, MANIFEST_REL, allowed_destination, path_problem, sha256_bytes
from .plan import UNCHANGED, Action, Plan, _parent_problem, fingerprint

TMP_SUFFIX = ".ai-rules-tmp"
CREATE_KINDS = ("create",)
REMOVE_KINDS = ("remove",)


class _Concurrent(Exception):
    pass


class _ParentChanged(_Concurrent):
    """A parent directory of a path this run writes became a symlink or stopped being a directory."""


class _Injected(OSError):
    pass


STAGING_RE = re.compile(r"^\..+\.[0-9a-f]{16}" + re.escape(TMP_SUFFIX) + "$")


def tmp_path(path: str, token: str) -> str:
    """A staging name next to ``path``. ``token`` is random per run, so a user file never collides with it."""
    return os.path.join(os.path.dirname(path), "." + os.path.basename(path) + "." + token + TMP_SUFFIX)


def _write_bytes(path: str, data: bytes, mode: int) -> None:
    """Create ``path`` exclusively (never replaces or deletes anything that already exists)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        os.unlink(path)  # we created it a moment ago with O_EXCL, so it is ours
        raise
    os.chmod(path, mode)


def _post_states(op: Action, plan: Plan) -> List[str]:
    if op.kind == "manifest":
        return []
    if op.delete:
        return ["absent"]
    if op.is_link_op:
        states = ["link:" + str(op.new_link)]
        fallback = plan.desired[op.path].fallback_copy_of if op.path in plan.desired else None
        if fallback and fallback in plan.desired:
            states.append("file:" + sha256_bytes(plan.desired[fallback].content))
        return states
    return ["file:" + sha256_bytes(op.new_bytes or b"")]


def _guard(root: str, path: str) -> None:
    """Refuse to touch ``path`` when a parent directory is a symlink or not a directory (never follows one)."""
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    if rel.startswith("../") or rel == "..":  # a config saved outside the consumer: not governed by its layout
        return
    problem = _parent_problem(root, rel)
    if problem:
        raise _ParentChanged("%s (while writing %s)" % (problem, rel))


def _staged_states(op: Action, plan: Plan) -> List[str]:
    """What the staging object for ``op`` may be: its content hash, or its link target (or fallback copy)."""
    if op.delete:
        return []
    if op.kind == "manifest":
        variants = {plan.manifest_bytes()}
        capable = [o.path for o in plan.actions if o.is_link_op and o.path in plan.desired
                   and getattr(plan.desired[o.path], "fallback_copy_of", None)][:4]
        for size in range(1, len(capable) + 1):
            for subset in itertools.combinations(capable, size):
                variants.add(plan.manifest_bytes({p: "copy" for p in subset}))
        return sorted("file:" + sha256_bytes(v) for v in variants)
    if op.is_link_op:
        return _post_states(op, plan)
    if op.new_bytes is not None:
        return ["file:" + sha256_bytes(op.new_bytes)]
    return []


def _rel(root: str, op: Action) -> Optional[str]:
    rel = os.path.relpath(op.abs, root).replace(os.sep, "/")
    return rel if path_problem(rel) is None else None


# ------------------------------------------------------------------ recovery


JOURNAL_FORMAT = 2
TOKEN_RE = re.compile(r"^[0-9a-f]{16}$")
ENTRY_KINDS = ("file", "block", "symlink", "config", "manifest")
CONFIG_SUFFIXES = (".yaml", ".yml", ".json")


def _journal_problem(data: Any) -> Optional[str]:
    """Why ``data`` is not a journal this version wrote, or ``None``. Never raises on JSON-shaped input."""
    if not isinstance(data, dict):
        return "the top level is not an object"
    if set(data) != {"format", "token", "entries"}:
        return "unexpected or missing top-level keys %s" % sorted(map(str, data))
    if data["format"] != JOURNAL_FORMAT or isinstance(data["format"], bool):
        return "unknown journal format %r" % (data["format"],)
    if not isinstance(data["token"], str) or not TOKEN_RE.match(data["token"]):
        return "the run token is missing or malformed"
    if not isinstance(data["entries"], list):
        return "'entries' is not a list"
    for position, item in enumerate(data["entries"]):
        where = "entry %d" % position
        if not isinstance(item, dict):
            return "%s is not an object" % where
        if set(item) != {"path", "kind", "pre", "post", "staging"}:
            return "%s has unexpected or missing keys %s" % (where, sorted(map(str, item)))
        if not isinstance(item["path"], str) or path_problem(item["path"]) is not None:
            return "%s: path is not a safe relative path" % where
        if item["kind"] not in ENTRY_KINDS:
            return "%s: unknown kind" % where
        if not isinstance(item["pre"], str):
            return "%s: 'pre' is not a string" % where
        if not isinstance(item["post"], list) or not all(isinstance(x, str) for x in item["post"]):
            return "%s: 'post' is not a list of strings" % where
        if not isinstance(item["staging"], list):
            return "%s: 'staging' is not a list" % where
        for staged in item["staging"]:
            if not isinstance(staged, dict) or set(staged) != {"name", "states"}:
                return "%s: a staging record is malformed" % where
            if not isinstance(staged["name"], str) or path_problem(staged["name"]) is not None:
                return "%s: a staging name is not a safe relative path" % where
            states = staged["states"]
            if not isinstance(states, list) or not states or not all(isinstance(x, str) for x in states):
                return "%s: staging states are not a non-empty list of strings" % where
    return None


def _destination_allowed(item: Dict[str, Any]) -> bool:
    path, kind = item["path"], item["kind"]
    if kind == "manifest":
        return path == MANIFEST_REL
    if kind == "config":
        return os.path.splitext(path)[1].lower() in CONFIG_SUFFIXES
    return allowed_destination(path)


def load_journal(root: str) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
    """Validate the whole journal (location, schema, ancestry, every staging record) without changing anything.

    Returns ``None`` when there is no journal; raises ``BlockedError`` when it cannot be trusted.
    """
    journal = os.path.join(root, JOURNAL_REL)
    if not os.path.lexists(journal):
        return None

    def unsafe(why: str) -> BlockedError:
        return BlockedError(
            "an interrupted generate left %s but recovery refuses to touch anything: %s. Nothing was changed. "
            "Recovery: replace the symlink or odd path with a real directory or file (or move it aside), keep or "
            "discard the generated files by hand, delete %s, then rerun generate" % (JOURNAL_REL, why, JOURNAL_REL))

    try:
        _guard(root, journal)
    except _ParentChanged as exc:
        raise unsafe(str(exc))
    if not stat.S_ISREG(os.lstat(journal).st_mode):
        raise unsafe("the journal is not a regular file")
    try:
        with open(journal, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
        problem = _journal_problem(data)
        if problem:
            raise ValueError(problem)
    except (OSError, ValueError, RecursionError) as exc:  # ValueError covers bad JSON and bad UTF-8
        raise BlockedError(
            "an interrupted generate left %s but it cannot be read (%s). Recovery: inspect the generated files "
            "with git status and git diff, delete %s, then rerun generate" % (JOURNAL_REL, exc, JOURNAL_REL))
    token, entries = data["token"], data["entries"]
    for item in entries:  # every path recovery could touch must sit below real directories
        for name in [item["path"]] + [st["name"] for st in item["staging"]]:
            try:
                _guard(root, os.path.join(root, name))
            except _ParentChanged as exc:
                raise unsafe(str(exc))
    bad: List[str] = []
    for item in entries:  # a staging file is ours only if name, destination and content all match the journal
        for staged in item["staging"]:
            expected = os.path.relpath(tmp_path(os.path.join(root, item["path"]), token), root).replace(os.sep, "/")
            if staged["name"] != expected or not _destination_allowed(item):
                bad.append("  %s: not the staging name of %s for run %s" % (staged["name"], item["path"], token))
                continue
            current = fingerprint(os.path.join(root, staged["name"]))
            if current != "absent" and current not in staged["states"]:
                bad.append("  %s: found %s, the journal recorded %s" % (
                    staged["name"], current, " / ".join(staged["states"])))
    if bad:
        raise BlockedError(
            "an interrupted generate left %s but some files it names as staging files are not what it wrote:\n%s\n"
            "Nothing was changed and none of them were deleted. Recovery: inspect each path above (they may be "
            "your files), delete %s, remove only the staging files you recognise as stale, then rerun generate"
            % (JOURNAL_REL, "\n".join(bad), JOURNAL_REL))
    return token, entries


def recover(root: str, stderr: TextIO) -> None:
    """Handle a journal left by an interrupted run; raises ``BlockedError`` when unsafe."""
    loaded = load_journal(root)
    if loaded is None:
        return
    journal = os.path.join(root, JOURNAL_REL)
    _, entries = loaded
    unknown: List[str] = []
    for item in entries:
        path = os.path.join(root, item["path"])
        current = fingerprint(path)
        if current == item["pre"] or current in item["post"] or not item["post"]:
            continue
        unknown.append("  %s: expected %s (before) or %s (after), found %s" % (
            item["path"], item["pre"], " / ".join(item["post"]), current))
    if unknown:
        raise BlockedError(
            "an interrupted generate left %s and some paths are in an unknown state:\n%s\n"
            "Recovery: inspect each path above (git diff shows your changes), keep or discard the change by "
            "hand, delete %s, then rerun generate. Nothing was changed by this run."
            % (JOURNAL_REL, "\n".join(unknown), JOURNAL_REL))
    for item in entries:  # validated above: exact names, recorded content
        for staged in item["staging"]:
            leftover = os.path.join(root, staged["name"])
            if os.path.lexists(leftover) and not os.path.isdir(leftover):
                os.unlink(leftover)
    os.unlink(journal)
    stderr.write("notice: an interrupted generate was found; every path is in its before or after state, "
                 "so it is being completed\n")


# ------------------------------------------------------------------- apply


class _Run:
    def __init__(self, root: str, plan: Plan) -> None:
        self.root = root
        self.plan = plan
        self.token = secrets.token_hex(8)
        self.created_dirs: List[str] = []
        self.tmps: List[str] = []
        self.executed: List[Tuple[Action, Any, str]] = []
        self.outcomes: Dict[str, str] = {}
        self.done = 0
        fail = os.environ.get("AI_RULES_FAIL_AFTER", "")
        self.fail_after = int(fail) if fail.isdigit() else None

    def tmp(self, path: str) -> str:
        return tmp_path(path, self.token)

    def ensure_parent(self, path: str) -> None:
        parent = os.path.dirname(path)
        missing: List[str] = []
        while parent and not os.path.lexists(parent) and parent != self.root:
            missing.append(parent)
            parent = os.path.dirname(parent)
        for directory in reversed(missing):
            _guard(self.root, directory)
            os.mkdir(directory)
            self.created_dirs.append(directory)


def _preflight(root: str, ops: List[Action]) -> None:
    for op in ops:
        try:
            _guard(root, op.abs)
        except _ParentChanged as exc:
            raise BlockedError("cannot write %s: %s; nothing was changed" % (op.path, exc))
        parent = os.path.dirname(op.abs)
        while parent and not os.path.lexists(parent):
            parent = os.path.dirname(parent)
        if not os.path.isdir(parent) or not os.access(parent, os.W_OK | os.X_OK):
            raise BlockedError("cannot write %s: directory %s is not writable; nothing was changed"
                               % (op.path, os.path.relpath(parent, root) or "."))


def _backup(op: Action) -> Any:
    pre = op.pre
    if pre.startswith("file:"):
        with open(op.abs, "rb") as handle:
            return ("file", handle.read(), stat.S_IMODE(os.lstat(op.abs).st_mode))
    if pre.startswith("link:"):
        return ("link", pre[5:])
    return None


def _step(run: _Run, op: Action, new_bytes: Optional[bytes]) -> str:
    if run.fail_after is not None and run.done >= run.fail_after:
        raise _Injected("injected failure after %d writes (AI_RULES_FAIL_AFTER)" % run.fail_after)
    _guard(run.root, op.abs)
    for abs_path, rel, expect in run.plan.preconditions:
        if fingerprint(abs_path) != expect:
            raise _Concurrent(rel)
    if fingerprint(op.abs) != op.pre:
        raise _Concurrent(op.path)
    backup = _backup(op)
    outcome = "ok"
    if op.delete:
        os.unlink(op.abs)
    elif op.is_link_op:
        tmp = run.tmp(op.abs)
        run.tmps.append(tmp)
        fallback = run.plan.desired[op.path].fallback_copy_of if op.path in run.plan.desired else None
        use_copy = bool(fallback) and os.environ.get("AI_RULES_FORCE_COPY_FALLBACK") == "1"
        if not use_copy:
            try:
                os.symlink(str(op.new_link), tmp)
            except OSError:
                if not fallback:
                    raise
                use_copy = True
        if use_copy:
            source = run.plan.desired[str(fallback)]
            _write_bytes(tmp, source.content, getattr(source, "mode", 0o644))
            outcome = "copy"
        os.replace(tmp, op.abs)
    else:
        tmp = run.tmp(op.abs)
        if op.kind == "manifest":
            run.tmps.append(tmp)
            _write_bytes(tmp, new_bytes or b"", op.mode if op.mode is not None else 0o644)
        os.replace(tmp, op.abs)
    run.executed.append((op, backup, fingerprint(op.abs)))
    run.done += 1
    return outcome


def _restore(op: Action, backup: Any, run: _Run) -> None:
    _guard(run.root, op.abs)
    os.makedirs(os.path.dirname(op.abs), exist_ok=True)
    tmp = run.tmp(op.abs) + "r"
    if backup is None:
        os.unlink(op.abs)
    elif backup[0] == "file":
        _write_bytes(tmp, backup[1], backup[2])
        os.replace(tmp, op.abs)
    else:
        os.symlink(backup[1], tmp)
        os.replace(tmp, op.abs)


def _rollback(run: _Run, stderr: TextIO, journal: str) -> bool:
    clean = True
    for op, backup, post in reversed(run.executed):
        try:
            if fingerprint(op.abs) != post:
                stderr.write("not restored (changed since this run wrote it, your edit is kept): %s\n" % op.path)
                clean = False
            else:
                _restore(op, backup, run)
        except (OSError, _Concurrent) as exc:
            stderr.write("could not restore %s: %s\n" % (op.path, exc))
            clean = False
    for tmp in run.tmps:
        try:
            _guard(run.root, tmp)
            if os.path.lexists(tmp):
                os.unlink(tmp)
        except (OSError, _Concurrent) as exc:
            stderr.write("could not remove staging file %s: %s\n" % (os.path.relpath(tmp, run.root), exc))
            clean = False
    if clean:
        try:
            if os.path.lexists(journal):
                os.unlink(journal)
        except OSError:
            clean = False
        for directory in reversed(run.created_dirs):
            try:
                os.rmdir(directory)
            except OSError:
                pass
    return clean


def _prune(root: str, deleted: List[Action]) -> None:
    base = os.path.join(root, GENERATED_DIR)
    for op in deleted:
        directory = os.path.dirname(op.abs)
        while directory.startswith(base + os.sep):
            try:
                _guard(root, directory)
                os.rmdir(directory)
            except (OSError, _Concurrent):
                break
            directory = os.path.dirname(directory)


def _counts(plan: Plan) -> Dict[str, int]:
    counts = {"created": 0, "updated": 0, "removed": 0, "unchanged": 0, "released": 0}
    for a in plan.actions:
        if a.action == UNCHANGED:
            counts["unchanged"] += 1
        elif a.action == "create":
            counts["created"] += 1
        elif a.action in ("update", "adopt", "insert", "retarget", "replace"):
            counts["updated"] += 1
        elif a.action == "remove":
            counts["removed"] += 1
        elif a.action == "release":
            counts["released"] += 1
    return counts


def execute(plan: Plan, root: str, stderr: TextIO) -> Dict[str, int]:
    """Apply a conflict-free plan. Raises ``BlockedError`` after rolling back on failure."""
    counts = _counts(plan)
    ops = [a for a in plan.actions if a.writes and a.kind != "manifest"]
    manifest = next(a for a in plan.actions if a.kind == "manifest")
    # The manifest records what actually happened (a link may fall back to a copy), so any link operation
    # puts it in play even when the planned manifest is unchanged.
    in_play = manifest.writes or any(o.is_link_op for o in ops)
    if not ops and not in_play:
        return counts
    all_ops = ops + ([manifest] if in_play else [])
    _preflight(root, all_ops + [Action(path=JOURNAL_REL, kind="journal", action="create", reason="",
                                       abs=os.path.join(root, JOURNAL_REL))])
    run = _Run(root, plan)
    journal = os.path.join(root, JOURNAL_REL)
    try:
        for abs_path, rel, expect in plan.preconditions:
            if fingerprint(abs_path) != expect:
                raise _Concurrent(rel)
        run.ensure_parent(journal)
        for op in all_ops:
            run.ensure_parent(op.abs)
        entries = []
        for op in all_ops:
            rel = _rel(root, op)
            if rel is not None:
                states = _staged_states(op, plan)
                staging = [{"name": os.path.relpath(run.tmp(op.abs), root).replace(os.sep, "/"), "states": states}] \
                    if states else []
                entries.append({"path": rel, "kind": op.kind, "pre": op.pre, "post": _post_states(op, plan),
                                "staging": staging})
        body = json.dumps({"format": JOURNAL_FORMAT, "token": run.token, "entries": entries}, indent=2) + "\n"
        _guard(root, journal)
        run.tmps.append(run.tmp(journal))
        _write_bytes(run.tmp(journal), body.encode("utf-8"), 0o644)
        os.replace(run.tmp(journal), journal)
        for op in ops:  # stage every new content before the first replacement
            if op.new_bytes is not None and not op.is_link_op and not op.delete:
                tmp = run.tmp(op.abs)
                _guard(root, tmp)
                run.tmps.append(tmp)
                _write_bytes(tmp, op.new_bytes, op.mode if op.mode is not None else 0o644)
        # Writes, then removals, then the config (init); the manifest is last.
        ordered = [o for o in ops if not o.delete and o.action != "remove" and o.kind != "config"] + \
                  [o for o in ops if o.delete or o.action == "remove"] + [o for o in ops if o.kind == "config"]
        for op in ordered:
            outcome = _step(run, op, op.new_bytes)
            if outcome == "copy":
                run.outcomes[op.path] = "copy"
        if in_play:
            final = plan.manifest_bytes(run.outcomes)
            if manifest.pre != "file:" + sha256_bytes(final):
                manifest.new_bytes = final
                _step(run, manifest, final)
        _prune(root, [o for o in ops if o.delete])
        if os.path.lexists(journal):
            os.unlink(journal)
    except (_Concurrent, OSError, KeyboardInterrupt) as exc:
        interrupted = isinstance(exc, KeyboardInterrupt)
        if os.environ.get("AI_RULES_SKIP_ROLLBACK") == "1":
            raise BlockedError("generate failed (%s); rollback skipped by AI_RULES_SKIP_ROLLBACK" % (exc or "interrupted"))
        clean = _rollback(run, stderr, journal)
        if interrupted:
            tail = "rolled back, nothing was changed" if clean else \
                "rollback was incomplete; see the messages above and %s, then rerun generate" % JOURNAL_REL
            raise BlockedError("generate was interrupted (cancelled) while writing; %s" % tail)
        if isinstance(exc, _ParentChanged):
            why = "a directory changed while generate was running: %s" % exc
        elif isinstance(exc, _Concurrent):
            why = "%s changed while generate was running" % exc
        else:
            path = getattr(exc, "filename", None)
            why = "%s%s" % (exc, " (%s)" % os.path.relpath(path, root) if path and os.path.isabs(path) else "")
        tail = "rolled back, nothing was changed" if clean else \
            "rollback was incomplete; see the messages above and %s, then rerun generate" % JOURNAL_REL
        raise BlockedError("generate failed: %s; %s" % (why, tail))
    counts["released"] = counts.get("released", 0)
    return counts
