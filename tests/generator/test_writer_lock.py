"""One writer per consumer repository: a kernel advisory lock on the consumer root directory."""

from __future__ import annotations

import errno
import os
import select
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest import mock

from ai_rules_generator import cli, engine, lock
from ai_rules_generator.manifest import JOURNAL_REL
from tests.generator import engine_support as E
from tests.generator import inputs_support as S
from tests.generator.engine_support import ROOT

BUSY = ("blocked: another ai-rules run is writing to this repository; nothing was changed. "
        "Wait for it to finish, then run the command again.")
CRASH = {"AI_RULES_FAIL_AFTER": "5", "AI_RULES_SKIP_ROLLBACK": "1"}
TIMEOUT = 30

HOLDER = (
    "import sys\n"
    "from ai_rules_generator.lock import writer_lock\n"
    "with writer_lock(sys.argv[1]):\n"
    "    sys.stdout.write('held\\n'); sys.stdout.flush()\n"
    "    sys.stdin.read()\n")
PROBE = (
    "import sys\n"
    "from ai_rules_generator.lock import Busy, writer_lock\n"
    "try:\n"
    "    with writer_lock(sys.argv[1]):\n"
    "        print('free')\n"
    "except Busy:\n"
    "    print('busy')\n")


def child_env(extra=None):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "generator"), AI_RULES_PACKAGE_ROOT=str(ROOT),
               PYTHONDONTWRITEBYTECODE="1")
    env.update(extra or {})
    return env


def probe(root) -> str:
    run = subprocess.run([sys.executable, "-c", PROBE, str(root)], env=child_env(), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, universal_newlines=True, timeout=TIMEOUT)
    assert run.returncode == 0, run.stderr
    return run.stdout.strip()


def cli_run(root, *argv, env=None):
    run = subprocess.run([sys.executable, "-m", "ai_rules_generator"] + list(argv), cwd=str(root), env=child_env(env),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=TIMEOUT)
    return run.returncode, run.stdout, run.stderr


class Holder:
    """A helper process that holds the writer lock on ``root`` until released or killed."""

    def __init__(self, root):
        self.proc = subprocess.Popen([sys.executable, "-c", HOLDER, str(root)], env=child_env(), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        ready, _, _ = select.select([self.proc.stdout], [], [], TIMEOUT)
        if not ready or self.proc.stdout.readline() != "held\n":
            self.stop()
            raise AssertionError("helper did not take the lock: %s" % self.proc.stderr.read())

    def release(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=TIMEOUT)

    def kill(self):
        os.kill(self.proc.pid, signal.SIGKILL)
        self.proc.wait(timeout=TIMEOUT)

    def stop(self):
        if self.proc.poll() is None:
            os.kill(self.proc.pid, signal.SIGKILL)
        self.proc.wait(timeout=TIMEOUT)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except (OSError, ValueError):
                pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-lock-")
        self.addCleanup(self.tmp.cleanup)
        self.root = E.make_consumer(Path(self.tmp.name))

    def hold(self, root=None):
        holder = Holder(root or self.root)
        self.addCleanup(holder.stop)
        return holder

    def snap(self, root=None):
        return S.snapshot(root or self.root)


class Contention(Base):
    def test_second_writer_is_blocked_and_changes_nothing(self):
        holder = self.hold()
        before = self.snap()
        code, out, err = cli_run(self.root, "generate")
        self.assertEqual(code, 3)
        self.assertEqual(err.strip().splitlines(), [BUSY])
        self.assertEqual(self.snap(), before)
        holder.release()
        code, out, err = cli_run(self.root, "generate")
        self.assertEqual(code, 0, err)

    def test_live_run_is_not_recovered(self):
        self.assertEqual(E.gen(self.root, ["generate"], env=CRASH)[0], 3)
        self.assertTrue((self.root / JOURNAL_REL).exists())
        holder = self.hold()
        before = self.snap()
        code, out, err = cli_run(self.root, "generate")
        self.assertEqual(code, 3)
        self.assertEqual(err.strip().splitlines(), [BUSY])
        self.assertEqual(self.snap(), before)
        holder.release()
        code, out, err = cli_run(self.root, "generate")
        self.assertEqual(code, 0, err)
        self.assertIn("interrupted", err)

    def test_killed_holder_leaves_no_lock(self):
        self.assertEqual(E.gen(self.root, ["generate"], env=CRASH)[0], 3)
        holder = self.hold()
        holder.kill()
        code, out, err = cli_run(self.root, "generate")
        self.assertEqual(code, 0, err)
        self.assertIn("interrupted", err)

    def test_unrelated_consumers_do_not_block_each_other(self):
        other = E.make_consumer(Path(self.tmp.name), "second")
        self.hold()
        code, out, err = cli_run(other, "generate")
        self.assertEqual(code, 0, err)


class HeldForTheWholeWrite(Base):
    def test_lock_covers_recovery_and_execution(self):
        self.assertEqual(E.gen(self.root, ["generate"], env=CRASH)[0], 3)
        seen = {}

        def wrap(name):
            real = getattr(engine, name)

            def wrapper(*args, **kwargs):
                seen.setdefault(name, []).append(probe(self.root))
                return real(*args, **kwargs)
            return wrapper

        with mock.patch.object(engine, "recover", wrap("recover")), mock.patch.object(engine, "execute", wrap("execute")):
            code, out, err = E.gen(self.root, ["generate"])
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, {"recover": ["busy"], "execute": ["busy"]})
        self.assertEqual(probe(self.root), "free")

    def test_failed_run_releases_the_lock(self):
        code, out, err = E.gen(self.root, ["generate"], env={"AI_RULES_FAIL_AFTER": "5"})
        self.assertEqual(code, 3)
        self.assertEqual(probe(self.root), "free")
        self.assertEqual(E.gen(self.root, ["generate"])[0], 0)


class ReadOnlyModes(Base):
    def test_read_only_modes_ignore_a_held_lock(self):
        modes = [["generate", "--check"], ["generate", "--dry-run"], ["generate", "--print-config"]]
        free = [cli_run(self.root, *m) for m in modes]
        self.hold()
        held = [cli_run(self.root, *m) for m in modes]
        for a, b in zip(free, held):
            self.assertEqual((a[0], a[1]), (b[0], b[1]))
        self.assertEqual([c[0] for c in held][1:], [0, 0])

    def test_check_and_dry_run_never_acquire(self):
        with mock.patch.object(engine, "writer_lock", side_effect=AssertionError("lock taken")):
            self.assertIn(E.gen(self.root, ["generate", "--check"])[0], (0, 1))
            self.assertEqual(E.gen(self.root, ["generate", "--dry-run"])[0], 0)
        self.assertEqual(probe(self.root), "free")


class InteractiveInit(Base):
    def test_lock_is_free_while_asking_and_busy_while_applying(self):
        seen = []

        def make_input(stdin, stdout):
            def ask(prompt):
                seen.append(("ask", probe(self.root)))
                return "y"
            return ask

        real_execute = engine.execute

        def execute(*args, **kwargs):
            seen.append(("apply", probe(self.root)))
            return real_execute(*args, **kwargs)

        with mock.patch.object(cli, "_make_input", make_input), \
                mock.patch.object(cli, "run_wizard", lambda *a, **k: seen.append(("wizard", probe(self.root))) or {}), \
                mock.patch.object(engine, "execute", execute):
            code, out, err = E.gen(self.root, ["init"], tty=True)
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [("wizard", "free"), ("ask", "free"), ("apply", "busy")])
        self.assertEqual(probe(self.root), "free")


@contextmanager
def unavailable(kind, root):
    """Make the writer lock impossible to establish, in one of four ways."""
    real_open = os.open
    if kind == "enolck":
        patch = mock.patch("fcntl.flock", side_effect=OSError(errno.ENOLCK, "no locks"))
    elif kind == "ebadf":
        patch = mock.patch("fcntl.flock", side_effect=OSError(errno.EBADF, "bad descriptor"))
    elif kind == "open":
        def deny(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.path.realpath(path) == os.path.realpath(root):
                raise OSError(errno.EACCES, "denied")
            return real_open(path, *args, **kwargs)
        patch = mock.patch.object(lock.os, "open", deny)
    else:
        patch = mock.patch.object(lock, "fcntl", None)
    with patch:
        yield


KINDS = ("enolck", "ebadf", "open", "nofcntl")


class LockUnavailable(Base):
    """Entry used: ``cli.main`` in-process through ``E.gen``."""

    def run_refused(self, kind, env=None):
        calls = []
        wrapped = {}
        for name in ("recover", "execute"):
            real = getattr(engine, name)
            wrapped[name] = (lambda real, name: lambda *a, **k: calls.append(name) or real(*a, **k))(real, name)
        before = self.snap()
        with unavailable(kind, self.root), mock.patch.multiple(engine, **wrapped):
            code, out, err = E.gen(self.root, ["generate"], env=env)
        return code, err, calls, before

    def check_refused(self, kind, env=None):
        code, err, calls, before = self.run_refused(kind, env)
        self.assertEqual(code, 3, err)
        lines = err.strip().splitlines()
        self.assertEqual(len(lines), 1, err)
        self.assertTrue(lines[0].startswith("blocked: cannot lock this repository for writing ("), err)
        self.assertIn("nothing was changed", lines[0])
        self.assertNotIn("Traceback", err)
        self.assertEqual(calls, [])
        self.assertEqual(self.snap(), before)
        self.assertEqual(probe(self.root), "free")

    def test_pending_changes_are_not_written(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                self.check_refused(kind)

    def test_leftover_journal_is_not_recovered(self):
        self.assertEqual(E.gen(self.root, ["generate"], env=CRASH)[0], 3)
        self.assertTrue((self.root / JOURNAL_REL).exists())
        for kind in KINDS:
            with self.subTest(kind=kind):
                self.check_refused(kind)

    def test_init_yes_is_refused(self):
        before = self.snap()
        with unavailable("enolck", self.root):
            code, out, err = E.gen(self.root, ["init", "--yes"])
        self.assertEqual(code, 3, err)
        self.assertIn("blocked: cannot lock this repository for writing (", err)
        self.assertEqual(self.snap(), before)

    def test_read_only_modes_still_work(self):
        modes = [["generate", "--check"], ["generate", "--dry-run"], ["generate", "--print-config"]]
        normal = [E.gen(self.root, m)[:2] for m in modes]
        for kind in KINDS:
            with self.subTest(kind=kind), unavailable(kind, self.root):
                self.assertEqual([E.gen(self.root, m)[:2] for m in modes], normal)

    def test_uncontended_writer_still_succeeds(self):
        code, out, err = E.gen(self.root, ["generate"])
        self.assertEqual((code, err), (0, ""))


class Fallbacks(Base):
    def test_nothing_is_left_behind(self):
        other = E.make_consumer(Path(self.tmp.name), "second")
        self.assertEqual(E.gen(self.root, ["generate"])[0], 0)
        with mock.patch.object(engine, "writer_lock", lambda root: nullcontext()):
            self.assertEqual(E.gen(other, ["generate"])[0], 0)
        self.assertEqual(E.tree(self.root), E.tree(other))


if __name__ == "__main__":
    unittest.main()
