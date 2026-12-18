"""F6: a FIFO (or other special file) in any consumer-side read position is refused, never opened.

Every run is a subprocess with a timeout, so a regression fails instead of hanging.
"""

from __future__ import annotations

import os
import signal
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.generator import engine_support as E

TIMEOUT = 10


def tree(root: Path) -> dict:
    """Path -> (type, content) without ever opening a special file (E.tree would block on a FIFO)."""
    entries = {}
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for name in sorted(dirnames + filenames):
            full = os.path.join(dirpath, name)
            mode = os.lstat(full).st_mode
            rel = os.path.relpath(full, str(root))
            if stat.S_ISREG(mode):
                with open(full, "rb") as handle:
                    entries[rel] = ("file", handle.read())
            elif stat.S_ISLNK(mode):
                entries[rel] = ("link", os.readlink(full))
            else:
                entries[rel] = ("other", stat.S_IFMT(mode))
    return entries


@unittest.skipUnless(hasattr(os, "mkfifo"), "os.mkfifo is not available")
class SpecialFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-special-")
        self.addCleanup(self.tmp.cleanup)
        self.root = E.make_consumer(Path(self.tmp.name), "consumer repo")
        self.install = str(E.ROOT / "install.sh")

    def run_install(self, *args):
        # A new session lets a timeout kill the whole tree; otherwise a hung grandchild keeps the pipes open.
        proc = subprocess.Popen(["bash", self.install] + list(args), cwd=str(self.root), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                                start_new_session=True)
        try:
            out, err = proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            self.fail("timed out after %ds: %s hung on a FIFO" % (TIMEOUT, " ".join(args)))
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)

    def generated(self):
        done = self.run_install("generate")
        self.assertEqual(done.returncode, 0, done.stderr)

    def fifo(self, rel):
        path = self.root / rel
        if path.exists() or path.is_symlink():
            path.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        os.mkfifo(str(path))
        return path

    def assert_refused_in_every_mode(self, extra=(), expect_text=None, codes=(3,)):
        before = tree(self.root)
        for mode in (["generate", "--check"], ["generate", "--dry-run"], ["generate"]):
            with self.subTest(mode=mode):
                done = self.run_install(*(mode + list(extra)))
                self.assertIn(done.returncode, codes, done.stdout + done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                if expect_text:
                    self.assertIn(expect_text, done.stdout + done.stderr)
                self.assertEqual(tree(self.root), before)

    def test_fifo_manifest(self):
        self.generated()
        self.fifo(".ai-rules-generated/manifest.json")
        self.assert_refused_in_every_mode(expect_text=".ai-rules-generated/manifest.json")

    def test_manifest_message_names_the_type(self):
        self.generated()
        self.fifo(".ai-rules-generated/manifest.json")
        done = self.run_install("generate", "--check")
        self.assertIn("FIFO", done.stdout + done.stderr)

    def test_fifo_discovered_config(self):
        self.fifo("ai-rules.yaml")
        self.assert_refused_in_every_mode(expect_text="ai-rules.yaml")

    def test_fifo_dot_config(self):
        self.fifo(".ai-rules")
        self.assert_refused_in_every_mode(expect_text=".ai-rules")

    def test_fifo_explicit_config(self):
        self.fifo("custom.yaml")
        self.assert_refused_in_every_mode(extra=["--config", "custom.yaml"], expect_text="custom.yaml")

    def test_fifo_generated_file(self):
        self.generated()
        self.fifo(".ai-rules-generated/AGENTS.md")
        self.assert_refused_in_every_mode(codes=(1, 3))

    def test_fifo_managed_block_host(self):
        self.generated()
        self.fifo("AGENTS.md")
        self.assert_refused_in_every_mode(codes=(1, 3))

    def test_fifo_init_target(self):
        self.fifo("ai-rules.yaml")
        before = tree(self.root)
        done = self.run_install("init", "--yes")
        self.assertIn(done.returncode, (2, 3), done.stdout + done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(tree(self.root), before)


if __name__ == "__main__":
    unittest.main()
