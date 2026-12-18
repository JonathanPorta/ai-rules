"""Apply a plan: preflight, journal, staged atomic writes, rollback, manifest last.

Test hooks (documented, environment only):

* ``AI_RULES_FORCE_COPY_FALLBACK=1``  write a verified copy instead of a link
  for the native agent, as if symlink creation had failed.
* ``AI_RULES_FAIL_AFTER=<n>``         raise an I/O failure after ``n`` writes.
* ``AI_RULES_SKIP_ROLLBACK=1``        with a failure, leave the journal and
  staged files behind, as a crashed run would.

Every mutation goes through a bound directory (``_Dir``): the consumer root is opened once by path (the trust
anchor), each parent is then walked one component at a time with ``O_NOFOLLOW`` and every create, replace,
unlink, symlink, mkdir and rmdir is done relative to that open handle. A parent that is swapped for a symlink
after it was bound therefore cannot redirect a write. The path-based branches inside ``_Dir`` exist only for
platforms without ``dir_fd`` support and are marked as such.

Nothing here runs Git, prompts or touches the network.
"""

from __future__ import annotations

import errno
import itertools
import json
import os
import re
import secrets
import stat
from typing import Any, Callable, Dict, List, Optional, TextIO, Tuple

from . import GENERATED_DIR
from .errors import BlockedError
from .manifest import JOURNAL_REL, MANIFEST_REL, allowed_destination, path_problem, sha256_bytes
from .configio import is_config_destination
from .plan import UNCHANGED, Action, Plan, _parent_problem, config_state

TMP_SUFFIX = ".ai-rules-tmp"
CREATE_KINDS = ("create",)
REMOVE_KINDS = ("remove",)


class _Concurrent(Exception):
    pass


class _ParentChanged(_Concurrent):
    """A parent directory of a path this run writes became a symlink or stopped being a directory."""


class _NotRegular(_Concurrent):
    """A path that must hold a regular file holds something else (a FIFO, a device, a link swapped in)."""


class _Injected(OSError):
    pass


STAGING_RE = re.compile(r"^\..+\.[0-9a-f]{16}" + re.escape(TMP_SUFFIX) + "$")


def tmp_path(path: str, token: str) -> str:
    """A staging name next to ``path``. ``token`` is random per run, so a user file never collides with it."""
    return os.path.join(os.path.dirname(path), "." + os.path.basename(path) + "." + token + TMP_SUFFIX)


#: (st_dev, st_ino, ctime_ns or None, link target or None): who a staging object is
_Ident = Tuple[int, int, Optional[int], Optional[str]]

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)

#: Handle-relative operations are available on Linux and macOS. Elsewhere ``_Dir`` falls back to paths.
HAVE_DIR_FD = (
    all(fn in os.supports_dir_fd for fn in (os.open, os.unlink, os.mkdir, os.rmdir, os.symlink, os.readlink,
                                            os.stat, os.rename))
    and bool(_O_DIRECTORY) and bool(_O_NOFOLLOW))


class _Dir:
    """One directory, bound by an open handle. Every mutation of its entries is relative to that handle."""

    def __init__(self, tree: "_Tree", path: str, fd: Optional[int]) -> None:
        self.tree = tree
        self.path = path
        self.fd = fd  # None only on the path-based fallback

    def close(self) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def still_bound(self) -> bool:
        """True while the path of this directory still leads to the object the handle holds (a courtesy check:
        the handle already keeps writes inside the original directory, this reports the swap early)."""
        if self.fd is None:
            return True
        try:
            held, now = os.fstat(self.fd), os.stat(self.path)
        except OSError:
            return False
        return (held.st_dev, held.st_ino) == (now.st_dev, now.st_ino)

    def display(self, name: str = "") -> str:
        full = os.path.join(self.path, name) if name else self.path
        return os.path.relpath(full, self.tree.root) if full != self.tree.root else "."

    # -- path fallback: used only when ``HAVE_DIR_FD`` is false (marked, not a normal route)
    def _p(self, name: str) -> str:
        return os.path.join(self.path, name)

    # -- reads
    def lstat(self, name: str) -> os.stat_result:
        if self.fd is None:
            return os.lstat(self._p(name))
        return os.stat(name, dir_fd=self.fd, follow_symlinks=False)

    def readlink(self, name: str) -> str:
        if self.fd is None:
            return os.readlink(self._p(name))
        return os.readlink(name, dir_fd=self.fd)

    def read_regular(self, name: str, keep_open: bool = False) -> Tuple[bytes, _Ident, Optional[int]]:
        """Read a regular file from the descriptor that was opened (non-blocking, never following a link).

        The type is checked on the OPEN descriptor, so a FIFO swapped in after any earlier lstat cannot hang the
        read. Returns the bytes, the object's identity and, with ``keep_open``, the descriptor (the caller closes
        it; holding it stops the inode number from being reused while the identity is in use).
        """
        flags = os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK | _O_CLOEXEC
        try:
            fd = os.open(self._p(name), flags) if self.fd is None else os.open(name, flags, dir_fd=self.fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise _NotRegular(self.display(name))
            raise
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise _NotRegular(self.display(name))
            with os.fdopen(os.dup(fd), "rb") as handle:
                data = handle.read()
        except BaseException:
            os.close(fd)
            raise
        ident = (st.st_dev, st.st_ino, st.st_ctime_ns, None)
        if keep_open:
            return data, ident, fd
        os.close(fd)
        return data, ident, None

    def read_bytes(self, name: str) -> bytes:
        return self.read_regular(name)[0]

    def fingerprint(self, name: str) -> str:
        """The same classification as ``plan.fingerprint``, resolved through this handle."""
        try:
            st = self.lstat(name)
        except FileNotFoundError:
            return "absent"
        except NotADirectoryError:
            return "other"
        if stat.S_ISLNK(st.st_mode):
            return "link:" + self.readlink(name)
        if stat.S_ISREG(st.st_mode):
            try:
                return "file:" + sha256_bytes(self.read_bytes(name))
            except _NotRegular:
                return "other"  # swapped for a FIFO, device or link while we looked
        if stat.S_ISDIR(st.st_mode):
            return "dir"
        return "other"

    # -- mutations
    def open_excl(self, name: str) -> int:
        """Create ``name`` exclusively and return a writable descriptor; never touches an existing object."""
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC
        try:
            return os.open(self._p(name), flags, 0o600) if self.fd is None \
                else os.open(name, flags, 0o600, dir_fd=self.fd)
        except FileExistsError:
            raise FileExistsError(errno.EEXIST, "staging name %s already exists (not created by this run, "
                                                "left untouched)" % self.display(name))

    def write_excl(self, name: str, data: bytes, mode: int, created: Callable[["_Dir", str, List[_Ident]], None]
                   ) -> _Ident:
        """Create ``name`` exclusively, tell ``created`` the moment it exists, then fill it and set its mode.

        ``created`` receives a one-item list holding the identity of THE object this call created; it is refined
        (ctime added) once the file is complete, and it is what ``unlink_owned`` later checks.
        """
        fd = self.open_excl(name)
        st = os.fstat(fd)
        box: List[_Ident] = [(st.st_dev, st.st_ino, None, None)]
        created(self, name, box)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            os.fchmod(handle.fileno(), mode)
            final = os.fstat(handle.fileno())
        box[0] = (final.st_dev, final.st_ino, final.st_ctime_ns, None)
        return box[0]

    def replace(self, src: str, dst: str) -> None:
        if self.fd is None:
            os.replace(self._p(src), self._p(dst))
        else:
            os.replace(src, dst, src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def unlink(self, name: str) -> None:
        if self.fd is None:
            os.unlink(self._p(name))
        else:
            os.unlink(name, dir_fd=self.fd)

    def symlink(self, target: str, name: str) -> _Ident:
        """Create a symlink and return its identity (the link object itself, never what it points to)."""
        if self.fd is None:
            os.symlink(target, self._p(name))
        else:
            os.symlink(target, name, dir_fd=self.fd)
        st = self.lstat(name)
        return (st.st_dev, st.st_ino, st.st_ctime_ns, target)

    def unlink_owned(self, name: str, ident: _Ident) -> str:
        """Remove ``name`` only if it is still the object whose identity ``ident`` records.

        Returns ``"removed"``, ``"absent"`` or ``"foreign"`` (something else is there now: left untouched). The
        last step before the unlink is an lstat through this handle. Residual: POSIX has no compare-and-unlink, so
        a replacement between that lstat and the unlink call itself cannot be excluded; nothing here pretends
        otherwise, and no extra layer would do more than move that window.
        """
        try:
            target = self.readlink(name) if ident[3] is not None else None
            st = self.lstat(name)
        except FileNotFoundError:
            return "absent"
        except OSError:
            return "foreign"  # e.g. no longer a link
        same = (st.st_dev, st.st_ino) == (ident[0], ident[1]) and (ident[2] is None or st.st_ctime_ns == ident[2])
        if ident[3] is not None:
            same = same and stat.S_ISLNK(st.st_mode) and target == ident[3]
        else:
            same = same and stat.S_ISREG(st.st_mode)
        if not same:
            return "foreign"
        try:
            self.unlink(name)
        except FileNotFoundError:
            return "absent"
        return "removed"

    def remove_recorded(self, name: str, states: List[str]) -> str:
        """Recovery: validate ``name`` against the journal's recorded states and unlink THAT object.

        A file is read from the open descriptor, which stays open (so its inode cannot be recycled) while its
        identity goes to ``unlink_owned``. Returns ``"absent"``, ``"removed"``, ``"foreign"`` (replaced after the
        check) or ``"mismatch"`` (not what the journal recorded). Nothing foreign is ever unlinked.
        """
        fd: Optional[int] = None
        try:
            try:
                st = self.lstat(name)
                if stat.S_ISLNK(st.st_mode):
                    target = self.readlink(name)
                    current, ident = "link:" + target, (st.st_dev, st.st_ino, st.st_ctime_ns, target)
                elif stat.S_ISREG(st.st_mode):
                    data, ident, fd = self.read_regular(name, keep_open=True)
                    current = "file:" + sha256_bytes(data)
                else:
                    return "mismatch"
            except FileNotFoundError:
                return "absent"
            except _NotRegular:
                return "mismatch"
            except OSError:
                return "foreign"
            if current not in states:
                return "mismatch"
            return self.unlink_owned(name, ident)
        finally:
            if fd is not None:
                os.close(fd)

    def mkdir(self, name: str) -> None:
        if self.fd is None:
            os.mkdir(self._p(name))
        else:
            os.mkdir(name, dir_fd=self.fd)

    def rmdir(self, name: str) -> None:
        if self.fd is None:
            os.rmdir(self._p(name))
        else:
            os.rmdir(name, dir_fd=self.fd)

    def subdir(self, name: str, created: Optional[List[str]] = None) -> "_Dir":
        """Bind a child directory, never following a symlink. ``created`` lists directories this run makes."""
        child = os.path.join(self.path, name)
        flags = os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC

        def attempt() -> Optional[int]:
            try:
                if self.fd is None:  # fallback: a lexical check stands in for O_NOFOLLOW
                    if stat.S_ISLNK(os.lstat(child).st_mode):
                        raise OSError(errno.ELOOP, "symlink")
                    return os.open(child, os.O_RDONLY | _O_CLOEXEC | _O_DIRECTORY)
                return os.open(name, flags, dir_fd=self.fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    rel = os.path.relpath(child, self.tree.root)
                    problem = None if rel.startswith("..") else _parent_problem(self.tree.root, rel + "/x")
                    raise _ParentChanged(problem or "parent directory %s is a symlink or not a directory"
                                         % self.tree.shown(child))
                raise

        try:
            fd = attempt()
        except FileNotFoundError:
            if created is None:
                raise
            created.append(child)  # recorded before the syscall: a rollback that finds it empty removes it
            try:
                self.mkdir(name)
            except FileExistsError:
                created.remove(child)  # lost a race with another creator: it is theirs, not ours
            except OSError:
                created.remove(child)
                raise
            fd = attempt()
        if self.fd is None and fd is not None:  # fallback bound directories carry no handle
            os.close(fd)
            fd = None
        return _Dir(self.tree, child, fd)


class _Tree:
    """The consumer root as a trust anchor plus a cache of bound directories keyed by absolute path.

    The root (and, for a config saved outside the consumer, the nearest existing ancestor of that file) is opened
    by path exactly once. Everything below is reached by walking handles with ``O_NOFOLLOW``.
    """

    def __init__(self, root: str) -> None:
        self.root = os.path.normpath(root)
        self.dirs: Dict[str, _Dir] = {}
        self.use_fd = HAVE_DIR_FD

    def __enter__(self) -> "_Tree":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        for bound in self.dirs.values():
            bound.close()
        self.dirs.clear()

    def shown(self, path: str) -> str:
        return os.path.relpath(path, self.root) if path != self.root else "."

    def _inside(self, path: str) -> bool:
        return path == self.root or path.startswith(self.root + os.sep)

    def _anchor(self, path: str) -> _Dir:
        if not self.use_fd:
            if not os.path.isdir(path):
                raise NotADirectoryError(errno.ENOTDIR, "not a directory", path)
            return _Dir(self, path, None)
        return _Dir(self, path, os.open(path, os.O_RDONLY | _O_DIRECTORY | _O_CLOEXEC))

    def dir(self, abs_dir: str, created: Optional[List[str]] = None) -> _Dir:
        abs_dir = os.path.normpath(abs_dir)
        bound = self.dirs.get(abs_dir)
        if bound is not None:
            return bound
        if abs_dir == self.root or (not self._inside(abs_dir) and os.path.isdir(abs_dir)):
            bound = self._anchor(abs_dir)
        else:
            parent = self.dir(os.path.dirname(abs_dir), created)
            bound = parent.subdir(os.path.basename(abs_dir), created)
        self.dirs[abs_dir] = bound
        return bound

    def locate(self, abs_path: str, created: Optional[List[str]] = None) -> Tuple[_Dir, str]:
        abs_path = os.path.normpath(abs_path)
        return self.dir(os.path.dirname(abs_path), created), os.path.basename(abs_path)

    def evict(self, abs_dir: str) -> None:
        bound = self.dirs.pop(os.path.normpath(abs_dir), None)
        if bound is not None:
            bound.close()

    def fingerprint(self, abs_path: str) -> str:
        try:
            bound, name = self.locate(abs_path)
        except FileNotFoundError:
            return "absent"
        return bound.fingerprint(name)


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
        return is_config_destination(path)
    return allowed_destination(path)


def load_journal(root: str) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
    """Validate the whole journal (location, schema, ancestry, every staging record) without changing anything.

    Returns ``None`` when there is no journal; raises ``BlockedError`` when it cannot be trusted.
    """
    loaded = _load_journal(root)
    return None if loaded is None else (loaded[0], loaded[1])


def _load_journal(root: str) -> Optional[Tuple[str, List[Dict[str, Any]], _Ident]]:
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
    with _Tree(root) as tree:
        try:
            try:
                bound, name = tree.locate(journal)
                raw, ident, _ = bound.read_regular(name)  # non-blocking open, type checked on the descriptor
            except _NotRegular:
                raise unsafe("the journal is not a regular file")
            except FileNotFoundError:
                return None
            data = json.loads(raw.decode("utf-8"))
            problem = _journal_problem(data)
            if problem:
                raise ValueError(problem)
        except (OSError, ValueError, RecursionError) as exc:  # ValueError covers bad JSON and bad UTF-8
            raise BlockedError(
                "an interrupted generate left %s but it cannot be read (%s). Recovery: inspect the generated files "
                "with git status and git diff, delete %s, then rerun generate" % (JOURNAL_REL, exc, JOURNAL_REL))
        except _ParentChanged as exc:
            raise unsafe(str(exc))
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
                expected = os.path.relpath(tmp_path(os.path.join(root, item["path"]), token),
                                           root).replace(os.sep, "/")
                if staged["name"] != expected or not _destination_allowed(item):
                    bad.append("  %s: not the staging name of %s for run %s" % (staged["name"], item["path"], token))
                    continue
                try:
                    current = tree.fingerprint(os.path.join(root, staged["name"]))
                except _ParentChanged as exc:
                    raise unsafe(str(exc))
                if current != "absent" and current not in staged["states"]:
                    bad.append("  %s: found %s, the journal recorded %s" % (
                        staged["name"], current, " / ".join(staged["states"])))
    if bad:
        raise BlockedError(
            "an interrupted generate left %s but some files it names as staging files are not what it wrote:\n%s\n"
            "Nothing was changed and none of them were deleted. Recovery: inspect each path above (they may be "
            "your files), delete %s, remove only the staging files you recognise as stale, then rerun generate"
            % (JOURNAL_REL, "\n".join(bad), JOURNAL_REL))
    return token, entries, (ident[0], ident[1], None, None)


def recover(root: str, stderr: TextIO) -> None:
    """Handle a journal left by an interrupted run; raises ``BlockedError`` when unsafe.

    Every staging file is validated and unlinked as one object (``_Dir.remove_recorded``). If one turns out to
    have been replaced since it was checked, the others are still removed, the journal is KEPT, and the run
    blocks (exit 3) naming the foreign path. Once the user moves it aside a rerun completes.
    """
    loaded = _load_journal(root)
    if loaded is None:
        return
    journal = os.path.join(root, JOURNAL_REL)
    _, entries, journal_ident = loaded
    with _Tree(root) as tree:
        unknown: List[str] = []
        for item in entries:
            current = tree.fingerprint(os.path.join(root, item["path"]))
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
        foreign: List[str] = []
        try:
            for item in entries:  # validated above; each is re-validated and unlinked as ONE object right here
                for staged in item["staging"]:
                    try:
                        bound, name = tree.locate(os.path.join(root, staged["name"]))
                    except FileNotFoundError:
                        continue
                    if bound.remove_recorded(name, staged["states"]) in ("foreign", "mismatch"):
                        foreign.append("  " + staged["name"])
            if foreign:
                raise BlockedError(
                    "an interrupted generate left %s and these staging files are no longer what it wrote (replaced "
                    "or changed while recovery was running), so they were left untouched:\n%s\nEvery other staging "
                    "file was removed and %s was kept. Recovery: move or delete the path(s) above, then rerun "
                    "generate" % (JOURNAL_REL, "\n".join(foreign), JOURNAL_REL))
            bound, name = tree.locate(journal)
            if bound.unlink_owned(name, journal_ident) == "foreign":
                raise BlockedError("an interrupted generate left %s but it was replaced while recovery was running; "
                                   "it was left untouched. Recovery: inspect it, then rerun generate" % JOURNAL_REL)
        except _ParentChanged as exc:
            raise BlockedError("an interrupted generate left %s but recovery refuses to touch anything: %s. "
                               "Recovery: replace the symlink or odd path with a real directory, delete %s, then "
                               "rerun generate" % (JOURNAL_REL, exc, JOURNAL_REL))
    stderr.write("notice: an interrupted generate was found; every path is in its before or after state, "
                 "so it is being completed\n")


# ------------------------------------------------------------------- apply


class _Rec:
    """Rollback state for one destination, recorded BEFORE its syscall runs."""

    def __init__(self, op: Action, backup: Any, post: List[str]) -> None:
        self.op = op
        self.backup = backup
        self.pre = op.pre
        self.post = post
        self.done = False  # set after the syscall returns; rollback inspects the destination either way


class _Run:
    def __init__(self, root: str, plan: Plan) -> None:
        self.root = root
        self.plan = plan
        self.token = secrets.token_hex(8)
        self.tree = _Tree(root)
        self.created_dirs: List[str] = []
        self.tmps: List[Tuple[_Dir, str, List[_Ident]]] = []  # staging objects THIS run created, with identity
        self.journal_ident: Optional[_Ident] = None
        self.executed: List[_Rec] = []
        self.journal_body: Optional[bytes] = None
        self.outcomes: Dict[str, str] = {}
        self.done = 0
        fail = os.environ.get("AI_RULES_FAIL_AFTER", "")
        self.fail_after = int(fail) if fail.isdigit() else None

    def tmp(self, path: str) -> str:
        return tmp_path(path, self.token)

    def tmp_name(self, name: str) -> str:
        return "." + name + "." + self.token + TMP_SUFFIX

    def track(self, bound: _Dir, name: str, box: List[_Ident]) -> None:
        self.tmps.append((bound, name, box))

    def untrack(self, bound: _Dir, name: str) -> None:
        self.tmps = [(d, n, b) for d, n, b in self.tmps if not (d is bound and n == name)]

    def ensure_parent(self, path: str) -> None:
        self.tree.dir(os.path.dirname(path), created=self.created_dirs)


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


def _backup(bound: _Dir, name: str, pre: str) -> Any:
    if pre.startswith("file:"):
        data = bound.read_bytes(name)
        if "file:" + sha256_bytes(data) != pre:
            raise _Concurrent(bound.display(name))
        return ("file", data, stat.S_IMODE(bound.lstat(name).st_mode))
    if pre.startswith("link:"):
        return ("link", pre[5:])
    return None


def _step(run: _Run, op: Action, new_bytes: Optional[bytes]) -> str:
    if run.fail_after is not None and run.done >= run.fail_after:
        raise _Injected("injected failure after %d writes (AI_RULES_FAIL_AFTER)" % run.fail_after)
    for abs_path, rel, expect in run.plan.preconditions:
        if config_state(abs_path) != expect:
            raise _Concurrent(rel)
    bound, name = run.tree.locate(op.abs)
    if not bound.still_bound():
        raise _ParentChanged("parent directory %s was replaced (while writing %s)"
                             % (bound.display(), op.path))
    if bound.fingerprint(name) != op.pre:
        raise _Concurrent(op.path)
    post = _post_states(op, run.plan)
    if op.kind == "manifest" or (not op.delete and not op.is_link_op):
        post = ["file:" + sha256_bytes(new_bytes if new_bytes is not None else (op.new_bytes or b""))]
    rec = _Rec(op, _backup(bound, name, op.pre), post)
    run.executed.append(rec)  # pending: rollback inspects the destination whether or not the syscall ran
    outcome = "ok"
    if op.delete:
        bound.unlink(name)
    elif op.is_link_op:
        tmp = run.tmp_name(name)
        fallback = run.plan.desired[op.path].fallback_copy_of if op.path in run.plan.desired else None
        use_copy = bool(fallback) and os.environ.get("AI_RULES_FORCE_COPY_FALLBACK") == "1"
        if not use_copy:
            try:
                run.track(bound, tmp, [bound.symlink(str(op.new_link), tmp)])
            except FileExistsError:
                raise FileExistsError(errno.EEXIST, "staging name %s already exists (not created by this run, "
                                                    "left untouched)" % bound.display(tmp))
            except OSError:
                if not fallback:
                    raise
                use_copy = True
        if use_copy:
            source = run.plan.desired[str(fallback)]
            bound.write_excl(tmp, source.content, getattr(source, "mode", 0o644), run.track)
            outcome = "copy"
        bound.replace(tmp, name)
        run.untrack(bound, tmp)
    else:
        tmp = run.tmp_name(name)
        if op.kind == "manifest":
            bound.write_excl(tmp, new_bytes or b"", op.mode if op.mode is not None else 0o644, run.track)
        bound.replace(tmp, name)
        run.untrack(bound, tmp)
    rec.done = True
    run.done += 1
    return outcome


def _restore(run: _Run, rec: _Rec, bound: _Dir, name: str) -> None:
    if rec.backup is None:
        bound.unlink(name)
        return
    tmp = run.tmp_name(name) + "r"
    if rec.backup[0] == "file":
        bound.write_excl(tmp, rec.backup[1], rec.backup[2], run.track)
    else:
        run.track(bound, tmp, [bound.symlink(rec.backup[1], tmp)])
    bound.replace(tmp, name)
    run.untrack(bound, tmp)


def _reconcile(run: _Run, rec: _Rec, stderr: TextIO) -> bool:
    """Bring one destination back to its pre-image if (and only if) it holds what this run wrote."""
    op = rec.op
    bound, name = run.tree.locate(op.abs)
    current = bound.fingerprint(name)
    if current == rec.pre:
        return True  # never changed, or already back
    if current not in rec.post:
        stderr.write("not restored (changed since this run wrote it, your edit is kept): %s\n" % op.path)
        return False
    if rec.backup is None and rec.pre != "absent":
        stderr.write("could not restore %s: its previous state (%s) cannot be recreated\n" % (op.path, rec.pre))
        return False
    _restore(run, rec, bound, name)
    if bound.fingerprint(name) != rec.pre:
        stderr.write("could not restore %s: it does not match its previous state after restoring\n" % op.path)
        return False
    return True


def _rollback(run: _Run, stderr: TextIO, journal: str) -> bool:
    """Reconcile every recorded destination, remove only what this run created, and delete the journal last.

    Returns ``True`` only when every destination was verified equal to its pre-image.
    """
    clean = True
    for rec in reversed(run.executed):
        try:
            if not _reconcile(run, rec, stderr):
                clean = False
        except (OSError, _Concurrent) as exc:
            stderr.write("could not restore %s: %s\n" % (rec.op.path, exc))
            clean = False
    for bound, name, box in list(run.tmps):
        try:
            verdict = bound.unlink_owned(name, box[0])  # only the object this run created, if it is still there
        except OSError as exc:
            stderr.write("could not remove staging file %s: %s\n" % (bound.display(name), exc))
            clean = False
            continue
        run.untrack(bound, name)
        if verdict == "foreign":
            stderr.write("staging file %s was replaced by something else after this run created it; it was left "
                         "untouched\n" % bound.display(name))
            clean = False
    journal_dir = os.path.dirname(journal)

    def holds_journal(directory: str) -> bool:
        return journal_dir == directory or journal_dir.startswith(directory + os.sep)

    def remove_dirs(wanted: List[str]) -> bool:
        ok = True
        for directory in wanted:
            try:
                parent, name = run.tree.locate(directory)
                run.tree.evict(directory)
                parent.rmdir(name)
            except FileNotFoundError:
                pass
            except (OSError, _Concurrent) as exc:
                stderr.write("could not remove directory %s created by this run: %s\n"
                             % (os.path.relpath(directory, run.root), exc))
                ok = False
        return ok

    ordered = list(reversed(run.created_dirs))
    if not remove_dirs([d for d in ordered if not holds_journal(d)]):
        clean = False
    if clean and run.journal_body is not None:
        try:
            bound, name = run.tree.locate(journal)
            current = bound.fingerprint(name)
            if current == "file:" + sha256_bytes(run.journal_body) and run.journal_ident is not None:
                if bound.unlink_owned(name, run.journal_ident) == "foreign":
                    stderr.write("not removed (not the journal this run wrote): %s\n" % JOURNAL_REL)
                    clean = False
            elif current != "absent":
                stderr.write("not removed (not the journal this run wrote): %s\n" % JOURNAL_REL)
                clean = False
        except (OSError, _Concurrent) as exc:
            stderr.write("could not remove %s: %s\n" % (JOURNAL_REL, exc))
            clean = False
    if clean and not remove_dirs([d for d in ordered if holds_journal(d)]):
        clean = False
    return clean


def _prune(run: _Run, deleted: List[Action]) -> None:
    for op in deleted:
        rel_dir = os.path.dirname(op.path)
        while rel_dir.startswith(GENERATED_DIR + "/"):
            try:
                directory = os.path.join(run.root, rel_dir)
                parent, name = run.tree.locate(directory)
                run.tree.evict(directory)
                parent.rmdir(name)
            except (OSError, _Concurrent):
                break
            rel_dir = os.path.dirname(rel_dir)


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
        try:
            _apply(run, ops, all_ops, manifest, in_play, journal)
        except BaseException as exc:
            _fail(run, exc, stderr, journal)
            raise  # only reached for exceptions _fail leaves to the caller (it raises BlockedError otherwise)
    finally:
        run.tree.close()
    counts["released"] = counts.get("released", 0)
    return counts


def _apply(run: _Run, ops: List[Action], all_ops: List[Action], manifest: Action, in_play: bool,
           journal: str) -> None:
    root, plan = run.root, run.plan
    for abs_path, rel, expect in plan.preconditions:
        if config_state(abs_path) != expect:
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
    body = (json.dumps({"format": JOURNAL_FORMAT, "token": run.token, "entries": entries}, indent=2) + "\n"
            ).encode("utf-8")
    jdir, jname = run.tree.locate(journal)
    staged = jdir.write_excl(run.tmp_name(jname), body, 0o644, run.track)
    run.journal_ident = (staged[0], staged[1], None, None)  # a rename changes ctime, not the inode
    run.journal_body = body  # from here on a journal at the journal path with these bytes is this run's
    jdir.replace(run.tmp_name(jname), jname)
    run.untrack(jdir, run.tmp_name(jname))
    for op in ops:  # stage every new content before the first replacement
        if op.new_bytes is not None and not op.is_link_op and not op.delete:
            bound, name = run.tree.locate(op.abs)
            bound.write_excl(run.tmp_name(name), op.new_bytes, op.mode if op.mode is not None else 0o644, run.track)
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
    _prune(run, [o for o in ops if o.delete])
    if jdir.unlink_owned(jname, run.journal_ident) == "foreign":
        raise _Concurrent(JOURNAL_REL)


def _fail(run: _Run, exc: BaseException, stderr: TextIO, journal: str) -> None:
    """Roll back after any failure and raise the right outcome; returns only to let the caller re-raise."""
    root = run.root
    handled = isinstance(exc, (_Concurrent, OSError, KeyboardInterrupt))
    if os.environ.get("AI_RULES_SKIP_ROLLBACK") == "1" and handled:
        raise BlockedError("generate failed (%s); rollback skipped by AI_RULES_SKIP_ROLLBACK" % (exc or "interrupted"))
    try:
        clean = _rollback(run, stderr, journal)
    except BaseException as again:  # a second interrupt while rolling back: say so, keep the journal
        stderr.write("rollback itself was interrupted (%s)\n" % type(again).__name__)
        clean = False
    tail = "rolled back, nothing was changed" if clean else \
        "rollback was incomplete; see the messages above and %s, then rerun generate" % JOURNAL_REL
    if isinstance(exc, KeyboardInterrupt):
        raise BlockedError("generate was interrupted (cancelled) while writing; %s" % tail)
    if not isinstance(exc, Exception):  # SystemExit and the like: the exit goes on, after the truth is printed
        stderr.write("generate was interrupted (%s) while writing; %s\n" % (type(exc).__name__, tail))
        return
    if isinstance(exc, _ParentChanged):
        why = "a directory changed while generate was running: %s" % exc
    elif isinstance(exc, _Concurrent):
        why = "%s changed while generate was running" % exc
    elif isinstance(exc, OSError):
        path = getattr(exc, "filename", None)
        why = "%s%s" % (exc, " (%s)" % os.path.relpath(path, root) if path and os.path.isabs(path) else "")
    else:
        why = "unexpected %s: %s" % (type(exc).__name__, exc)
    raise BlockedError("generate failed: %s; %s" % (why, tail))
