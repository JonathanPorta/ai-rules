"""The generator warns on stderr when Git ignores a path it manages; stdout and exit codes never change."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from ai_rules_generator import engine, gitignored
from ai_rules_generator.manifest import JOURNAL_REL, MANIFEST_REL

from tests.generator import engine_support as E

SKILL = ".claude/skills/"
FIX = "!/.claude/\n/.claude/*\n!/.claude/skills\n"


def _run_git(root, env, *args):
    subprocess.run(["git", "-C", str(root)] + list(args), env=env, check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class WarningBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-ign-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / "globalignore").write_text(".claude/\n", encoding="utf-8")
        (self.base / "gitconfig").write_text("[core]\n\texcludesFile = %s\n" % (self.base / "globalignore"),
                                             encoding="utf-8")
        self.env = {"GIT_CONFIG_GLOBAL": str(self.base / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
                    "XDG_CONFIG_HOME": str(self.base / "xdg")}
        self.git_env = dict(os.environ, **self.env)
        self.root = E.make_consumer(self.base)
        (self.root / "ai-rules.yaml").write_text("version: 1\n", encoding="utf-8")

    def run_gen(self, *argv, root=None, env=None):
        return E.gen(root or self.root, list(argv), env=dict(self.env, **(env or {})))

    def clean_env(self):
        (self.base / "globalignore").write_text("", encoding="utf-8")

    def without_ignore(self, *argv, applied=False):
        """The same run in a fresh consumer whose global ignore is empty."""
        self.count = getattr(self, "count", 0) + 1
        other = E.make_consumer(self.base, "other-%d" % self.count)
        (other / "ai-rules.yaml").write_text("version: 1\n", encoding="utf-8")
        saved = (self.base / "globalignore").read_text(encoding="utf-8")
        (self.base / "globalignore").write_text("", encoding="utf-8")
        try:
            if applied:
                E.gen(other, ["generate"], env=self.env)
            return E.gen(other, list(argv), env=self.env)
        finally:
            (self.base / "globalignore").write_text(saved, encoding="utf-8")


class WarningTest(WarningBase):
    def assert_warned(self, err):
        self.assertIn("warning: git ignores these generated paths", err)
        self.assertRegex(err, r"\n  \.claude/skills/\S+  \(.*globalignore:1: \.claude/\)\n")
        self.assertIn("troubleshooting/#ignored-path", err)

    def test_check_warns_and_keeps_stdout_and_exit_code(self):
        self.assertEqual(self.run_gen("generate")[0], 0)
        code, out, err = self.run_gen("generate", "--check")
        self.assertEqual(code, 0)
        self.assert_warned(err)
        self.assertNotIn("drift", out)
        clean_code, clean_out, clean_err = self.without_ignore("generate", "--check", applied=True)
        self.assertEqual((code, out), (clean_code, clean_out))
        self.assertNotIn("warning", clean_err)

    def test_documented_fix_silences_the_warning(self):
        self.run_gen("generate")
        with open(self.root / ".gitignore", "a", encoding="utf-8") as handle:
            handle.write(FIX)
        code, _, err = self.run_gen("generate", "--check")
        self.assertEqual(code, 0)
        self.assertNotIn("warning", err)

    def test_drift_plus_ignored_path_exits_one_and_warns(self):
        self.run_gen("generate")
        victim = next((self.root / ".claude" / "skills").iterdir())
        target = victim.resolve()
        victim.unlink()
        victim.write_text("changed\n", encoding="utf-8")
        code, out, err = self.run_gen("generate", "--check")
        self.assertEqual(code, 1)
        self.assertIn("drift detected", out)
        self.assert_warned(err)
        self.assertTrue(target.exists())

    def test_apply_and_dry_run_warn_with_unchanged_codes_and_stdout(self):
        for argv in (["generate", "--dry-run"], ["generate"]):
            code, out, err = self.run_gen(*argv)
            clean_code, clean_out, clean_err = self.without_ignore(*argv)
            self.assertEqual((code, out), (clean_code, clean_out), argv)
            self.assertEqual(code, 0)
            self.assert_warned(err)
            self.assertNotIn("warning", clean_err)

    def test_warning_names_manifest_and_not_journal(self):
        (self.base / "globalignore").write_text(".ai-rules-generated/\n", encoding="utf-8")
        crash = {"AI_RULES_FAIL_AFTER": "5", "AI_RULES_SKIP_ROLLBACK": "1"}
        self.assertEqual(self.run_gen("generate", env=crash)[0], 3)
        self.assertTrue((self.root / JOURNAL_REL).exists(), "the journal must exist and be covered by the rule")
        code, _, err = self.run_gen("generate", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("interrupted", err)
        self.assertIn("\n  %s  (" % MANIFEST_REL, err)
        self.assertRegex(err, r"\n  %s  \(.*globalignore:1: \.ai-rules-generated/\)\n" % re.escape(MANIFEST_REL))
        self.assertNotIn(".apply-journal", err.split("see https://")[0].split("warning: git ignores")[1])
        seen = []
        with mock.patch.object(engine, "warn_ignored", lambda root, paths, stderr: seen.append(set(paths))):
            self.run_gen("generate", "--dry-run")
        self.assertEqual(len(seen), 1)
        self.assertIn(MANIFEST_REL, seen[0])
        self.assertNotIn(JOURNAL_REL, seen[0])

    def test_not_a_git_repository_is_silent(self):
        plain = self.base / "plain"
        plain.mkdir()
        (plain / "ai-rules.yaml").write_text("version: 1\n", encoding="utf-8")
        argv = ["generate", "--check", "--project-root", str(plain)]
        code, out, err = self.run_gen(*argv, root=plain)
        self.assertNotIn("warning", err)
        self.assertEqual(code, 1)
        self.assertIn("drift detected", out)

    def test_git_missing_from_path_is_silent(self):
        def no_git(*args, **kwargs):
            raise FileNotFoundError("git")

        fake = types.SimpleNamespace(run=no_git, PIPE=subprocess.PIPE, SubprocessError=subprocess.SubprocessError)
        with mock.patch.object(gitignored, "subprocess", fake):
            code, out, err = self.run_gen("generate", "--dry-run")
        self.assertEqual(code, 0)
        self.assertNotIn("warning", err)
        self.assertIn("would create", out)
        with mock.patch.dict(os.environ, {"PATH": str(self.base / "no-such-dir")}):
            self.assertEqual(gitignored.ignored_paths(self.root, [".claude/skills/x"]), [])

    def test_git_failing_is_silent(self):
        plain = self.base / "plain"
        plain.mkdir()
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(gitignored.ignored_paths(plain, [".claude/skills/x"]), [])  # git exits 128

    def test_tracked_ignored_path_is_not_reported(self):
        paths = [".claude/skills/a", ".claude/skills/b"]
        for name in paths:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text("x\n", encoding="utf-8")
        _run_git(self.root, self.git_env, "add", "-f", paths[0])
        with mock.patch.dict(os.environ, self.env):
            found = gitignored.ignored_paths(self.root, paths)
        self.assertEqual([item.path for item in found], [paths[1]])
        self.assertEqual(found[0].pattern, ".claude/")
        self.assertEqual(found[0].line, "1")


class InteractiveInitTest(WarningBase):
    WARNING = "warning: git ignores these generated paths"

    def setUp(self):
        super().setUp()
        (self.root / "ai-rules.yaml").unlink()

    def init(self, answers):
        real = subprocess.run
        calls = []

        def counting(cmd, *args, **kwargs):
            if cmd[:2] == ["git", "check-ignore"]:
                calls.append(cmd)
            return real(cmd, *args, **kwargs)

        fake = types.SimpleNamespace(run=counting, PIPE=subprocess.PIPE, SubprocessError=subprocess.SubprocessError)
        with mock.patch.object(gitignored, "subprocess", fake):
            result = E.gen(self.root, ["init"], stdin=answers, tty=True, env=self.env)
        return result, calls

    def test_confirmed_init_warns_once_before_the_prompt_and_runs_git_once(self):
        (code, out, err), calls = self.init("y\ny\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(err.count(self.WARNING), 1)
        self.assertEqual(len(calls), 1)
        self.assertTrue((self.root / "ai-rules.yaml").exists())

    def test_declined_init_warns_once_and_writes_nothing(self):
        before = E.tree(self.root)
        (code, out, err), calls = self.init("y\nn\n")
        self.assertEqual(code, 2)
        self.assertEqual(err.count(self.WARNING), 1)
        self.assertIn("nothing was written", err)
        self.assertEqual(len(calls), 1)
        self.assertEqual(E.tree(self.root), before)

    def test_init_yes_and_dry_run_still_warn_once(self):
        for argv in (["init", "--yes"], ["init", "--dry-run", "--yes"]):
            other = E.make_consumer(self.base, "r-%d" % len(argv))
            code, _, err = E.gen(other, argv, env=self.env)
            self.assertEqual(code, 0, err)
            self.assertEqual(err.count(self.WARNING), 1, argv)


class ParserTest(unittest.TestCase):
    def test_negated_pattern_is_not_reported(self):
        raw = b"a.gitignore\x002\x00!/.claude/skills\x00.claude/skills/x\x00" \
              b"g\x001\x00.claude/\x00.claude/other\x00"
        found = gitignored.parse_check_ignore(raw)
        self.assertEqual([i.path for i in found], [".claude/other"])
        self.assertEqual(found[0], gitignored.IgnoredPath(".claude/other", "g", "1", ".claude/"))

    def test_empty_output(self):
        self.assertEqual(gitignored.parse_check_ignore(b""), [])
        self.assertEqual(gitignored.warning_text([]), "")


if __name__ == "__main__":
    unittest.main()
