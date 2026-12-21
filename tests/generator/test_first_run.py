"""First run: interactive init offers to create the generator environment.

No test here uses the network. A stub interpreter (AI_RULES_PYTHON) stands in
for the download: it creates a fake venv whose python logs pip calls and
otherwise runs the real interpreter. One test uses the real pip with
PIP_NO_INDEX=1, which fails without touching the network.
"""

from __future__ import annotations

import os
import pty
import select
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.generator import engine_support as E
from tests.generator.test_writer_lock import BUSY, Holder

RUN_SH = E.ROOT / "generator" / "run.sh"
TIMEOUT = 20

OFFER_LINES = (
    "'init' can create it now: a one-time download of pinned, hash-checked packages (network needed).",
    "It is stored outside this repository, in ",
)
PROMPT = "Create it now? [y/N] "
WRITE = "Write the config and the generated files? [y/N] "
MISSING = "the generator environment is missing for Python"
FAILED = "ai-rules generator: the generator environment could not be created (see the output above)."
FAILED_2 = "ai-rules generator: Nothing in this repository was changed. When the network is available, run:"


def write_stub(directory: Path, log: Path, pip_status: int) -> Path:
    """An interpreter that creates venvs whose python logs pip and runs the real one."""
    real = sys.executable
    stub = directory / "stub-python"
    stub.write_text(
        '#!/bin/sh\n'
        'if [ "$1" = "-I" ] && [ "$2" = "-m" ] && [ "$3" = "venv" ]; then\n'
        '  echo "venv $4" >> "%(log)s"\n'
        '  mkdir -p "$4/bin"\n'
        '  printf \'%%s\\n\' \'#!/bin/sh\' \\\n'
        '    \'if [ "$1" = "-I" ] && [ "$2" = "-m" ] && [ "$3" = "pip" ]; then\' \\\n'
        '    \'  echo "pip $*" >> "%(log)s"\' \\\n'
        '    \'  exit %(pip)d\' \\\n'
        '    \'fi\' \\\n'
        '    \'exec "%(real)s" "$@"\' > "$4/bin/python"\n'
        '  chmod +x "$4/bin/python"\n'
        '  exit 0\n'
        'fi\n'
        'exec "%(real)s" "$@"\n' % {"log": log, "pip": pip_status, "real": real})
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return stub


class Term:
    """A child process attached to a pseudo-terminal (stdin, stdout and stderr)."""

    def __init__(self, args, cwd, env, stdout_pipe=False):
        self.master, slave = pty.openpty()
        full = dict(os.environ)
        full.update(env)
        self.proc = subprocess.Popen(
            args, cwd=str(cwd), env=full, stdin=slave, stderr=slave,
            stdout=subprocess.PIPE if stdout_pipe else slave, close_fds=True)
        os.close(slave)
        self.text = ""

    def read_until(self, needle):
        deadline = time.monotonic() + TIMEOUT
        while needle not in self.text:
            left = deadline - time.monotonic()
            if left <= 0:
                self.kill()
                raise AssertionError("timed out waiting for %r; saw %r" % (needle, self.text))
            ready, _, _ = select.select([self.master], [], [], left)
            if not ready:
                continue
            try:
                chunk = os.read(self.master, 4096)
            except OSError:
                chunk = b""
            if not chunk:
                self.kill()
                raise AssertionError("output ended before %r; saw %r" % (needle, self.text))
            self.text += chunk.decode("utf-8", "replace").replace("\r\n", "\n")

    def send(self, line):
        os.write(self.master, line.encode())

    def finish(self):
        """Read to the end of the output and return the exit status."""
        deadline = time.monotonic() + TIMEOUT
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                self.kill()
                raise AssertionError("timed out waiting for exit; saw %r" % self.text)
            ready, _, _ = select.select([self.master], [], [], min(left, 1))
            if ready:
                try:
                    chunk = os.read(self.master, 4096)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                self.text += chunk.decode("utf-8", "replace").replace("\r\n", "\n")
            elif self.proc.poll() is not None:
                break
        code = self.proc.wait(timeout=TIMEOUT)
        os.close(self.master)
        if self.proc.stdout:
            self.proc.stdout.close()
        return code

    def kill(self):
        self.proc.kill()
        self.proc.wait()


class Base(unittest.TestCase):
    pip_status = 0

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-first-run-")
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = E.make_consumer(base, "consumer repo")
        self.home = base / "empty home"
        self.home.mkdir()
        self.log = base / "calls.log"
        self.log.touch()
        self.stub = write_stub(base, self.log, self.pip_status)
        self.env = {"AI_RULES_GENERATOR_HOME": str(self.home), "AI_RULES_PYTHON": str(self.stub)}
        self.before = E.tree(self.root)
        self.status = self.porcelain()  # the fixture repository starts with a dirty tree

    def calls(self):
        return self.log.read_text().splitlines()

    def venvs(self):
        return sorted(p for p in self.home.glob("venv-*"))

    def ready_venvs(self):
        return [p for p in self.venvs() if (p / ".ai-rules-ready").exists()]

    def run_plain(self, *args, stdin=subprocess.DEVNULL, env=None):
        full = dict(os.environ)
        full.update(self.env)
        full.update(env or {})
        return subprocess.run(["bash", str(RUN_SH)] + list(args), cwd=str(self.root), env=full, stdin=stdin,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                              timeout=TIMEOUT)

    def term(self, *args, stdout_pipe=False, env=None):
        merged = dict(self.env)
        merged.update(env or {})
        return Term(["bash", str(RUN_SH)] + list(args), self.root, merged, stdout_pipe)

    def porcelain(self):
        return subprocess.run(["git", "-C", str(self.root), "status", "--porcelain"],
                              stdout=subprocess.PIPE, universal_newlines=True).stdout

    def assert_consumer_untouched(self):
        self.assertEqual(E.tree(self.root), self.before)
        self.assertEqual(self.porcelain(), self.status)

    def assert_missing_message(self, text):
        self.assertIn(MISSING, text)
        self.assertIn("Legacy install and setup commands do not need it. To create it, run:", text)
        self.assertIn("make -C", text)


class Accept(Base):
    def test_offer_text_and_accept_runs_setup_then_the_wizard(self):
        t = self.term("init")
        t.read_until(PROMPT)
        for line in OFFER_LINES:
            self.assertIn("ai-rules generator: " + line, t.text)
        self.assertIn("ai-rules generator: the generator environment is missing for Python ", t.text)
        self.assertEqual(self.calls(), [])  # nothing runs before the answer
        t.send("y\n")
        t.read_until("Accept all current values?")
        self.assertEqual(len(self.ready_venvs()), 1)
        self.assertEqual([c.split()[0] for c in self.calls()], ["venv", "pip"])
        self.assertIn(str(self.ready_venvs()[0]), t.text)
        t.send("q\n")
        code = t.finish()
        self.assertEqual(code, 2, t.text)
        self.assertIn("cancelled; nothing was written", t.text)
        self.assert_consumer_untouched()

    def test_yes_in_any_case_is_accepted(self):
        t = self.term("init")
        t.read_until(PROMPT)
        t.send("YeS\n")
        t.read_until("Accept all current values?")
        t.send("q\n")
        t.finish()
        self.assertEqual(len(self.ready_venvs()), 1)

    def test_second_run_does_not_prompt_or_set_up_again(self):
        t = self.term("init")
        t.read_until(PROMPT)
        t.send("y\n")
        t.read_until("Accept all current values?")
        t.send("q\n")
        t.finish()
        again = self.term("init")
        again.read_until("Accept all current values?")
        self.assertNotIn(PROMPT, again.text)
        again.send("q\n")
        again.finish()
        self.assertEqual([c.split()[0] for c in self.calls()], ["venv", "pip"])

    def test_options_the_shell_recognises_still_get_the_offer(self):
        for extra in (["--no-config"], ["--set", "workflows.shared-local=edit-only"],
                      ["--set=workflows.shared-local=edit-only"], ["--project-root", str(self.root)],
                      ["--project-root=" + str(self.root)], ["--config", "x.yaml"], ["--config=x.yaml"]):
            t = self.term("init", *extra)
            t.read_until(PROMPT)
            t.send("n\n")
            self.assertEqual(t.finish(), 3, extra)
        self.assertEqual(self.calls(), [])


class Decline(Base):
    def check_declined(self, answer):
        t = self.term("init")
        t.read_until(PROMPT)
        t.send(answer)
        return t, t.finish()

    def test_n_and_empty_line_decline(self):
        for answer in ("n\n", "\n", "maybe\n", "yess\n"):
            t, code = self.check_declined(answer)
            self.assertEqual(code, 3, answer)
            self.assert_missing_message(t.text)
            self.assertEqual(self.calls(), [])
            self.assertEqual(self.venvs(), [])
            self.assertEqual(list(self.home.iterdir()), [])
            self.assert_consumer_untouched()

    def test_end_of_input_declines(self):
        t = self.term("init")
        t.read_until(PROMPT)
        t.send("\x04")  # end of file in canonical mode, at the start of a line
        code = t.finish()
        self.assertEqual(code, 3, t.text)
        self.assert_missing_message(t.text)
        self.assertEqual(self.calls(), [])
        self.assertEqual(list(self.home.iterdir()), [])
        self.assert_consumer_untouched()


class NoOffer(Base):
    def assert_old_behaviour(self, done):
        self.assertEqual(done.returncode, 3)
        self.assertEqual(done.stdout, "")
        self.assertNotIn(PROMPT, done.stderr)
        self.assertNotIn("can create it now", done.stderr)
        self.assert_missing_message(done.stderr)
        self.assertEqual(len([l for l in done.stderr.splitlines() if l]), 3)
        self.assertEqual(self.calls(), [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_never_download_commands_keep_the_old_message(self):
        for args in (["init", "--yes"], ["init", "--help"], ["init", "-h"], ["init", "--dry-run"],
                     ["generate"], ["generate", "--check"], ["generate", "--print-config"]):
            self.assert_old_behaviour(self.run_plain(*args))

    def test_bare_install_never_downloads(self):
        done = subprocess.run(["bash", str(E.ROOT / "install.sh"), "--check"], cwd=str(self.root),
                              env=dict(os.environ, **self.env, AI_RULES_LATEST_TAG="v9.9.9"),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=TIMEOUT)
        self.assertEqual(self.calls(), [])
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertNotIn(PROMPT, done.stderr)

    def test_init_without_a_terminal(self):
        self.assert_old_behaviour(self.run_plain("init"))
        self.assert_old_behaviour(self.run_plain("init", stdin=subprocess.PIPE))

    def test_init_with_a_terminal_flag_that_blocks_the_offer_on_a_terminal(self):
        for extra in (["--yes"], ["--dry-run"], ["--help"], ["-h"], ["--bogus"], ["--no-conf"], ["--yes=1"],
                      ["--set"], ["--set", "--yes"], ["--"], ["--proj", "x"], ["stray"]):
            t = self.term("init", *extra)
            code = t.finish()
            self.assertEqual(code, 3, (extra, t.text))
            self.assertNotIn(PROMPT, t.text, extra)
            self.assert_missing_message(t.text)
        self.assertEqual(self.calls(), [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_stderr_not_a_terminal(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        full = dict(os.environ)
        full.update(self.env)
        proc = subprocess.run(["bash", str(RUN_SH), "init"], cwd=str(self.root), env=full, stdin=slave,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                              timeout=TIMEOUT)
        os.close(slave)
        self.assert_old_behaviour(proc)

    def test_stdin_not_a_terminal_but_stderr_is(self):
        master, slave = pty.openpty()
        full = dict(os.environ)
        full.update(self.env)
        proc = subprocess.run(["bash", str(RUN_SH), "init"], cwd=str(self.root), env=full,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=slave, timeout=TIMEOUT)
        out = os.read(master, 65536).decode()  # before the slave closes: its buffer is dropped then
        os.close(slave)
        os.close(master)
        self.assertEqual(proc.returncode, 3)
        self.assertNotIn(PROMPT, out)
        self.assertIn(MISSING, out)
        self.assertEqual(self.calls(), [])

    def test_warm_cache_never_prompts(self):
        t = self.term("init")
        t.read_until(PROMPT)
        t.send("y\n")
        t.read_until("Accept all current values?")
        t.send("q\n")
        t.finish()
        warm = self.term("init", "--bogus")
        self.assertEqual(warm.finish(), 2, warm.text)
        self.assertNotIn(PROMPT, warm.text)
        self.assertNotIn(MISSING, warm.text)
        self.assertEqual(len(self.calls()), 2)


class SetupFailure(Base):
    pip_status = 1

    def assert_failure_output(self, text):
        self.assertIn(FAILED, text)
        self.assertIn(FAILED_2, text)
        self.assertIn("  make -C ", text)
        self.assertTrue(text.rstrip().endswith("setup"), text)

    def test_failed_pip_leaves_no_ready_environment_and_next_run_still_reports_missing(self):
        t = self.term("init")
        t.read_until(PROMPT)
        t.send("y\n")
        code = t.finish()
        self.assertEqual(code, 3, t.text)
        self.assert_failure_output(t.text)
        self.assertEqual([c.split()[0] for c in self.calls()], ["venv", "pip"])
        self.assertEqual(self.ready_venvs(), [])
        self.assertEqual(self.venvs(), [])  # the staging directory is removed as well
        self.assert_consumer_untouched()
        again = self.run_plain("generate")
        self.assertEqual(again.returncode, 3)
        self.assert_missing_message(again.stderr)

    def test_explicit_setup_keeps_its_failure_status_and_cleans_up(self):
        done = self.run_plain("--setup")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(self.venvs(), [])


class BusyWriter(Base):
    def untracked_and_ignored(self):
        return subprocess.run(["git", "-C", str(self.root), "status", "--porcelain", "--ignored"],
                              stdout=subprocess.PIPE, universal_newlines=True).stdout

    def test_accepted_offer_then_a_busy_writer_changes_nothing_and_the_retry_needs_no_offer(self):
        ignored_before = self.untracked_and_ignored()
        t = self.term("init")
        t.read_until(PROMPT)
        t.send("y\n")
        t.read_until("Accept all current values?")
        self.assertEqual(len(self.ready_venvs()), 1)  # the environment lives outside the consumer
        t.send("y\n")
        t.read_until(WRITE)
        holder = Holder(self.root)  # another writer takes the lock after the preview, before apply
        self.addCleanup(holder.stop)
        t.send("y\n")
        code = t.finish()
        self.assertEqual(code, 3, t.text)
        self.assertIn(BUSY, t.text.replace("\n", " ").replace("ai-rules generator: ", ""))
        self.assert_consumer_untouched()
        self.assertEqual(self.untracked_and_ignored(), ignored_before)
        self.assertFalse((self.root / "ai-rules.yaml").exists())
        self.assertFalse((self.root / ".ai-rules-generated").exists())
        calls = self.calls()
        holder.release()
        again = self.term("init")
        again.read_until("Accept all current values?")
        self.assertNotIn(PROMPT, again.text)
        again.send("y\n")
        again.read_until(WRITE)
        again.send("y\n")
        self.assertEqual(again.finish(), 0, again.text)
        self.assertNotIn(PROMPT, again.text)
        self.assertEqual(self.calls(), calls)  # no second setup
        self.assertTrue((self.root / "ai-rules.yaml").exists())
        self.assertTrue((self.root / ".ai-rules-generated" / "AGENTS.md").exists())


class RealPipOffline(Base):
    def test_real_pip_without_an_index_fails_cleanly(self):
        real = {"AI_RULES_PYTHON": sys.executable, "PIP_NO_INDEX": "1"}
        t = self.term("init", env=real)
        t.read_until(PROMPT)
        t.send("y\n")
        code = t.finish()
        self.assertEqual(code, 3, t.text)
        self.assertIn(FAILED, t.text)
        self.assertEqual(self.ready_venvs(), [])
        self.assert_consumer_untouched()
        again = self.run_plain("generate", env=real)
        self.assertEqual(again.returncode, 3)
        self.assert_missing_message(again.stderr)


if __name__ == "__main__":
    unittest.main()
