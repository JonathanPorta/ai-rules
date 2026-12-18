"""install.sh front door, missing-runtime behavior and the setup.sh guard."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.generator import engine_support as E


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-dispatch-")
        self.addCleanup(self.tmp.cleanup)
        self.root = E.make_consumer(Path(self.tmp.name), "consumer repo")

    def sh(self, script, *args, cwd=None, env=None, stdin=None):
        return E.run_script(["bash", str(script)] + list(args), cwd or self.root, env, stdin)


class InstallDispatch(Base):
    def test_installed_package_from_a_nested_directory_with_a_space(self):
        E.install_package(self.root)
        nested = self.root / "docs" / "deep dir"
        nested.mkdir(parents=True)
        done = self.sh(self.root / ".ai-rules" / "install.sh", "generate", cwd=nested)
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
        self.assertTrue((self.root / ".ai-rules-generated" / "manifest.json").exists())
        self.assertFalse((nested / ".ai-rules-generated").exists())
        check = self.sh(self.root / ".ai-rules" / "install.sh", "generate", "--check", cwd=nested)
        self.assertEqual(check.returncode, 0)

    def test_symlinked_install_script_is_followed(self):
        E.install_package(self.root)
        link = Path(self.tmp.name) / "bin-link.sh"
        os.symlink(str(self.root / ".ai-rules" / "install.sh"), str(link))
        done = self.sh(link, "generate", "--dry-run")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_generator_only_user_with_an_external_checkout(self):
        external = E.package_copy()
        done = self.sh(external / "install.sh", "generate")
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
        self.assertTrue((self.root / ".ai-rules-generated" / "AGENTS.md").exists())
        self.assertFalse((self.root / ".ai-rules").exists())

    def test_piped_bootstrap_points_to_the_installed_script(self):
        before = E.tree(self.root)
        script = (E.ROOT / "install.sh").read_bytes()
        done = E.run_script(["bash", "-s", "--", "init"], self.root, stdin=script)
        self.assertEqual(done.returncode, 3)
        self.assertIn(".ai-rules/install.sh init", done.stderr.decode())
        self.assertEqual(E.tree(self.root), before)

    def test_generator_source_checkout_is_refused(self):
        done = self.sh(E.ROOT / "install.sh", "generate", cwd=E.ROOT)
        self.assertEqual(done.returncode, 2, done.stdout)
        self.assertIn("refusing", done.stderr)

    def test_help_lists_the_new_commands_and_legacy_options(self):
        done = self.sh(E.ROOT / "install.sh", "--help")
        self.assertEqual(done.returncode, 0)
        for text in ("init", "generate", "--check", "--dry-run"):
            self.assertIn(text, done.stdout)


class MissingRuntime(Base):
    def test_missing_environment_exits_3_with_the_setup_command(self):
        empty = Path(self.tmp.name) / "empty home"
        empty.mkdir()
        env = {"AI_RULES_GENERATOR_HOME": str(empty)}
        done = self.sh(E.ROOT / "install.sh", "generate", env=env)
        self.assertEqual(done.returncode, 3)
        self.assertIn("make -C", done.stderr)
        self.assertIn("setup", done.stderr)
        self.assertEqual(done.stdout, "")

    def test_legacy_commands_work_without_the_environment(self):
        E.install_package(self.root)
        empty = Path(self.tmp.name) / "empty home"
        empty.mkdir()
        env = {"AI_RULES_GENERATOR_HOME": str(empty), "AI_RULES_LATEST_TAG": "v9.9.9"}
        check = self.sh(self.root / ".ai-rules" / "install.sh", "--check", env=env)
        self.assertEqual(check.returncode, 0)
        self.assertIn("ai-rules status:", check.stdout)
        self.assertEqual(self.sh(self.root / ".ai-rules" / "install.sh", "--help", env=env).returncode, 0)
        listed = self.sh(self.root / ".ai-rules" / "setup.sh", "--list", env=env)
        self.assertEqual(listed.returncode, 0)

    def test_no_python_exits_3_with_the_prerequisite(self):
        bin_dir = Path(self.tmp.name) / "bin"
        bin_dir.mkdir()
        for tool in ("bash", "env", "dirname", "readlink", "git", "cat", "sed", "grep", "cut", "uname", "tr"):
            found = shutil.which(tool)
            if found:
                os.symlink(found, str(bin_dir / tool))
        # An interpreter override from the caller's environment would defeat
        # the point of this test, so it is cleared along with PATH.
        done = self.sh(E.ROOT / "install.sh", "generate", env={"PATH": str(bin_dir), "AI_RULES_PYTHON": ""})
        self.assertEqual(done.returncode, 3)
        self.assertIn("Python 3.9 or newer is required", done.stderr)


class SetupGuard(Base):
    def setUp(self):
        super().setUp()
        E.install_package(self.root)

    def test_legacy_setup_before_generation_is_unchanged(self):
        done = E.run_setup(self.root)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.root / "CLAUDE.md").exists())

    def test_setup_refuses_after_generation_and_writes_nothing(self):
        done = self.sh(self.root / ".ai-rules" / "install.sh", "generate")
        self.assertEqual(done.returncode, 0, done.stderr)
        before = E.tree(self.root)
        for extra in ([], ["--dry-run"], ["--platforms", "cursor"], ["--force"]):
            blocked = E.run_setup(self.root, *extra)
            self.assertEqual(blocked.returncode, 1, extra)
            self.assertIn(".ai-rules/install.sh generate", blocked.stderr)
            self.assertIn("generate --check", blocked.stderr)
            self.assertEqual(E.tree(self.root), before)
        self.assertEqual(E.run_setup(self.root, "--list").returncode, 0)
        self.assertEqual(E.run_setup(self.root, "--help").returncode, 0)

    def test_setup_check_keeps_its_report_and_adds_one_note(self):
        self.sh(self.root / ".ai-rules" / "install.sh", "generate")
        with_note = E.run_setup(self.root, "--check")
        manifest = self.root / ".ai-rules-generated" / "manifest.json"
        hidden = manifest.with_name("manifest.hidden")
        manifest.rename(hidden)
        plain = E.run_setup(self.root, "--check")
        hidden.rename(manifest)
        self.assertEqual(with_note.returncode, plain.returncode)
        self.assertEqual(with_note.stderr, plain.stderr)
        self.assertTrue(with_note.stdout.startswith(plain.stdout))
        note = with_note.stdout[len(plain.stdout):]
        self.assertIn("generate --check", note)
        self.assertEqual(len(note.strip().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
