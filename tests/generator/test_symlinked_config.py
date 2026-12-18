"""T1: a config that is a symlink to a regular file is usable, and both kinds of concurrent change are caught."""

from __future__ import annotations

import io
import os
import unittest
from pathlib import Path

from ai_rules_generator import apply as A
from tests.generator import engine_support as E
from tests.generator.test_ownership import Base, _ScriptedStdin

TARGET = "cfg/real.yaml"


class SymlinkedConfig(Base):
    def link(self, name="ai-rules.yaml", target=TARGET, content="version: 1\n"):
        self.put(target, content)
        os.symlink(target if "/" not in name else os.path.join("..", target), str(self.root / name))

    def during_apply(self, action):
        """Run ``action`` after planning and before the first write."""
        real = A._preflight

        def preflight(root, ops):
            real(root, ops)
            action()

        A._preflight = preflight
        self.addCleanup(setattr, A, "_preflight", real)

    def test_discovered_symlink_generates_checks_and_previews(self):
        self.link()
        self.read_only(["generate", "--dry-run"], 0)
        self.applied("generate")
        self.assertTrue((self.root / "ai-rules.yaml").is_symlink())
        self.clean()
        self.read_only(["init", "--yes"], 0)

    def test_explicit_config_symlink(self):
        self.put("real.json", '{"version": 1}\n')
        os.symlink("real.json", str(self.root / "link.json"))
        self.read_only(["generate", "--dry-run", "--config", "link.json"], 0)
        self.applied("generate", "--config", "link.json")
        self.clean(["--config", "link.json"])

    def test_target_bytes_changed_between_read_and_write_block(self):
        self.link()
        self.during_apply(lambda: self.put(TARGET, "version: 1\n# edited\n"))
        code, out, err = self.gen("generate")
        self.assertEqual(code, 3, err)
        self.assertIn("changed while generate was running", err)
        self.assertFalse((self.root / ".ai-rules-generated").exists())

    def test_retarget_to_other_content_blocks(self):
        self.link()
        self.put("cfg/other.yaml", "version: 1\nskills: false\n")

        def retarget():
            os.unlink(str(self.root / "ai-rules.yaml"))
            os.symlink("cfg/other.yaml", str(self.root / "ai-rules.yaml"))

        self.during_apply(retarget)
        code, out, err = self.gen("generate")
        self.assertEqual(code, 3, err)
        self.assertIn("changed while generate was running", err)
        self.assertFalse((self.root / ".ai-rules-generated").exists())

    def test_retarget_to_identical_bytes_also_blocks(self):
        # The link string is part of the recorded input: a different file is a different input.
        self.link()
        self.put("cfg/same.yaml", "version: 1\n")

        def retarget():
            os.unlink(str(self.root / "ai-rules.yaml"))
            os.symlink("cfg/same.yaml", str(self.root / "ai-rules.yaml"))

        self.during_apply(retarget)
        self.assertEqual(self.gen("generate")[0], 3)

    def test_replaced_by_a_regular_file_with_same_bytes_blocks(self):
        self.link()

        def replace():
            os.unlink(str(self.root / "ai-rules.yaml"))
            self.put("ai-rules.yaml", "version: 1\n")

        self.during_apply(replace)
        self.assertEqual(self.gen("generate")[0], 3)

    def test_init_does_not_save_through_or_over_a_symlink(self):
        self.link()
        before = self.snap()
        stdin = _ScriptedStdin("\n".join(self.config_session("y")) + "\n")
        code, out, err = self.init(stdin)
        self.assertEqual(code, 3, (out, err))
        self.assertIn("ai-rules.yaml", err)
        self.assertIn("symlink", err)
        self.assertIn(TARGET, err)
        self.assertNotIn("changed since init read it", err)
        self.assertSnapshotEqual(before)
        self.assertTrue((self.root / "ai-rules.yaml").is_symlink())

    def test_init_creating_through_a_dangling_symlink_is_refused_clearly(self):
        os.symlink("nowhere/real.yaml", str(self.root / "ai-rules.yaml"))
        before = self.snap()
        code, out, err = self.gen("init", "--yes")
        self.assertEqual(code, 3, (out, err))
        self.assertIn("symlink", err)
        self.assertNotIn("Traceback", err)
        self.assertSnapshotEqual(before)

    def test_dangling_directory_and_fifo_links_give_clear_errors(self):
        os.symlink("missing.yaml", str(self.root / "dangling.yaml"))
        os.symlink("docs", str(self.root / "dirlink.yaml"))
        cases = [("dangling.yaml", 2, "does not exist"), ("dirlink.yaml", 2, "directory")]
        if hasattr(os, "mkfifo"):
            os.mkfifo(str(self.root / "pipe"))
            os.symlink("pipe", str(self.root / "pipelink.yaml"))
            cases.append(("pipelink.yaml", 3, "FIFO"))
        for name, code, text in cases:
            with self.subTest(config=name):
                got = self.read_only(["generate", "--check", "--config", name], code)
                self.assertIn(text, got[1] + got[2])
                self.assertNotIn("Traceback", got[2])

    def config_session(self, *answers):
        from tests.generator import inputs_support as S
        return S.session_lines(S.WIZARD / "vault.session") + list(answers)

    def init(self, stdin, **kw):
        from ai_rules_generator import cli
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["init"], stdin=stdin, stdout=out, stderr=err, cwd=self.root, package_root=E.ROOT,
                        is_tty=True, **kw)
        return code, out.getvalue(), err.getvalue()


if __name__ == "__main__":
    unittest.main()
