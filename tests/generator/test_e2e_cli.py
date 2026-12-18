"""AC5 end to end: preview, apply, check, init, inputs, determinism, safety."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_rules_generator.plan import unified
from tests.generator import engine_support as E
from tests.generator import inputs_support as S

VAULT_YAML = (S.EXAMPLES / "vault" / "ai-rules.yaml").read_text()
VAULT_JSON = (S.EXAMPLES / "vault" / "ai-rules.json").read_text()
HEADER = re.compile(r"^## (.+?): (\w+) \(", re.M)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-e2e-")
        self.addCleanup(self.tmp.cleanup)
        self.root = E.make_consumer(Path(self.tmp.name))

    def gen(self, *argv, **kw):
        return E.gen(self.root, list(argv), **kw)

    def put(self, rel, text, mode=None):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if mode is not None:
            os.chmod(str(path), mode)
        return path


class PreviewMatchesApply(Base):
    def check_preview(self, argv):
        code, preview, err = self.gen("generate", "--dry-run", *argv)
        self.assertEqual((code, err), (0, ""))
        before = E.tree(self.root)
        self.assertEqual(self.gen("generate", "--dry-run", *argv)[1], preview)
        self.assertEqual(E.tree(self.root), before, "dry-run wrote something")
        self.assertEqual(self.gen("generate", *argv)[0], 0)
        after = E.tree(self.root)
        changed = sorted(p for p in set(before) | set(after)
                         if before.get(p) != after.get(p) and "dir" not in (before.get(p, ("",))[0], after.get(p, ("",))[0]))
        shown = sorted(m.group(1) for m in HEADER.finditer(preview))
        self.assertEqual(shown, changed)
        for path in changed:
            old, new = before.get(path), after.get(path)
            if (new or old)[0] == "link":
                if old:
                    self.assertIn("unlink: %s -> %s\n" % (path, old[1]), preview)
                if new:
                    self.assertIn("link: %s -> %s\n" % (path, new[1]), preview)
            else:
                expected = unified(path, old[2] if old else None, new[2] if new else None)
                self.assertTrue(expected, path)
                self.assertIn(expected, preview, path)
        return preview

    def test_fresh_default(self):
        preview = self.check_preview([])
        self.assertIn("--- /dev/null\n+++ b/.ai-rules-generated/AGENTS.md", preview)
        self.assertIn("link: .claude/skills/prd-authoring -> ../../.ai-rules-generated/skills/prd-authoring", preview)

    def test_vault_config(self):
        self.put("ai-rules.yaml", VAULT_YAML)
        self.check_preview([])

    def test_config_change_shows_removals(self):
        self.gen("generate")
        self.put("ai-rules.yaml", "version: 1\nrules:\n  human-copyable-outputs: false\n")
        preview = self.check_preview([])
        self.assertIn("+++ /dev/null", preview)
        self.assertIn("12-human-copyable-outputs.md: remove", preview)

    def test_link_removal_is_shown(self):
        self.gen("generate")
        preview = self.check_preview(["--set", "skills=false"])
        self.assertIn("unlink: .claude/skills/prd-authoring -> ../../.ai-rules-generated/skills/prd-authoring", preview)

    def test_adoption_of_a_legacy_setup(self):
        pkg = E.install_package(self.root)
        self.assertEqual(E.run_setup(self.root).returncode, 0)
        with open(str(self.root / "CLAUDE.md"), "a") as handle:
            handle.write("\nMy own claude notes.\n")
        before_pkg = E.tree(self.root)
        code, preview, err = E.gen(self.root, ["generate", "--dry-run"], package_root=pkg)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("adopt", preview)
        self.assertEqual(E.tree(self.root), before_pkg)
        code, out, err = E.gen(self.root, ["generate"], package_root=pkg)
        self.assertEqual((code, err), (0, ""))
        after = E.tree(self.root)
        shown = sorted(m.group(1) for m in HEADER.finditer(preview))
        changed = sorted(p for p in set(before_pkg) | set(after)
                         if before_pkg.get(p) != after.get(p) and "dir" not in (before_pkg.get(p, ("",))[0], after.get(p, ("",))[0]))
        self.assertEqual(shown, changed)
        for path in changed:
            new, old = after.get(path), before_pkg.get(path)
            if new and new[0] == "link":
                self.assertIn("link: %s -> %s\n" % (path, new[1]), preview)
            elif new:
                self.assertIn(unified(path, old[2] if old else None, new[2]), preview)


class SecondRunAndCheck(Base):
    def test_second_generation_changes_no_bytes_or_mtimes(self):
        self.gen("generate")
        before = E.tree(self.root)
        mtimes = {p: os.lstat(str(self.root / p)).st_mtime_ns for p in before}
        code, out, err = self.gen("generate")
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"created 0, updated 0, removed 0, unchanged \d+")
        self.assertEqual(E.tree(self.root), before)
        self.assertEqual({p: os.lstat(str(self.root / p)).st_mtime_ns for p in before}, mtimes)

    def test_clean_check_is_zero_and_prints_ok(self):
        self.gen("generate")
        code, out, err = self.gen("generate", "--check")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith("ok"))

    def test_missing_managed_file_and_link_and_manifest_are_drift_then_fixed(self):
        self.gen("generate")
        for victim in (".ai-rules-generated/rules/04-validation-first.md", ".claude/skills/prd-authoring",
                       ".ai-rules-generated/manifest.json", "CLAUDE.md"):
            with self.subTest(victim):
                path = self.root / victim
                path.unlink()
                before = E.tree(self.root)
                code, out, err = self.gen("generate", "--check")
                self.assertEqual((code, err), (1, ""))
                self.assertIn(victim, out)
                self.assertIn("repair: ", out)
                self.assertEqual(E.tree(self.root), before, "check must never repair")
                self.assertEqual(self.gen("generate")[0], 0)
                self.assertEqual(self.gen("generate", "--check")[0], 0)

    def test_stale_output_after_a_config_change(self):
        self.gen("generate")
        self.put("ai-rules.yaml", "version: 1\nworkflows:\n  shared-local: edit-only\n")
        code, out, _ = self.gen("generate", "--check")
        self.assertEqual(code, 1)
        self.assertIn("AGENTS.md", out)
        self.assertIn("manifest", out)
        self.assertEqual(self.gen("generate")[0], 0)
        self.assertEqual(self.gen("generate", "--check")[0], 0)

    def test_user_edits_in_managed_content_are_blocked_everywhere(self):
        self.gen("generate")
        for rel, find, repl in ((".ai-rules-generated/AGENTS.md", "Choose", "Pick"),
                                ("CLAUDE.md", "Apply the route", "Skip the route")):
            with self.subTest(rel):
                path = self.root / rel
                original = path.read_text()
                path.write_text(original.replace(find, repl, 1))
                before = E.tree(self.root)
                code, out, err = self.gen("generate", "--check")
                self.assertEqual(code, 1)
                self.assertIn("%s: conflict" % rel, out)
                self.assertIn("blocked on apply", out)
                code, out, err = self.gen("generate")
                self.assertEqual(code, 3)
                self.assertIn(rel, err)
                self.assertEqual(out, "")
                self.assertEqual(E.tree(self.root), before, "nothing may be partially written")
                code, out, err = self.gen("generate", "--dry-run")
                self.assertEqual(code, 3)
                self.assertIn(rel, err)
                self.assertIn(rel, out)
                path.write_text(original)

    def test_changed_block_reports_in_check_and_refuses_apply_but_other_drift_waits(self):
        self.gen("generate")
        (self.root / ".ai-rules-generated/rules/04-validation-first.md").unlink()
        (self.root / "CLAUDE.md").write_text("changed\n" + (self.root / "CLAUDE.md").read_text().replace("Apply", "Ignore"))
        before = E.tree(self.root)
        self.assertEqual(self.gen("generate")[0], 3)
        self.assertEqual(E.tree(self.root), before)


class UserDataSurvives(Base):
    def test_text_modes_frontmatter_and_unrelated_files_survive(self):
        self.put("CLAUDE.md", "# Mine\nkeep this\n", mode=0o600)
        self.put("AGENTS.md", "# Agents\nuser text\n", mode=0o640)
        user_mdc = "---\ndescription: mine\n---\nmy rule\n"
        self.put(".cursor/rules/ai-rules.mdc", user_mdc)
        platforms = ["--set", 'platforms=["claude","cursor"]']
        self.assertEqual(self.gen("generate", *platforms)[0], 0)
        self.assertEqual(os.stat(str(self.root / "CLAUDE.md")).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(str(self.root / "AGENTS.md")).st_mode & 0o777, 0o640)
        text = (self.root / "AGENTS.md").read_text()
        self.assertTrue(text.endswith("\n# Agents\nuser text\n"))
        # user edits outside the markers, then a change that rewrites a block
        (self.root / "AGENTS.md").write_text("# Top\n" + text + "\nbottom\n")
        mdc = (self.root / ".cursor/rules/ai-rules.mdc").read_text()
        self.assertTrue(mdc.startswith("---\ndescription: mine\n---\n"))
        self.assertEqual(self.gen("generate", "--check", *platforms)[0], 0)
        self.assertEqual(self.gen("generate", *platforms, "--set", "workflows.shared-local=edit-only")[0], 0)
        after = (self.root / "AGENTS.md").read_text()
        self.assertTrue(after.startswith("# Top\n") and after.endswith("\n# Agents\nuser text\n\nbottom\n"))
        self.assertIn("edit-only", after.lower().replace("-", "-"))
        self.assertEqual(os.stat(str(self.root / "AGENTS.md")).st_mode & 0o777, 0o640)
        self.assertEqual((self.root / "README.md").read_text(), "hello, edited\n")
        self.assertEqual((self.root / "scratch.txt").read_text(), "untracked\n")

    def test_git_state_is_untouched_by_every_command(self):
        before = E.git_state(self.root)
        for argv in (["generate"], ["generate", "--dry-run"], ["generate", "--check"],
                     ["generate", "--print-config"], ["generate"], ["init", "--yes"]):
            with self.subTest(argv):
                self.gen(*argv)
                self.assertEqual(E.git_state(self.root), before)
        self.assertEqual(E.git_state(self.root)["unrelated"], [" M README.md", "?? scratch.txt"])


class FourVaultInputs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-vault-")
        self.addCleanup(self.tmp.cleanup)

    def consumer(self, name):
        return E.make_consumer(Path(self.tmp.name), name)

    def normalized(self, root):
        return {k: v for k, v in E.tree(root).items() if k not in ("ai-rules.yaml", "ai-rules.json")}

    def test_all_four_inputs_render_identical_bytes(self):
        results = {}
        root = self.consumer("yaml")
        (root / "ai-rules.yaml").write_text(VAULT_YAML)
        self.assertEqual(E.gen(root, ["generate"])[0], 0)
        results["yaml"] = self.normalized(root)
        root = self.consumer("json")
        (root / "ai-rules.json").write_text(VAULT_JSON)
        self.assertEqual(E.gen(root, ["generate"])[0], 0)
        results["json"] = self.normalized(root)
        root = self.consumer("cli")
        self.assertEqual(E.gen(root, ["generate", "--no-config"] + S.VAULT_SETS)[0], 0)
        results["cli"] = self.normalized(root)
        root = self.consumer("wizard")
        lines = S.session_lines(S.WIZARD / "vault.session") + ["y"]
        code, out, err = E.gen(root, ["init"], stdin="\n".join(lines) + "\n", tty=True)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((root / "ai-rules.yaml").read_text(), (S.WIZARD / "vault.expected.yaml").read_text())
        results["wizard"] = self.normalized(root)
        base = results["yaml"]
        self.assertIn(".ai-rules-generated/manifest.json", base)
        for name, tree in results.items():
            self.assertEqual(tree, base, name)


class Determinism(unittest.TestCase):
    def test_same_bytes_in_different_directories_and_packages(self):
        with tempfile.TemporaryDirectory(prefix="ai-rules-det-") as one, \
                tempfile.TemporaryDirectory(prefix="ai-rules det ") as two:
            a = E.make_consumer(Path(one), "consumer")
            b = E.make_consumer(Path(two), "another consumer dir")
            self.assertEqual(E.gen(a, ["generate"])[0], 0)
            self.assertEqual(E.gen(b, ["generate"], package_root=E.package_copy())[0], 0)
            ta, tb = E.tree(a), E.tree(b)
            self.assertEqual(ta, tb)
            self.assertEqual((a / ".ai-rules-generated/manifest.json").read_bytes(),
                             (b / ".ai-rules-generated/manifest.json").read_bytes())
            for value in ta.values():
                if value[0] == "file":
                    self.assertNotIn(one.encode(), value[2])
                    self.assertNotIn(two.encode(), value[2])


class InitTests(Base):
    def test_init_yes_creates_config_outputs_and_manifest(self):
        code, out, err = self.gen("init", "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((self.root / "ai-rules.yaml").read_text(), "version: 1\n")
        self.assertTrue((self.root / ".ai-rules-generated/manifest.json").exists())
        manifest = json.loads((self.root / ".ai-rules-generated/manifest.json").read_text())
        self.assertNotIn("ai-rules.yaml", [e["path"] for e in manifest["entries"]])
        before = E.tree(self.root)
        code, out, err = self.gen("init", "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(E.tree(self.root), before)
        self.assertEqual(self.gen("generate", "--check")[0], 0)

    def test_init_dry_run_writes_nothing(self):
        before = E.tree(self.root)
        code, out, err = self.gen("init", "--yes", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("ai-rules.yaml", out)
        self.assertEqual(E.tree(self.root), before)

    def test_init_failure_leaves_nothing_and_rerun_succeeds(self):
        before = E.tree(self.root)
        code, out, err = self.gen("init", "--yes", env={"AI_RULES_FAIL_AFTER": "3"})
        self.assertEqual(code, 3)
        self.assertEqual(E.tree(self.root), before)
        self.assertFalse((self.root / "ai-rules.yaml").exists())
        self.assertEqual(self.gen("init", "--yes")[0], 0)

    def test_config_rolls_back_with_the_outputs(self):
        self.gen("init", "--yes")
        count = sum(1 for v in E.tree(self.root).values() if v[0] != "dir")
        other = E.make_consumer(Path(self.tmp.name), "other")
        before = E.tree(other)
        code, _, err = E.gen(other, ["init", "--yes"], env={"AI_RULES_FAIL_AFTER": str(count - 4)})
        self.assertEqual(code, 3)  # fails after the config was written, before the manifest
        self.assertEqual(E.tree(other), before)


class InterfaceDiscipline(Base):
    def test_exit_codes_and_streams(self):
        code, out, err = self.gen("--help")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("generate", out)
        code, out, err = self.gen("generate", "--set", "nope=1")
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err)
        code, out, err = self.gen("generate", "--check", "--dry-run")
        self.assertEqual((code, out), (2, ""))
        code, out, err = self.gen("generate", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out)
        self.assertEqual(self.gen("generate")[0], 0)
        code, out, err = self.gen("generate", "--check")
        self.assertEqual((code, err), (0, ""))
        (self.root / ".ai-rules-generated/AGENTS.md").unlink()
        code, out, err = self.gen("generate", "--check")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("repair:", out)
        (self.root / "CLAUDE.md").write_text("x\n")
        self.assertEqual(self.gen("generate")[0], 0)

    def test_repair_command_uses_the_installed_path(self):
        pkg = E.install_package(self.root)
        self.assertEqual(E.gen(self.root, ["generate"], package_root=pkg)[0], 0)
        (self.root / "CLAUDE.md").unlink()
        code, out, err = E.gen(self.root, ["generate", "--check"], package_root=pkg)
        self.assertEqual(code, 1)
        self.assertIn("repair: .ai-rules/install.sh generate\n", out)

    def test_works_offline(self):
        site = Path(self.tmp.name) / "site"
        site.mkdir()
        (site / "sitecustomize.py").write_text(
            "import socket\n\n"
            "def _blocked(*a, **k):\n    raise OSError('network disabled for this test')\n\n"
            "socket.socket.connect = _blocked\nsocket.create_connection = _blocked\n")
        env = dict(os.environ, PYTHONPATH="%s%s%s" % (site, os.pathsep, E.ROOT / "generator"),
                   AI_RULES_PACKAGE_ROOT=str(E.ROOT), PYTHONDONTWRITEBYTECODE="1")
        probe = subprocess.run([sys.executable, "-c", "import socket; socket.create_connection(('127.0.0.1', 9))"],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertNotEqual(probe.returncode, 0)
        self.assertIn("network disabled", probe.stderr)
        run = subprocess.run([sys.executable, "-m", "ai_rules_generator", "generate"], cwd=str(self.root), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual((run.returncode, run.stderr), (0, ""))


class LegacyAdoption(Base):
    def setUp(self):
        super().setUp()
        self.pkg = E.install_package(self.root)
        self.assertEqual(E.run_setup(self.root).returncode, 0)

    def test_exact_legacy_stubs_links_and_agent_are_adopted(self):
        with open(str(self.root / "CLAUDE.md"), "a") as handle:
            handle.write("\nUser text below the delimiter.\n  keep   spacing\n")
        claude = (self.root / "CLAUDE.md").read_text()
        skill_link = self.root / ".claude/skills/prd-authoring"
        self.assertEqual(os.readlink(str(skill_link)), "../../.ai-rules/skills/prd-authoring")
        agent = self.root / ".github/agents/implementer-cloud.agent.md"
        self.assertEqual(os.readlink(str(agent)), "../../.ai-rules/.github/agents/implementer-cloud.agent.md")
        code, out, err = E.gen(self.root, ["generate"], package_root=self.pkg)
        self.assertEqual((code, err), (0, ""))
        new = (self.root / "CLAUDE.md").read_text()
        self.assertTrue(new.startswith('<!-- ai-rules:generated:begin id="claude" -->'))
        self.assertNotIn("ai-rules-reference", new)
        self.assertTrue(new.endswith("\nUser text below the delimiter.\n  keep   spacing\n"))
        self.assertEqual(os.readlink(str(skill_link)), "../../.ai-rules-generated/skills/prd-authoring")
        self.assertEqual(os.readlink(str(agent)), "../../.ai-rules-generated/agents/implementer-cloud.agent.md")
        self.assertIn("ai-rules-reference", claude)
        self.assertEqual(E.gen(self.root, ["generate", "--check"], package_root=self.pkg)[0], 0)

    def test_customized_legacy_stub_needs_manual_migration(self):
        path = self.root / "CLAUDE.md"
        path.write_text(path.read_text().replace("@.ai-rules/AGENTS.md", "@.ai-rules/AGENTS.md  # mine"))
        before = E.tree(self.root)
        code, out, err = E.gen(self.root, ["generate"], package_root=self.pkg)
        self.assertEqual(code, 3)
        self.assertIn("CLAUDE.md", err)
        self.assertIn("customized", err)
        self.assertIn("Delete those stub lines", err)
        self.assertEqual(E.tree(self.root), before)


if __name__ == "__main__":
    unittest.main()
