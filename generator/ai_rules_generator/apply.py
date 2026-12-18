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

import json
import os
import re
import secrets
import stat
from typing import Any, Dict, List, Optional, TextIO, Tuple

from . import GENERATED_DIR
from .errors import BlockedError
from .manifest import JOURNAL_REL, path_problem, sha256_bytes
from .plan import UNCHANGED, Action, Plan, fingerprint

TMP_SUFFIX = ".ai-rules-tmp"
CREATE_KINDS = ("create",)
REMOVE_KINDS = ("remove",)


class _Concurrent(Exception):
    pass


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


def _rel(root: str, op: Action) -> Optional[str]:
    rel = os.path.relpath(op.abs, root).replace(os.sep, "/")
    return rel if path_problem(rel) is None else None


# ------------------------------------------------------------------ recovery


def recover(root: str, stderr: TextIO) -> None:
    """Handle a journal left by an interrupted run; raises ``BlockedError`` when unsafe."""
    journal = os.path.join(root, JOURNAL_REL)
    if not os.path.lexists(journal):
        return
    try:
        with open(journal, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
        entries = data["entries"]
        for item in entries:
            if path_problem(item["path"]) is not None or not isinstance(item["post"], list):
                raise ValueError("bad entry")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise BlockedError(
            "an interrupted generate left %s but it cannot be read (%s). Recovery: inspect the generated files "
            "with git status and git diff, delete %s, then rerun generate" % (JOURNAL_REL, exc, JOURNAL_REL))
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
    for item in entries:  # only staging names this journal recorded, and only if they look like ours
        for name in item.get("staging", []):
            if path_problem(name) is None and STAGING_RE.match(os.path.basename(name)):
                leftover = os.path.join(root, name)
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
            os.mkdir(directory)
            self.created_dirs.append(directory)


def _preflight(root: str, ops: List[Action]) -> None:
    for op in ops:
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
        except OSError as exc:
            stderr.write("could not restore %s: %s\n" % (op.path, exc))
            clean = False
    for tmp in run.tmps:
        try:
            if os.path.lexists(tmp):
                os.unlink(tmp)
        except OSError:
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
                os.rmdir(directory)
            except OSError:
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
    if not ops and not manifest.writes:
        return counts
    all_ops = ops + ([manifest] if manifest.writes else [])
    _preflight(root, all_ops)
    run = _Run(root, plan)
    journal = os.path.join(root, JOURNAL_REL)
    try:
        run.ensure_parent(journal)
        for op in all_ops:
            run.ensure_parent(op.abs)
        entries = []
        for op in all_ops:
            rel = _rel(root, op)
            if rel is not None:
                staging = [os.path.relpath(run.tmp(op.abs), root).replace(os.sep, "/")]
                entries.append({"path": rel, "pre": op.pre, "post": _post_states(op, plan), "staging": staging})
        body = json.dumps({"format": 1, "entries": entries}, indent=2) + "\n"
        run.tmps.append(run.tmp(journal))
        _write_bytes(run.tmp(journal), body.encode("utf-8"), 0o644)
        os.replace(run.tmp(journal), journal)
        for op in ops:  # stage every new content before the first replacement
            if op.new_bytes is not None and not op.is_link_op and not op.delete:
                tmp = run.tmp(op.abs)
                run.tmps.append(tmp)
                _write_bytes(tmp, op.new_bytes, op.mode if op.mode is not None else 0o644)
        # Writes, then removals, then the config (init); the manifest is last.
        ordered = [o for o in ops if not o.delete and o.action != "remove" and o.kind != "config"] + \
                  [o for o in ops if o.delete or o.action == "remove"] + [o for o in ops if o.kind == "config"]
        for op in ordered:
            outcome = _step(run, op, op.new_bytes)
            if outcome == "copy":
                run.outcomes[op.path] = "copy"
        if manifest.writes:
            final = plan.manifest_bytes(run.outcomes)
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
        if isinstance(exc, _Concurrent):
            why = "%s changed while generate was running" % exc
        else:
            path = getattr(exc, "filename", None)
            why = "%s%s" % (exc, " (%s)" % os.path.relpath(path, root) if path and os.path.isabs(path) else "")
        tail = "rolled back, nothing was changed" if clean else \
            "rollback was incomplete; see the messages above and %s, then rerun generate" % JOURNAL_REL
        raise BlockedError("generate failed: %s; %s" % (why, tail))
    counts["released"] = counts.get("released", 0)
    return counts
