"""F6: a file swapped for a FIFO between the check and the read can never hang a run."""

from __future__ import annotations

import os
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from ai_rules_generator import safefile
from ai_rules_generator.errors import BlockedError
from tests.generator import engine_support as E

TIMEOUT = 10

# Runs cli.main with every open of ``TARGET`` preceded, once, by replacing that path with a FIFO.
DRIVER = textwrap.dedent('''
    import builtins, io, os, sys
    from pathlib import Path
    from ai_rules_generator import cli
    target, package = sys.argv[1], sys.argv[2]
    argv = sys.argv[3:]
    state = {"done": False}

    def swap():
        if not state["done"]:
            state["done"] = True
            os.unlink(target)
            os.mkfifo(target)

    def wrap(real):
        def opener(path, *a, **k):
            if isinstance(path, (str, bytes, Path)) and os.fspath(path) == target:
                swap()
            return real(path, *a, **k)
        return opener

    os.open = wrap(os.open)
    io.open = wrap(io.open)
    builtins.open = wrap(builtins.open)
    sys.exit(cli.main(argv, cwd=Path.cwd(), package_root=Path(package)))
''')


@unittest.skipUnless(hasattr(os, "mkfifo"), "os.mkfifo is not available")
class SwappedForAFifo(unittest.TestCase):
    CASES = {
        "manifest": (".ai-rules-generated/manifest.json", "ai-rules.yaml", []),
        "discovered-config": ("ai-rules.yaml", "ai-rules.yaml", []),
        "explicit-config": ("custom.yaml", "custom.yaml", ["--config", "custom.yaml"]),
        "host-file": ("AGENTS.md", "ai-rules.yaml", []),
        "generated-file": (".ai-rules-generated/AGENTS.md", "ai-rules.yaml", []),
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-swap-")
        self.addCleanup(self.tmp.cleanup)
        self.root = E.make_consumer(Path(self.tmp.name), "consumer repo")

    def run_driver(self, target, argv):
        proc = subprocess.Popen(
            [str(E.ROOT / "generator" / "run.sh"), "--python", "-c", DRIVER, str(self.root.resolve() / target),
             str(E.ROOT)]
            + argv, cwd=str(self.root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True, start_new_session=True)
        try:
            out, err = proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)  # only the process group this test started
            proc.communicate()
            self.fail("timed out after %ds: %s hung on a swapped FIFO" % (TIMEOUT, argv))
        return proc.returncode, out, err

    def test_swapped_inputs_are_refused_promptly(self):
        for name, (target, config, extra) in self.CASES.items():
            for mode in (["generate"], ["generate", "--check"], ["generate", "--dry-run"]):
                with self.subTest(case=name, mode=mode):
                    self.root = E.make_consumer(Path(self.tmp.name), "c %s %s" % (name, "-".join(mode)))
                    (self.root / config).write_text("version: 1\nplatforms: [claude, amp]\n", encoding="utf-8")
                    first = E.run_script(["bash", str(E.ROOT / "install.sh"), "generate"] + extra, self.root)
                    self.assertEqual(first.returncode, 0, first.stderr)
                    code, out, err = self.run_driver(target, mode + extra)
                    self.assertIn(code, (1, 3), (out, err))
                    self.assertNotIn("Traceback", err)
                    self.assertTrue(stat.S_ISFIFO(os.lstat(str(self.root / target)).st_mode))


class ReadRegular(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-readreg-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_regular_file_and_symlink_to_one_are_read(self):
        (self.dir / "a").write_bytes(b"one\r\ntwo")
        os.symlink("a", str(self.dir / "link"))
        self.assertEqual(safefile.read_regular(str(self.dir / "a")), b"one\r\ntwo")
        self.assertEqual(safefile.read_regular(str(self.dir / "link")), b"one\r\ntwo")
        with self.assertRaises(OSError):
            safefile.read_regular(str(self.dir / "link"), follow_symlinks=False)

    def test_dir_fd_is_honoured(self):
        (self.dir / "a").write_bytes(b"x")
        fd = os.open(str(self.dir), os.O_RDONLY)
        self.addCleanup(os.close, fd)
        self.assertEqual(safefile.read_regular("a", dir_fd=fd), b"x")

    def test_directory_and_missing_path(self):
        with self.assertRaises(BlockedError) as caught:
            safefile.read_regular(str(self.dir))
        self.assertIn("directory", str(caught.exception))
        with self.assertRaises(FileNotFoundError):
            safefile.read_regular(str(self.dir / "missing"))

    @unittest.skipUnless(hasattr(os, "mkfifo") and hasattr(signal, "alarm"), "needs mkfifo and alarm")
    def test_a_fifo_with_a_writer_is_refused_not_read(self):
        fifo = str(self.dir / "pipe")
        os.mkfifo(fifo)
        writer = os.open(fifo, os.O_RDWR)
        self.addCleanup(os.close, writer)
        os.write(writer, b"data")
        signal.signal(signal.SIGALRM, lambda *a: (_ for _ in ()).throw(AssertionError("read_regular hung")))
        signal.alarm(TIMEOUT)
        try:
            with self.assertRaises(BlockedError) as caught:
                safefile.read_regular(fifo)
        finally:
            signal.alarm(0)
        self.assertIn("FIFO", str(caught.exception))
        self.assertIn(fifo, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
