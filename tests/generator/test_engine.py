"""Manifest, planning and apply units, driven through real temp consumers."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from ai_rules_generator.apply import recover
from ai_rules_generator.errors import BlockedError
from ai_rules_generator.manifest import JOURNAL_REL, MANIFEST_REL, allowed_destination, load_manifest
from tests.generator import engine_support as E

CLAUDE_BLOCK_HEAD = '<!-- ai-rules:generated:begin id="claude" -->'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-engine-")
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

    def manifest_path(self):
        return self.root / MANIFEST_REL


class ManifestTests(Base):
    def test_shape_sorted_and_self_free(self):
        self.assertEqual(self.gen("generate")[0], 0)
        raw = self.manifest_path().read_text(encoding="utf-8")
        doc = json.loads(raw)
        self.assertEqual(doc["format"], 1)
        self.assertEqual(set(doc), {"format", "source", "config_digest", "entries"})
        self.assertTrue(doc["source"]["digest"].startswith("sha256:"))
        self.assertTrue(doc["config_digest"].startswith("sha256:"))
        paths = [e["path"] for e in doc["entries"]]
        self.assertEqual(paths, sorted(paths))
        self.assertNotIn(MANIFEST_REL, paths)
        kinds = {e["kind"] for e in doc["entries"]}
        self.assertEqual(kinds, {"file", "block", "symlink"})
        self.assertTrue(raw.endswith("}\n"))
        self.assertNotIn(str(self.root), raw)
        self.assertNotIn(str(E.ROOT), raw)
        block = next(e for e in doc["entries"] if e["kind"] == "block")
        self.assertIs(block["created_file"], True)

    def test_invalid_manifests_are_blocked(self):
        self.gen("generate")
        good = json.loads(self.manifest_path().read_text(encoding="utf-8"))
        first = good["entries"][0]

        def variant(mutate):
            doc = json.loads(json.dumps(good))
            mutate(doc)
            return doc

        cases = {
            "unknown format": variant(lambda d: d.update(format=99)),
            "absolute path": variant(lambda d: d["entries"][0].update(path="/etc/passwd")),
            "dotdot": variant(lambda d: d["entries"][0].update(path=".ai-rules-generated/../x")),
            "outside destinations": variant(lambda d: d["entries"][0].update(path="src/main.py")),
            "duplicate": variant(lambda d: d["entries"].append(dict(first))),
            "lists itself": variant(lambda d: d["entries"][0].update(path=MANIFEST_REL)),
            "wrong type": variant(lambda d: d["entries"][0].update(sha256=5)),
            "entries not list": variant(lambda d: d.update(entries={})),
        }
        before = E.tree(self.root)
        for name, doc in cases.items():
            with self.subTest(name):
                self.manifest_path().write_text(json.dumps(doc), encoding="utf-8")
                with self.assertRaises(BlockedError) as ctx:
                    load_manifest(self.root)
                self.assertIn("manifest", str(ctx.exception))
                code, out, err = self.gen("generate")
                self.assertEqual(code, 3)
                code, out, err = self.gen("generate", "--check")
                self.assertEqual(code, 3)
        self.manifest_path().write_text("{not json", encoding="utf-8")
        self.assertEqual(self.gen("generate")[0], 3)
        self.assertNotEqual(E.tree(self.root), before)  # only the manifest we broke differs

    def test_destination_allow_list(self):
        for ok in ("CLAUDE.md", ".claude/skills/x", ".ai-rules-generated/rules/a.md", ".github/skills/y"):
            self.assertTrue(allowed_destination(ok), ok)
        for bad in ("src/a.py", ".claude/skills/x/y", "../x", "/abs", ".claude", "README.md", MANIFEST_REL):
            self.assertFalse(allowed_destination(bad), bad)


class PlanTests(Base):
    def test_insert_after_frontmatter_for_cursor(self):
        user = "---\ndescription: mine\n---\nmy rule text\n"
        self.put(".cursor/rules/ai-rules.mdc", user)
        code, _, err = self.gen("generate", "--set", 'platforms=["cursor"]')
        self.assertEqual((code, err), (0, ""))
        text = (self.root / ".cursor/rules/ai-rules.mdc").read_text()
        self.assertTrue(text.startswith("---\ndescription: mine\n---\n" + '<!-- ai-rules:generated:begin id="cursor" -->'))
        self.assertTrue(text.endswith("\nmy rule text\n"))
        self.assertEqual(text.count("alwaysApply"), 0)

    def test_plain_file_gets_block_at_top_and_keeps_bytes(self):
        self.put("CLAUDE.md", "# Mine\nkeep this\n", mode=0o600)
        self.assertEqual(self.gen("generate")[0], 0)
        path = self.root / "CLAUDE.md"
        text = path.read_text()
        self.assertTrue(text.startswith(CLAUDE_BLOCK_HEAD))
        self.assertTrue(text.endswith("\n# Mine\nkeep this\n"))
        self.assertEqual(os.stat(str(path)).st_mode & 0o777, 0o600)

    def test_duplicated_and_unpaired_markers_conflict(self):
        self.gen("generate")
        path = self.root / "CLAUDE.md"
        original = path.read_text()
        path.write_text(original + original)
        before = E.tree(self.root)
        code, _, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn("CLAUDE.md", err)
        self.assertEqual(E.tree(self.root), before)
        path.write_text(original.replace('<!-- ai-rules:generated:end id="claude" -->', ""))
        self.assertEqual(self.gen("generate")[0], 3)

    def test_directory_and_foreign_file_conflicts_are_never_deleted(self):
        (self.root / ".ai-rules-generated" / "AGENTS.md").mkdir(parents=True)
        (self.root / ".ai-rules-generated" / "AGENTS.md" / "keep").write_text("x")
        before = E.tree(self.root)
        code, _, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn(".ai-rules-generated/AGENTS.md", err)
        self.assertEqual(E.tree(self.root), before)

    def test_foreign_file_at_generated_path_without_manifest(self):
        self.put(".ai-rules-generated/routes.json", "{}\n")
        code, _, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn("routes.json", err)

    def test_symlinked_parent_is_refused(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        os.symlink(str(outside), str(self.root / ".claude"))
        code, _, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn(".claude", err)
        self.assertEqual(list(outside.iterdir()), [])

    def test_foreign_symlink_conflicts(self):
        (self.root / ".claude" / "skills").mkdir(parents=True)
        os.symlink("../../elsewhere", str(self.root / ".claude" / "skills" / "prd-authoring"))
        code, _, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn("prd-authoring", err)

    def test_removed_modified_output_is_released_not_deleted(self):
        self.gen("generate")
        rule = self.root / ".ai-rules-generated/rules/12-human-copyable-outputs.md"
        self.assertTrue(rule.exists())
        rule.write_text("my local edits\n")
        self.put("ai-rules.yaml", "version: 1\nrules:\n  human-copyable-outputs: false\n")
        code, out, err = self.gen("generate")
        self.assertEqual(code, 0)
        self.assertIn("12-human-copyable-outputs.md", err)
        self.assertEqual(rule.read_text(), "my local edits\n")
        doc = json.loads(self.manifest_path().read_text())
        self.assertNotIn(".ai-rules-generated/rules/12-human-copyable-outputs.md", [e["path"] for e in doc["entries"]])

    def test_removed_unmodified_output_is_removed_and_empty_dirs_pruned(self):
        self.gen("generate", "--set", "skills=true")
        self.assertTrue((self.root / ".ai-rules-generated/skills").is_dir())
        code, out, err = self.gen("generate", "--set", "skills=false")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse((self.root / ".ai-rules-generated/skills").exists())
        self.assertFalse(os.path.lexists(str(self.root / ".claude/skills/prd-authoring")))
        self.assertTrue((self.root / "README.md").exists())

    def test_block_removal_keeps_user_text(self):
        self.put("CLAUDE.md", "# Mine\n")
        self.gen("generate")
        self.gen("generate", "--set", 'platforms=["copilot"]')
        self.assertEqual((self.root / "CLAUDE.md").read_text().strip(), "# Mine")
        # a file the generator created is deleted when only the block was in it
        self.gen("generate", "--set", 'platforms=["claude","copilot"]')
        self.gen("generate", "--set", 'platforms=["claude"]')
        self.assertFalse((self.root / ".github/copilot-instructions.md").exists())


class ApplyTests(Base):
    def test_injected_failure_rolls_back_everything(self):
        self.put("CLAUDE.md", "# Mine\n", mode=0o600)
        before = E.tree(self.root)
        code, out, err = self.gen("generate", env={"AI_RULES_FAIL_AFTER": "7"})
        self.assertEqual(code, 3)
        self.assertIn("rolled back", err)
        self.assertEqual(E.tree(self.root), before)

    def test_rollback_keeps_new_user_edits(self):
        from ai_rules_generator import apply as A

        self.gen("generate")
        (self.root / ".ai-rules-generated/AGENTS.md").unlink()
        # an edit made after this run wrote a path must survive the rollback
        real = A._step
        state = {"n": 0}

        def step(run, op, data):
            result = real(run, op, data)
            state["n"] += 1
            if state["n"] == 1:
                Path(op.abs).write_text("late user edit\n")
                raise OSError("boom")
            return result

        A._step = step
        try:
            code, out, err = self.gen("generate", "--set", "rules.human-copyable-outputs=false")
        finally:
            A._step = real
        self.assertEqual(code, 3)
        self.assertIn("not restored", err)
        self.assertEqual((self.root / ".ai-rules-generated/AGENTS.md").read_text(), "late user edit\n")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores directory permissions")
    def test_unwritable_directory_is_found_by_preflight(self):
        (self.root / ".github").mkdir()
        os.chmod(str(self.root / ".github"), 0o555)
        self.addCleanup(os.chmod, str(self.root / ".github"), 0o755)
        before = E.tree(self.root)
        code, out, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn(".github", err)
        self.assertEqual(E.tree(self.root), before)

    def test_staged_files_and_journal_never_remain(self):
        self.gen("generate")
        leftovers = [p for p in E.tree(self.root) if p.endswith(".ai-rules-tmp") or p.endswith("apply-journal.json")]
        self.assertEqual(leftovers, [])

    def test_interrupted_run_is_completed(self):
        crash = {"AI_RULES_FAIL_AFTER": "5", "AI_RULES_SKIP_ROLLBACK": "1"}
        code, out, err = self.gen("generate", env=crash)
        self.assertEqual(code, 3)
        self.assertTrue((self.root / JOURNAL_REL).exists())
        self.assertTrue(any(p.endswith(".ai-rules-tmp") for p in E.tree(self.root)))
        code, out, err = self.gen("generate")
        self.assertEqual(code, 0, err)
        self.assertIn("interrupted", err)
        other = E.make_consumer(Path(self.tmp.name), "second")
        E.gen(other, ["generate"])
        self.assertEqual(E.tree(self.root), E.tree(other))

    def test_interrupted_run_in_unknown_state_gives_recovery_steps(self):
        crash = {"AI_RULES_FAIL_AFTER": "5", "AI_RULES_SKIP_ROLLBACK": "1"}
        self.gen("generate", env=crash)
        journal = json.loads((self.root / JOURNAL_REL).read_text())
        done = [e for e in journal["entries"] if e["post"] and (self.root / e["path"]).exists()
                and (self.root / e["path"]).is_file() and not (self.root / e["path"]).is_symlink()]
        self.assertTrue(done)
        victim = done[0]["path"]
        (self.root / victim).write_text("someone else wrote this\n")
        before = E.tree(self.root)
        code, out, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn(victim, err)
        self.assertIn("delete", err)
        self.assertIn(JOURNAL_REL, err)
        self.assertEqual(E.tree(self.root), before)

    def test_unreadable_journal_is_reported(self):
        (self.root / ".ai-rules-generated").mkdir()
        (self.root / JOURNAL_REL).write_text("nope")
        with self.assertRaises(BlockedError):
            recover(str(self.root), io.StringIO())

    def test_copy_fallback_is_verified_and_recorded(self):
        env = {"AI_RULES_FORCE_COPY_FALLBACK": "1"}
        self.assertEqual(self.gen("generate", env=env)[0], 0)
        agent = self.root / ".github/agents/implementer-cloud.agent.md"
        generated = self.root / ".ai-rules-generated/agents/implementer-cloud.agent.md"
        self.assertFalse(agent.is_symlink())
        self.assertEqual(agent.read_bytes(), generated.read_bytes())
        entry = next(e for e in json.loads(self.manifest_path().read_text())["entries"]
                     if e["path"] == ".github/agents/implementer-cloud.agent.md")
        self.assertEqual(entry["kind"], "copy")
        self.assertEqual(self.gen("generate", "--check")[0], 0)
        agent.write_text("drifted copy\n")
        code, out, err = self.gen("generate", "--check")
        self.assertEqual(code, 1)
        self.assertIn("implementer-cloud.agent.md", out)

    def test_known_legacy_agent_copy_is_replaced_by_the_link(self):
        legacy = (E.ROOT / ".github/agents/implementer-cloud.agent.md").read_bytes()
        target = self.root / ".github/agents/implementer-cloud.agent.md"
        target.parent.mkdir(parents=True)
        target.write_bytes(legacy)
        self.assertEqual(self.gen("generate")[0], 0)
        self.assertTrue(target.is_symlink())
        target.unlink()
        target.write_text("customized\n")
        self.assertEqual(self.gen("generate")[0], 3)


if __name__ == "__main__":
    unittest.main()
