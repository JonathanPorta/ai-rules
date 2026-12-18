"""F7 (frontmatter insertion) and F8 (the repair line repeats the inputs the check used)."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.generator import engine_support as E

BEGIN = "<!-- ai-rules:generated:begin"
PLATFORMS = ["--no-config", "--set", 'platforms=["cursor","windsurf"]']
STUBS = (".cursor/rules/ai-rules.mdc", ".windsurf/rules/ai-rules.md")


def frontmatter(text: str):
    """The frontmatter lines between the first and the closing ``---`` line, or None."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        return None
    for index, line in enumerate(lines[1:], 1):
        if line == "---":
            return lines[1:index]
    return None


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-contracts-")
        self.addCleanup(self.tmp.cleanup)
        self.root = E.make_consumer(Path(self.tmp.name), "consumer repo")
        self.install = str(E.ROOT / "install.sh")

    def run_install(self, *args, cwd=None):
        return E.run_script(["bash", self.install] + list(args), cwd or self.root)


class FrontmatterInsert(Base):
    SHAPES = {
        "closer-only-no-newline": b"---\ndescription: mine\nalwaysApply: true\n---",
        "closer-with-newline": b"---\ndescription: mine\nalwaysApply: true\n---\n",
        "closer-crlf": b"---\r\ndescription: mine\r\nalwaysApply: true\r\n---\r\n",
        "closer-crlf-no-final-newline": b"---\r\ndescription: mine\r\nalwaysApply: true\r\n---",
        "body-without-final-newline": b"---\ndescription: mine\nalwaysApply: true\n---\nmy own text",
    }

    def test_block_starts_on_the_line_after_the_closer(self):
        for name, content in self.SHAPES.items():
            for stub in STUBS:
                with self.subTest(shape=name, stub=stub):
                    self.tearDownTree()
                    target = self.root / stub
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
                    before = frontmatter(content.decode().replace("\r\n", "\n"))
                    done = self.run_install("generate", *PLATFORMS)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    after_bytes = target.read_bytes()
                    self.assertTrue(after_bytes.startswith(content.split(b"---")[0] + b"---"))
                    text = after_bytes.decode().replace("\r\n", "\n")
                    self.assertEqual(frontmatter(text), before)
                    closer_end = text.index("\n---", 3) + 4
                    self.assertTrue(text[closer_end:].startswith("\n" + BEGIN) or text[closer_end:].startswith(BEGIN),
                                    repr(text[closer_end - 6:closer_end + 40]))
                    self.assertTrue(any(l.startswith(BEGIN) for l in text.splitlines()))
                    self.assertNotIn("---" + BEGIN, text)
                    if b"my own text" in content:
                        self.assertIn("my own text", text)
                    again = self.run_install("generate", *PLATFORMS)
                    self.assertEqual(again.returncode, 0, again.stderr)
                    self.assertEqual(target.read_bytes(), after_bytes)
                    check = self.run_install("generate", "--check", *PLATFORMS)
                    self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def tearDownTree(self):
        for rel in (".ai-rules-generated", ".cursor", ".windsurf", "AGENTS.md", "CLAUDE.md", ".claude", ".github"):
            path = self.root / rel
            if path.is_dir() and not path.is_symlink():
                subprocess.run(["rm", "-rf", str(path)], check=True)
            elif path.exists() or path.is_symlink():
                path.unlink()


class RepairCommand(Base):
    def drift(self, *args, cwd=None):
        done = self.run_install("generate", "--check", *args, cwd=cwd)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        lines = [l for l in done.stdout.splitlines() if l.startswith("repair: ")]
        self.assertEqual(len(lines), 1, done.stdout)
        return lines[0][len("repair: "):]

    def run_repair(self, command, cwd=None):
        done = E.run_script(["bash", "-c", command], cwd or self.root)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_no_options_prints_the_bare_command(self):
        self.assertEqual(self.drift(), "%s generate" % (E.ROOT / "install.sh"))

    def test_installed_package_bare_command_is_unchanged(self):
        E.install_package(self.root)
        done = E.run_script(["bash", str(self.root / ".ai-rules" / "install.sh"), "generate", "--check"], self.root)
        self.assertIn("repair: .ai-rules/install.sh generate\n", done.stdout)

    def test_config_with_a_space_is_repeated_and_works(self):
        (self.root / "my cfg").mkdir()
        (self.root / "my cfg" / "custom.json").write_text(json.dumps({"version": 1, "platforms": ["cursor"]}))
        (self.root / "ai-rules.yaml").write_text("version: 1\nplatforms: [claude]\n")
        command = self.drift("--config", "my cfg/custom.json")
        self.assertIn("--config 'my cfg/custom.json'", command)
        self.run_repair(command)
        again = self.run_install("generate", "--check", "--config", "my cfg/custom.json")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertTrue((self.root / ".cursor" / "rules" / "ai-rules.mdc").exists())

    def test_no_config_and_set_with_comma_and_space(self):
        (self.root / "ai-rules.yaml").write_text("version: 1\nplatforms: [claude]\n")
        compact = 'platforms=["claude","cursor"]'
        command = self.drift("--no-config", "--set", compact)
        self.assertIn("--no-config", command)
        self.assertIn("--set 'platforms=[\"claude\",\"cursor\"]'", command)
        self.run_repair(command)
        self.run_repair("rm -rf .ai-rules-generated AGENTS.md CLAUDE.md .claude .cursor")
        spaced = 'platforms=["claude", "cursor"]'
        command = self.drift("--no-config", "--set", spaced)
        self.assertIn("--set 'platforms=[\"claude\", \"cursor\"]'", command)
        self.run_repair(command)
        again = self.run_install("generate", "--check", "--no-config", "--set", spaced)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)

    def test_project_root_from_another_cwd(self):
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir()
        command = self.drift("--project-root", str(self.root), cwd=elsewhere)
        self.assertIn("--project-root", command)
        self.run_repair(command, cwd=elsewhere)
        again = self.run_install("generate", "--check", "--project-root", str(self.root), cwd=elsewhere)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertTrue((self.root / ".ai-rules-generated" / "manifest.json").exists())
        self.assertFalse((elsewhere / ".ai-rules-generated").exists())

    def test_relative_project_root_is_made_absolute(self):
        command = self.drift("--project-root", "..", cwd=self.root / "docs")
        self.assertIn("--project-root '%s'" % self.root.resolve(), command)


if __name__ == "__main__":
    unittest.main()
