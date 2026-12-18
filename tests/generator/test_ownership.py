"""AC6: ownership and recovery, as an adversarial matrix through the real CLI entry.

Every test builds a throwaway Git consumer whose path contains a space. Read-only
runs (``--dry-run``, ``--check``, ``--print-config``) and rejected runs (exit 2 or
3) must leave the whole consumer byte-identical: files, modes, link targets,
untracked paths, refs, HEAD and the index. Successful applies must leave refs,
HEAD and the index alone and keep user-owned bytes and modes.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from typing import Dict, List, Optional, Sequence

from ai_rules_generator import apply as A
from ai_rules_generator import cli
from ai_rules_generator.engine import legacy_optional_selection
from ai_rules_generator.markers import strip_markers
from ai_rules_generator.manifest import JOURNAL_REL, MANIFEST_REL
from tests.generator import engine_support as E
from tests.generator import inputs_support as S

BEGIN = '<!-- ai-rules:generated:begin id="%s" -->'
END = '<!-- ai-rules:generated:end id="%s" -->'
LEGACY = "<!-- ai-rules-reference -->"
AGENT = ".github/agents/implementer-cloud.agent.md"
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0

PLATFORMS = {  # platform -> (destination, legacy stub file)
    "claude": ("CLAUDE.md", "claude.md"),
    "copilot": (".github/copilot-instructions.md", "copilot.md"),
    "cursor": (".cursor/rules/ai-rules.mdc", "cursor.mdc"),
    "windsurf": (".windsurf/rules/ai-rules.md", "windsurf.md"),
    "amp": ("AGENTS.md", "amp.md"),
}
USER_TAIL = "\n## Our own rules\nkeep me exactly\r\n\ttabbed line   \nno trailing newline"


def stub_bytes(platform: str) -> bytes:
    return (E.ROOT / "templates" / "platform-stubs" / PLATFORMS[platform][1]).read_bytes()


def platforms_arg(*names: str) -> List[str]:
    return ["--set", "platforms=" + json.dumps(list(names))]


TOKEN = "0123456789abcdef"


def jstage(name, states=("file:00",)):
    return {"name": name, "states": list(states)}


def jentry(path, kind="block", pre="absent", post=("file:00",), staging=()):
    return {"path": path, "kind": kind, "pre": pre, "post": list(post), "staging": list(staging)}


def jbody(entries, token=TOKEN):
    return {"format": 2, "token": token, "entries": entries}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
        self.addCleanup(self._cleanup)
        self.base = Path(self.tmp.name)
        self.root = E.make_consumer(self.base)
        self.assertIn(" ", str(self.root))

    def _cleanup(self):
        for dirpath, dirnames, _ in os.walk(self.tmp.name):  # undo any chmod a test left behind
            for name in dirnames:
                path = os.path.join(dirpath, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o755)
        os.chmod(self.tmp.name, 0o755)
        self.tmp.cleanup()

    # -- running ---------------------------------------------------------

    def gen(self, *argv, env=None, root=None, **kw):
        return E.gen(root or self.root, list(argv), env=env, **kw)

    def snap(self, root=None):
        return E.full_snapshot(root or self.root)

    def assertSnapshotEqual(self, before, root=None, msg=""):
        after = self.snap(root)
        self.assertEqual(after["git"], before["git"], "git state changed. " + msg)
        self.assertEqual(sorted(after["files"]), sorted(before["files"]), "set of paths changed. " + msg)
        for path in before["files"]:
            self.assertEqual(after["files"][path], before["files"][path], "%s changed. %s" % (path, msg))

    def assertGitUntouched(self, before, root=None):
        """HEAD, refs and the index are as they were; only the untracked list may grow."""
        keep = lambda g: {k: v for k, v in g.items() if k != "untracked"}  # noqa: E731
        self.assertEqual(keep(self.snap(root)["git"]), keep(before["git"]))

    def read_only(self, argv: Sequence[str], code: int, env=None, root=None, **kw):
        """Run, expect ``code``, and prove nothing in the consumer changed."""
        before = self.snap(root)
        got = self.gen(*argv, env=env, root=root, **kw)
        self.assertEqual(got[0], code, "%s: stdout=%s stderr=%s" % (argv, got[1][:300], got[2][:1500]))
        self.assertSnapshotEqual(before, root, "after %s" % list(argv))
        return got

    def blocked(self, argv: Sequence[str], mention: Sequence[str] = (), code: int = 3, env=None, root=None, **kw):
        got = self.read_only(argv, code, env=env, root=root, **kw)
        for text in mention:
            self.assertIn(text, got[2] + got[1], "%r not named in the message" % text)
        return got

    def collision(self, mention: Sequence[str], check_code: int = 1, argv: Sequence[str] = (), root=None):
        """dry-run and apply are refused (3) and --check reports drift (1); the tree never changes."""
        argv = list(argv)
        self.blocked(["generate", "--dry-run"] + argv, mention, root=root)
        self.blocked(["generate", "--check"] + argv, mention, code=check_code, root=root)
        return self.blocked(["generate"] + argv, mention, root=root)

    def applied(self, *argv, env=None, root=None, **kw):
        """A successful apply: exit 0, HEAD, refs and index untouched."""
        before = self.snap(root)
        code, out, err = self.gen(*argv, env=env, root=root, **kw)
        self.assertEqual(code, 0, "stdout=%s stderr=%s" % (out, err))
        self.assertGitUntouched(before, root)
        return out, err, before

    def clean(self, argv: Sequence[str] = (), root=None):
        self.read_only(["generate", "--check"] + list(argv), 0, root=root)

    # -- files -----------------------------------------------------------

    def put(self, rel, data, mode=None, root=None):
        path = (root or self.root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        if mode is not None:
            os.chmod(str(path), mode)
        return path

    def mode(self, rel, root=None):
        return os.stat(str((root or self.root) / rel)).st_mode & 0o777

    def read(self, rel, root=None) -> bytes:
        return (root or self.root).joinpath(rel).read_bytes()

    def manifest(self):
        return json.loads(self.read(MANIFEST_REL).decode("utf-8"))

    def no_staging_leftovers(self, root=None):
        left = [p for p in E.file_view(root or self.root) if p.endswith(".ai-rules-tmp") or p.endswith("apply-journal.json")]
        self.assertEqual(left, [])

    def second_consumer(self, name="reference repo"):
        return E.make_consumer(self.base, name)


# ---------------------------------------------------------------------------
# Plain user files, project suffixes, frontmatter, legacy stubs
# ---------------------------------------------------------------------------


class UserOwnedText(Base):
    def test_plain_user_files_without_markers_keep_bytes_and_modes(self):
        mine_agents = b"# Our agents\nkeep this line\n"
        mine_claude = b"no trailing newline"
        self.put("AGENTS.md", mine_agents, 0o640)
        self.put("CLAUDE.md", mine_claude, 0o755)
        self.read_only(["generate", "--dry-run"], 0)
        self.read_only(["generate", "--check"], 1)
        self.read_only(["generate", "--print-config"], 0)
        self.applied("generate")
        for rel, mine, mode in (("AGENTS.md", mine_agents, 0o640), ("CLAUDE.md", mine_claude, 0o755)):
            data = self.read(rel)
            self.assertTrue(data.startswith(b"<!-- ai-rules:generated:begin"), rel)
            self.assertTrue(data.endswith(mine), "%s: user bytes must survive at the end" % rel)
            self.assertEqual(data.count(mine), 1)
            self.assertEqual(self.mode(rel), mode, rel)
        self.clean()
        self.no_staging_leftovers()
        self.read_only(["generate", "--dry-run"], 0)

    def test_disabling_a_platform_returns_the_user_file_to_its_original_bytes(self):
        original = b"# Mine\n\nsecond paragraph\n"
        self.put("CLAUDE.md", original, 0o640)
        self.applied("generate")
        self.assertNotEqual(self.read("CLAUDE.md"), original)
        self.applied("generate", *platforms_arg("copilot"))
        self.assertEqual(self.read("CLAUDE.md"), original)
        self.assertEqual(self.mode("CLAUDE.md"), 0o640)

    def test_user_edits_outside_the_markers_survive_regeneration(self):
        self.put("CLAUDE.md", "# Mine\n", 0o600)
        self.applied("generate")
        text = self.read("CLAUDE.md").decode()
        self.put("CLAUDE.md", "above\n" + text + "below\n", 0o600)
        self.applied("generate", "--set", "rules.human-copyable-outputs=false")
        text = self.read("CLAUDE.md").decode()
        self.assertTrue(text.startswith("above\n"))
        self.assertTrue(text.endswith("below\n"))
        self.assertEqual(self.mode("CLAUDE.md"), 0o600)

    def test_exact_legacy_stubs_are_adopted_for_every_platform(self):
        for suffix_name, suffix in (("bare", b""), ("project suffix", USER_TAIL.encode())):
            for name, (dest, _) in PLATFORMS.items():
                with self.subTest(platform=name, variant=suffix_name):
                    root = E.make_consumer(self.base, "%s %s repo" % (name, suffix_name.split()[0]))
                    self.put(dest, stub_bytes(name) + suffix, 0o640, root=root)
                    out = self.read_only(["generate", "--dry-run"] + platforms_arg(name), 0, root=root)[1]
                    self.assertIn("adopt", out)
                    self.applied("generate", *platforms_arg(name), root=root)
                    data = self.read(dest, root=root)
                    self.assertNotIn(LEGACY.encode(), data)
                    self.assertIn(b"ai-rules:generated:begin", data)
                    self.assertTrue(data.endswith(suffix), "project-specific suffix lost for %s" % name)
                    self.assertEqual(self.mode(dest, root=root), 0o640)
                    self.clean(platforms_arg(name), root=root)

    def test_customized_legacy_stubs_are_blocked_with_a_manual_migration(self):
        for name, (dest, _) in PLATFORMS.items():
            with self.subTest(platform=name):
                root = E.make_consumer(self.base, "%s custom repo" % name)
                stub = stub_bytes(name).decode()
                custom = stub.replace(LEGACY + "\n", LEGACY + "\nMY CHANGE inside the stub\n", 1)
                self.assertNotEqual(custom, stub)
                self.put(dest, custom + USER_TAIL, 0o640, root=root)
                argv = platforms_arg(name)
                self.blocked(["generate", "--dry-run"] + argv, [dest, "customized"], root=root)
                self.blocked(["generate", "--check"] + argv, [dest], code=1, root=root)
                err = self.blocked(["generate"] + argv, [dest, "customized", "legacy", "Delete those stub lines"],
                                   root=root)[2]
                self.assertRegex(err, r"lines? \d+")
                # the documented migration: drop the stub lines, keep our text, rerun
                self.put(dest, USER_TAIL, 0o640, root=root)
                self.applied("generate", *argv, root=root)
                self.assertTrue(self.read(dest, root=root).endswith(USER_TAIL.encode()))
                self.assertEqual(self.mode(dest, root=root), 0o640)

    def test_user_text_above_a_legacy_stub_blocks_adoption(self):
        self.put("CLAUDE.md", b"# my heading first\n" + stub_bytes("claude"))
        self.collision(["CLAUDE.md"], argv=platforms_arg("claude"))

    def test_yaml_frontmatter_on_cursor_and_windsurf_is_kept_before_the_block(self):
        for name in ("cursor", "windsurf"):
            dest = PLATFORMS[name][0]
            for eol in ("\n", "\r\n"):
                with self.subTest(platform=name, eol=repr(eol)):
                    root = E.make_consumer(self.base, "%s %d fm repo" % (name, len(eol)))
                    head = eol.join(["---", "description: mine", "globs: ['*.py']", "---", ""]).encode()
                    body = ("my rule text" + eol + "more" + eol).encode()
                    self.put(dest, head + body, 0o600, root=root)
                    self.applied("generate", *platforms_arg(name), root=root)
                    data = self.read(dest, root=root)
                    self.assertTrue(data.startswith(head + (BEGIN % name).encode()))
                    self.assertTrue(data.endswith(body))
                    self.assertEqual(data.count(b"description: mine"), 1)
                    self.assertEqual(self.mode(dest, root=root), 0o600)
                    self.clean(platforms_arg(name), root=root)
                    self.applied("generate", *platforms_arg("claude"), root=root)  # block removed again
                    self.assertEqual(self.read(dest, root=root), head + body)
                    self.assertEqual(self.mode(dest, root=root), 0o600)

    def test_a_new_cursor_file_gets_the_generators_frontmatter(self):
        self.applied("generate", *platforms_arg("cursor"))
        self.assertTrue(self.read(PLATFORMS["cursor"][0]).startswith(b"---\n"))


# ---------------------------------------------------------------------------
# Modified blocks, duplicate and unpaired markers
# ---------------------------------------------------------------------------


class ManagedContent(Base):
    def test_modified_block_is_refused_and_says_how_to_move_the_edit(self):
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        self.applied("generate")
        text = self.read("CLAUDE.md").decode()
        lines = text.split("\n")
        lines.insert(2, "MY EDIT INSIDE THE MANAGED BLOCK")
        self.put("CLAUDE.md", "\n".join(lines), 0o640)
        err = self.collision(["CLAUDE.md"])[2]
        self.assertIn("Move your changes outside the markers", err)
        self.assertIn("rerun generate", err)
        self.assertIn("edits within managed content", err)
        # follow the instruction: edit goes outside the markers, region is restored, rerun succeeds
        restored = text + "MY EDIT NOW OUTSIDE\n"
        self.put("CLAUDE.md", restored, 0o640)
        self.applied("generate", "--set", "rules.human-copyable-outputs=false")
        self.assertTrue(self.read("CLAUDE.md").endswith(b"MY EDIT NOW OUTSIDE\n"))

    def test_modified_generated_file_is_refused(self):
        self.applied("generate")
        victim = ".ai-rules-generated/rules/02-prd.md"
        self.put(victim, b"locally edited\n", 0o600)
        err = self.collision([victim])[2]
        self.assertIn("modified locally", err)
        self.assertEqual(self.read(victim), b"locally edited\n")

    def test_generated_file_deleted_by_the_user_is_recreated(self):
        self.applied("generate")
        os.unlink(str(self.root / ".ai-rules-generated/rules/02-prd.md"))
        self.read_only(["generate", "--check"], 1)
        self.applied("generate")
        self.clean()

    def test_duplicate_and_unpaired_markers_are_refused(self):
        self.applied("generate")
        good = self.read("CLAUDE.md").decode()
        begin, end = BEGIN % "claude", END % "claude"
        broken = {
            "duplicated block": good + good,
            "second begin only": good + begin + "\n",
            "missing end": good.replace(end + "\n", ""),
            "missing begin": good.replace(begin + "\n", ""),
            "end before begin": end + "\n" + good.replace(end + "\n", "").replace(begin + "\n", begin + "\n", 1),
            "marker sharing a line": good.replace(end, "text " + end),
            "two ends": good + end + "\n",
        }
        self.put("README.md", "hello, edited\n")
        for label, text in broken.items():
            with self.subTest(label):
                self.put("CLAUDE.md", text, 0o640)
                err = self.collision(["CLAUDE.md"])[2]
                self.assertIn("markers", err)
                self.assertEqual(self.read("CLAUDE.md"), text.encode())

    def test_unpaired_marker_in_a_user_file_without_a_block_is_refused(self):
        self.put("CLAUDE.md", "# Mine\n" + BEGIN % "claude" + "\nstray\n")
        self.collision(["CLAUDE.md"], check_code=1)


# ---------------------------------------------------------------------------
# Disabling options, stale outputs
# ---------------------------------------------------------------------------


class StaleOutputs(Base):
    RULE = ".ai-rules-generated/rules/12-human-copyable-outputs.md"
    OFF = ["--set", "rules.human-copyable-outputs=false"]

    def test_disabling_an_option_removes_only_unchanged_outputs(self):
        self.put("docs/mine.md", "mine\n", 0o640)
        self.applied("generate")
        before = self.snap()
        self.assertIn(self.RULE, before["files"])
        out, err, _ = self.applied("generate", *self.OFF)
        self.assertIn("removed 1", out)
        after = E.file_view(self.root)
        self.assertNotIn(self.RULE, after)
        removed = sorted(p for p in before["files"] if p not in after)
        self.assertEqual(removed, [self.RULE])
        for path, view in before["files"].items():  # every other path is untouched or a regenerated generated file
            if path not in removed and not path.startswith(".ai-rules-generated") and path != ".git":
                self.assertEqual(after[path], view, path)
        self.assertEqual(self.mode("docs/mine.md"), 0o640)
        self.clean(self.OFF)

    def test_modified_stale_output_is_kept_and_released(self):
        self.applied("generate")
        self.put(self.RULE, b"my local edits\n", 0o640)
        out, err, _ = self.applied("generate", *self.OFF)
        self.assertIn("12-human-copyable-outputs.md", err)
        self.assertIn("left in place", err)
        self.assertEqual(self.read(self.RULE), b"my local edits\n")
        self.assertEqual(self.mode(self.RULE), 0o640)
        self.assertNotIn(self.RULE, [e["path"] for e in self.manifest()["entries"]])
        self.clean(self.OFF)

    def test_stale_block_removal_keeps_user_text_and_a_modified_block_is_released(self):
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        self.applied("generate")
        self.applied("generate", *platforms_arg("copilot"))
        self.assertEqual(self.read("CLAUDE.md"), b"# Mine\n")
        # copilot's block, edited by the user, is released instead of rewritten
        path = ".github/copilot-instructions.md"
        text = self.read(path).decode().replace("-->\n", "-->\nMY EDIT INSIDE\n", 1)
        self.assertIn("MY EDIT INSIDE", text)
        self.put(path, text, 0o640)
        self.blocked(["generate", "--check"] + platforms_arg("copilot"), [path], code=1)
        _, err, _ = self.applied("generate", *platforms_arg("claude"))
        self.assertIn(path, err)
        self.assertEqual(self.read(path), text.encode())

    def test_file_created_by_the_generator_is_deleted_with_its_block_when_unchanged(self):
        self.applied("generate")
        self.assertTrue((self.root / ".github/copilot-instructions.md").exists())
        self.applied("generate", *platforms_arg("claude"))
        self.assertFalse((self.root / ".github/copilot-instructions.md").exists())

    def test_disabling_skills_removes_links_but_not_a_repointed_link(self):
        self.applied("generate")
        link = self.root / ".claude/skills/prd-authoring"
        self.assertTrue(link.is_symlink())
        os.unlink(str(link))
        os.symlink("../../elsewhere/mine", str(link))
        _, err, _ = self.applied("generate", "--set", "skills=false")
        self.assertIn(".claude/skills/prd-authoring", err)
        self.assertEqual(os.readlink(str(link)), "../../elsewhere/mine")
        self.assertFalse(os.path.lexists(str(self.root / ".github/skills/prd-authoring")))
        self.assertFalse(os.path.lexists(str(self.root / ".ai-rules-generated/skills")))


# ---------------------------------------------------------------------------
# Foreign directories, links, odd types, symlinked parents
# ---------------------------------------------------------------------------


class ForeignObjects(Base):
    def test_foreign_directory_where_generated_things_go_is_never_deleted(self):
        targets = {
            ".ai-rules-generated/AGENTS.md": ".ai-rules-generated/AGENTS.md/keep.txt",
            "CLAUDE.md": "CLAUDE.md/keep.txt",
            ".claude/skills/prd-authoring": ".claude/skills/prd-authoring/keep.txt",
            ".github/skills/prd-authoring": ".github/skills/prd-authoring/keep.txt",
            AGENT: AGENT + "/keep.txt",
        }
        for dest, inner in targets.items():
            with self.subTest(dest):
                root = E.make_consumer(self.base, "dir %s repo" % hashlib.md5(dest.encode()).hexdigest()[:6])
                self.put(inner, "foreign\n", 0o640, root=root)
                before = self.snap(root)
                self.blocked(["generate", "--dry-run"], [dest], root=root)
                self.blocked(["generate", "--check"], [dest], code=1, root=root)
                self.blocked(["generate"], [dest], root=root)
                self.assertEqual(self.read(inner, root=root), b"foreign\n")
                self.assertSnapshotEqual(before, root)

    def test_generated_dir_that_is_a_file_is_refused(self):
        self.put(".ai-rules-generated", "I am a file\n")
        self.collision([".ai-rules-generated"], check_code=3)
        self.assertEqual(self.read(".ai-rules-generated"), b"I am a file\n")

    def test_foreign_regular_file_at_a_generated_path_is_never_overwritten(self):
        self.put(".ai-rules-generated/routes.json", "{}\n", 0o600)
        self.collision(["routes.json"])
        self.assertEqual(self.read(".ai-rules-generated/routes.json"), b"{}\n")

    def test_regular_file_where_a_skill_link_goes_is_never_overwritten(self):
        self.put(".claude/skills/prd-authoring", "my file\n")
        self.collision([".claude/skills/prd-authoring"])
        self.assertEqual(self.read(".claude/skills/prd-authoring"), b"my file\n")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs mkfifo")
    def test_special_file_at_a_block_destination_is_refused_without_opening_it(self):
        os.mkfifo(str(self.root / "CLAUDE.md"))
        self.collision(["CLAUDE.md"])
        self.assertTrue(os.path.exists(str(self.root / "CLAUDE.md")))

    def test_broken_and_foreign_symlinks_at_destinations_are_refused(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "real.txt").write_text("outside\n")
        cases = {
            "dangling link at a skill link": (".claude/skills/prd-authoring", "../../missing/target"),
            "valid foreign link at a skill link": (".claude/skills/prd-authoring", str(outside)),
            "dangling link at a generated file": (".ai-rules-generated/AGENTS.md", "nowhere.md"),
            "valid link at a generated file": (".ai-rules-generated/AGENTS.md", str(outside / "real.txt")),
            "dangling link at a block file": ("CLAUDE.md", "missing.md"),
            "valid link at a block file": ("CLAUDE.md", str(outside / "real.txt")),
            "dangling link at the agent link": (AGENT, "../../missing/agent.md"),
        }
        for label, (dest, target) in cases.items():
            with self.subTest(label):
                root = E.make_consumer(self.base, "link %s repo" % hashlib.md5(label.encode()).hexdigest()[:6])
                (root / dest).parent.mkdir(parents=True, exist_ok=True)
                os.symlink(target, str(root / dest))
                outside_before = E.file_view(outside)
                self.collision([dest], root=root)
                self.assertEqual(os.readlink(str(root / dest)), target)
                self.assertEqual(E.file_view(outside), outside_before)

    def test_symlinked_parent_directories_are_refused_and_never_followed(self):
        for parent in (".claude", ".github", ".ai-rules-generated", ".cursor", ".windsurf"):
            with self.subTest(parent):
                root = E.make_consumer(self.base, "parent %s repo" % parent.strip("."))
                outside = self.base / ("outside" + parent.strip("."))
                outside.mkdir()
                (outside / "keep.txt").write_text("keep\n")
                os.symlink(str(outside), str(root / parent))
                before_outside = E.file_view(outside)
                argv = platforms_arg("claude", "copilot", "cursor", "windsurf")
                self.blocked(["generate", "--dry-run"] + argv, [parent], root=root)
                self.blocked(["generate"] + argv, [parent], root=root)
                self.assertEqual(E.file_view(outside), before_outside, "wrote through the symlinked parent")
                self.assertTrue(os.path.islink(str(root / parent)))

    def test_symlinked_generated_dir_after_a_good_run_blocks_updates_and_removals(self):
        self.applied("generate")
        moved = self.base / "moved-generated"
        shutil.move(str(self.root / ".ai-rules-generated"), str(moved))
        os.symlink(str(moved), str(self.root / ".ai-rules-generated"))
        before_outside = E.file_view(moved)
        for argv in (["generate"], ["generate", "--set", "rules.human-copyable-outputs=false"],
                     ["generate", "--set", "skills=false"]):
            self.blocked(argv, [".ai-rules-generated"])
        self.assertEqual(E.file_view(moved), before_outside)

    def test_symlinked_parent_blocks_removal_through_it(self):
        self.applied("generate")
        real = self.base / "real-claude"
        shutil.move(str(self.root / ".claude"), str(real))
        os.symlink(str(real), str(self.root / ".claude"))
        before_outside = E.file_view(real)
        self.blocked(["generate", "--set", "skills=false"], [".claude"])
        self.assertEqual(E.file_view(real), before_outside)

    def test_symlinked_project_file_is_not_written_through(self):
        outside = self.base / "shared-claude.md"
        outside.write_text("shared\n")
        os.symlink(str(outside), str(self.root / "CLAUDE.md"))
        self.collision(["CLAUDE.md"])
        self.assertEqual(outside.read_text(), "shared\n")


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------


@unittest.skipIf(IS_ROOT, "root ignores permission bits")
class Permissions(Base):
    def test_read_only_directory_is_found_by_preflight_before_any_write(self):
        (self.root / ".github").mkdir()
        os.chmod(str(self.root / ".github"), 0o555)
        self.blocked(["generate", "--dry-run"], [], code=0)
        err = self.blocked(["generate"], [".github"])[2]
        self.assertIn("not writable", err)
        self.blocked(["generate", "--check"], [], code=1)

    def test_read_only_consumer_root_is_found_by_preflight(self):
        os.chmod(str(self.root), 0o555)
        err = self.blocked(["generate"], ["not writable"])[2]
        self.assertIn("nothing was changed", err)

    def test_read_only_existing_generated_dir_blocks_an_update(self):
        self.applied("generate")
        os.chmod(str(self.root / ".ai-rules-generated"), 0o555)
        before = self.snap()
        code, out, err = self.gen("generate", "--set", "rules.human-copyable-outputs=false")
        self.assertEqual(code, 3)
        self.assertSnapshotEqual(before)

    def test_unreadable_user_file_is_reported_not_crashed(self):
        self.put("CLAUDE.md", "# Mine\n", 0o000)
        for argv in (["generate"], ["generate", "--dry-run"], ["generate", "--check"]):
            code, out, err = self.gen(*argv)
            self.assertEqual(code, 3, (argv, out, err))  # exit 1 is reserved for drift that could be compared
            self.assertIn("CLAUDE.md", err + out)
            self.assertNotIn("Traceback", err)
        self.assertEqual(self.mode("CLAUDE.md"), 0o000)
        self.assertEqual(self.gen("generate")[0], 3)
        os.chmod(str(self.root / "CLAUDE.md"), 0o600)
        self.assertEqual(self.read("CLAUDE.md"), b"# Mine\n")

    def test_read_only_user_file_gains_a_block_and_keeps_its_mode(self):
        self.put("CLAUDE.md", "# Mine\n", 0o444)
        self.applied("generate")
        self.assertEqual(self.mode("CLAUDE.md"), 0o444)
        self.assertTrue(self.read("CLAUDE.md").endswith(b"# Mine\n"))


# ---------------------------------------------------------------------------
# The manifest is not trusted
# ---------------------------------------------------------------------------


class ManifestSafety(Base):
    def _forge(self, path, kind="file", extra=None):
        doc = self.manifest()
        entry = {"path": path, "kind": kind}
        entry.update(extra or {"sha256": sha(b"victim\n")})
        doc["entries"].append(entry)
        (self.root / MANIFEST_REL).write_text(json.dumps(doc), encoding="utf-8")

    def test_paths_that_escape_or_leave_the_allow_list_are_never_touched(self):
        self.applied("generate")
        outside = self.base / "outside-victim.txt"
        outside.write_text("victim\n")
        cases = [
            "../outside-victim.txt",
            str(outside),
            "/etc/hosts",
            "README.md",
            "docs/notes.md",
            ".git/config",
            ".git/HEAD",
            ".ai-rules-generated/../README.md",
            ".ai-rules-generated//x",
            "./README.md",
            ".claude/skills/a/b",
            ".claude/other",
            ".ai-rules/AGENTS.md",
            "C:/Windows/x",
            ".ai-rules-generated\\x",
            MANIFEST_REL,
            JOURNAL_REL,
        ]
        good = (self.root / MANIFEST_REL).read_bytes()
        for path in cases:
            with self.subTest(path):
                (self.root / MANIFEST_REL).write_bytes(good)
                self._forge(path)
                before = self.snap()
                outside_before = outside.read_bytes()
                for argv in (["generate", "--set", "skills=false"], ["generate", "--check"]):
                    code, out, err = self.gen(*argv)
                    self.assertEqual(code, 3, (argv, out, err))
                    self.assertIn("manifest", err)
                    self.assertSnapshotEqual(before, msg=path)
                self.assertEqual(outside.read_bytes(), outside_before)

    def test_an_entry_kind_cannot_widen_what_the_manifest_may_own(self):
        """A forged kind would turn a user's file into 'an unmodified output' and have it deleted."""
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        self.put(".github/copilot-instructions.md", "# My copilot notes\n", 0o640)
        self.applied("generate")
        good = (self.root / MANIFEST_REL).read_bytes()
        mine = {"CLAUDE.md": self.read("CLAUDE.md"),
                ".github/copilot-instructions.md": self.read(".github/copilot-instructions.md")}
        forged = [
            ("CLAUDE.md", "file", {"sha256": sha(mine["CLAUDE.md"])}),
            (".github/copilot-instructions.md", "file", {"sha256": sha(mine[".github/copilot-instructions.md"])}),
            (".claude/skills/prd-authoring", "file", {"sha256": sha(b"x")}),
            (".ai-rules-generated/AGENTS.md", "block", {"block_id": "x", "sha256": "0" * 64, "created_file": True}),
            (".ai-rules-generated/AGENTS.md", "symlink", {"target": "../../docs/notes.md"}),
            (AGENT, "block", {"block_id": "x", "sha256": "0" * 64, "created_file": True}),
        ]
        for path, kind, extra in forged:
            with self.subTest(path=path, kind=kind):
                doc = json.loads(good.decode())
                doc["entries"] = [e for e in doc["entries"] if e["path"] != path]
                entry = {"path": path, "kind": kind}
                entry.update(extra)
                doc["entries"].append(entry)
                (self.root / MANIFEST_REL).write_text(json.dumps(doc), encoding="utf-8")
                before = self.snap()
                for argv in (["generate", "--set", "platforms=[]", "--set", "skills=false"], ["generate", "--check"]):
                    code, out, err = self.gen(*argv)
                    self.assertEqual(code, 3, (argv, out, err))
                    self.assertIn("cannot be owned", err)
                    self.assertSnapshotEqual(before)
                for rel, data in mine.items():
                    self.assertEqual(self.read(rel), data)

    def test_corrupt_manifests_are_blocked_and_nothing_changes(self):
        self.applied("generate")
        good = (self.root / MANIFEST_REL).read_bytes()
        bad = {
            "not json": b"{not json",
            "empty": b"",
            "binary": b"\xff\xfe\x00\x01",
            "json list": b"[]",
            "no entries": b'{"format": 1}',
            "future format": b'{"format": 2, "entries": []}',
            "entries not a list": b'{"format": 1, "entries": {}}',
            "entry not an object": b'{"format": 1, "entries": ["x"]}',
            "truncated": good[: len(good) // 2],
        }
        for label, raw in bad.items():
            with self.subTest(label):
                (self.root / MANIFEST_REL).write_bytes(raw)
                before = self.snap()
                for argv in (["generate"], ["generate", "--check"], ["generate", "--dry-run"]):
                    code, out, err = self.gen(*argv)
                    self.assertEqual(code, 3, (argv, out, err))
                    self.assertIn("manifest", err)
                    self.assertIn("nothing was changed", err)
                    self.assertSnapshotEqual(before)
        # the documented repair: delete the manifest, rerun
        (self.root / MANIFEST_REL).unlink()
        self.assertEqual(self.gen("generate", "--check")[0], 1)  # only the manifest is missing
        self.applied("generate")
        self.clean()

    def test_a_manifest_that_is_a_directory_is_refused(self):
        self.applied("generate")
        (self.root / MANIFEST_REL).unlink()
        (self.root / MANIFEST_REL).mkdir()
        before = self.snap()
        self.assertEqual(self.gen("generate")[0], 3)
        self.assertSnapshotEqual(before)


# ---------------------------------------------------------------------------
# Failure injection, rollback, interruption
# ---------------------------------------------------------------------------


def total_writes(out: str) -> int:
    match = re.search(r"created (\d+), updated (\d+), removed (\d+)", out)
    assert match, out
    return sum(int(x) for x in match.groups())  # the counts already include the manifest


class FailureAndRecovery(Base):
    def user_files(self, root):
        self.put("CLAUDE.md", "# Mine\nkeep\n", 0o640, root=root)
        self.put("AGENTS.md", b"# Agents\nno newline", 0o755, root=root)
        self.put(".cursor/rules/ai-rules.mdc", "---\nglobs: x\n---\nbody\n", 0o600, root=root)

    ARGS = platforms_arg("claude", "copilot", "cursor", "amp")

    def test_injected_failure_at_every_stage_rolls_back_and_a_retry_succeeds(self):
        ref = self.second_consumer()
        self.user_files(ref)
        out, _, _ = self.applied("generate", *self.ARGS, root=ref)
        total = total_writes(out)
        points = sorted({0, 1, 2, 5, 11, 30, total - 3, total - 2, total - 1})
        self.assertGreater(total, 40)
        self.user_files(self.root)
        for point in points:
            with self.subTest(fail_after=point):
                before = self.snap()
                code, out, err = self.gen("generate", *self.ARGS, env={"AI_RULES_FAIL_AFTER": str(point)})
                self.assertEqual(code, 3, (out, err))
                self.assertIn("rolled back, nothing was changed", err)
                self.assertIn("injected failure", err)
                self.assertSnapshotEqual(before, msg="fail after %d" % point)
        self.assertFalse((self.root / ".ai-rules-generated").exists())
        self.applied("generate", *self.ARGS)
        self.assertEqual(E.file_view(self.root), E.file_view(ref))
        self.no_staging_leftovers()
        for rel, mode in (("CLAUDE.md", 0o640), ("AGENTS.md", 0o755), (".cursor/rules/ai-rules.mdc", 0o600)):
            self.assertEqual(self.mode(rel), mode, rel)

    def test_failure_during_an_update_restores_the_previous_generation(self):
        self.user_files(self.root)
        self.applied("generate", *self.ARGS)
        self.put("CLAUDE.md", self.read("CLAUDE.md") + b"my later note\n", 0o640)
        update = ["generate", *platforms_arg("claude", "copilot"), "--set", "rules.human-copyable-outputs=false",
                  "--set", "domains.design=false"]
        ref = self.second_consumer()
        self.user_files(ref)
        self.applied("generate", *self.ARGS, root=ref)
        self.put("CLAUDE.md", self.read("CLAUDE.md", root=ref) + b"my later note\n", 0o640, root=ref)
        out, _, _ = self.applied(*update, root=ref)
        total = total_writes(out)
        self.assertIn("removed", out)
        for point in sorted({0, 1, 3, total // 2, total - 2, total - 1}):
            with self.subTest(fail_after=point):
                before = self.snap()
                code, out, err = self.gen(*update, env={"AI_RULES_FAIL_AFTER": str(point)})
                self.assertEqual(code, 3, (out, err))
                self.assertIn("rolled back", err)
                self.assertSnapshotEqual(before)
        self.applied(*update)
        self.assertEqual(E.file_view(self.root), E.file_view(ref))

    def test_rollback_with_no_prior_generation_leaves_no_new_directories(self):
        before = self.snap()
        self.gen("generate", env={"AI_RULES_FAIL_AFTER": "4"})
        self.assertSnapshotEqual(before)
        self.assertFalse((self.root / ".github").exists())
        self.assertFalse((self.root / ".claude").exists())

    def test_interrupted_run_is_detected_and_completed_on_rerun(self):
        ref = self.second_consumer()
        self.user_files(ref)
        self.applied("generate", *self.ARGS, root=ref)
        self.user_files(self.root)
        crash = {"AI_RULES_FAIL_AFTER": "9", "AI_RULES_SKIP_ROLLBACK": "1"}
        code, out, err = self.gen("generate", *self.ARGS, env=crash)
        self.assertEqual(code, 3)
        self.assertIn("AI_RULES_SKIP_ROLLBACK", err)
        self.assertTrue((self.root / JOURNAL_REL).exists())
        self.assertFalse((self.root / MANIFEST_REL).exists(), "the manifest is written last")
        # read-only runs report the interruption and change nothing
        code, out, err = self.read_only(["generate", "--check"] + self.ARGS, 1)[0:3]
        self.assertIn("apply-journal.json", out)
        self.assertIn("interrupted", out)
        out = self.read_only(["generate", "--dry-run"] + self.ARGS, 0)[2]
        self.assertIn("interrupted", out)
        # the rerun completes the work
        _, err, _ = self.applied("generate", *self.ARGS)
        self.assertIn("interrupted", err)
        self.assertEqual(E.file_view(self.root), E.file_view(ref))
        self.no_staging_leftovers()
        self.clean(self.ARGS)

    def test_interrupted_run_with_an_unknown_state_gives_recovery_instructions_that_work(self):
        self.user_files(self.root)
        crash = {"AI_RULES_FAIL_AFTER": "7", "AI_RULES_SKIP_ROLLBACK": "1"}
        self.gen("generate", *self.ARGS, env=crash)
        journal = json.loads(self.read(JOURNAL_REL).decode())
        done = [e["path"] for e in journal["entries"]
                if e["post"] and (self.root / e["path"]).is_file() and not (self.root / e["path"]).is_symlink()
                and e["pre"] == "absent" and not e["path"].endswith(".ai-rules-tmp")]
        self.assertTrue(done)
        victim = done[0]
        self.put(victim, b"someone else wrote this\n", 0o600)
        for argv in (["generate", "--check"], ["generate"]):
            code, out, err = self.gen(*argv, *self.ARGS)
            self.assertEqual(code, 3 if argv == ["generate"] else 1, (out, err))
        before = self.snap()
        code, out, err = self.gen("generate", *self.ARGS)
        self.assertEqual(code, 3)
        for needle in (victim, JOURNAL_REL, "Recovery", "delete", "Nothing was changed by this run"):
            self.assertIn(needle, err)
        self.assertSnapshotEqual(before)
        # follow the instructions: discard our unexpected content, delete the journal, rerun
        os.unlink(str(self.root / victim))
        os.unlink(str(self.root / JOURNAL_REL))
        for tmp in [p for p in E.file_view(self.root) if p.endswith(".ai-rules-tmp")]:
            os.unlink(str(self.root / tmp))
        self.applied("generate", *self.ARGS)
        self.clean(self.ARGS)
        self.assertEqual(self.mode("CLAUDE.md"), 0o640)
        self.no_staging_leftovers()

    def test_unreadable_journal_gives_recovery_instructions(self):
        (self.root / ".ai-rules-generated").mkdir()
        self.put(JOURNAL_REL, "not json")
        err = self.blocked(["generate"], [JOURNAL_REL, "Recovery"])[2]
        self.assertIn("delete", err)
        self.blocked(["generate", "--check"], [JOURNAL_REL])  # nothing can be compared: blocked, not drift
        self.blocked(["generate", "--dry-run"], [JOURNAL_REL])

    def test_journal_with_a_path_outside_the_allow_list_is_rejected(self):
        self.put("docs/mine.md", "mine\n")
        (self.root / ".ai-rules-generated").mkdir()
        body = {"format": 1, "entries": [{"path": "../x", "pre": "absent", "post": ["file:00"]}]}
        self.put(JOURNAL_REL, json.dumps(body))
        self.blocked(["generate"], [JOURNAL_REL])
        self.assertEqual(self.read("docs/mine.md"), b"mine\n")

    def test_rollback_does_not_discard_an_edit_made_during_the_run(self):
        from ai_rules_generator import apply as A

        self.put("CLAUDE.md", "# Mine\n", 0o640)
        real = A._step
        seen = {"n": 0}

        def step(run, op, data):
            result = real(run, op, data)
            seen["n"] += 1
            if op.path == "CLAUDE.md":
                Path(op.abs).write_bytes(b"late user edit\n")
                raise OSError("boom after CLAUDE.md")
            return result

        A._step = step
        try:
            code, out, err = self.gen("generate")
        finally:
            A._step = real
        self.assertEqual(code, 3)
        self.assertIn("not restored", err)
        self.assertIn("CLAUDE.md", err)
        self.assertEqual(self.read("CLAUDE.md"), b"late user edit\n")
        self.assertIn("rollback was incomplete", err)

    def test_concurrent_change_between_plan_and_write_is_detected(self):
        from ai_rules_generator import apply as A

        self.put("CLAUDE.md", "# Mine\n", 0o640)
        real = A._preflight
        fired = {"n": 0}

        def preflight(root, ops):
            real(root, ops)
            fired["n"] += 1
            Path(root, "CLAUDE.md").write_bytes(b"changed after planning\n")

        A._preflight = preflight
        try:
            before = self.snap()
            code, out, err = self.gen("generate")
        finally:
            A._preflight = real
        self.assertEqual(code, 3)
        self.assertIn("changed while generate was running", err)
        self.assertEqual(self.read("CLAUDE.md"), b"changed after planning\n")
        left = {p: v for p, v in E.file_view(self.root).items() if p not in before["files"]}
        self.assertEqual(sorted(left), [], "new files left behind: %s" % sorted(left))


# ---------------------------------------------------------------------------
# Staging names, config preimage, cancellation during apply
# ---------------------------------------------------------------------------


class _ScriptedStdin(io.StringIO):
    """Answers like a terminal, and runs ``hook`` just before the ``at``-th line is read."""

    def __init__(self, text, at=0, hook=None, interrupt_at=None):
        super().__init__(text)
        self.calls, self.at, self.hook, self.interrupt_at = 0, at, hook, interrupt_at

    def readline(self, *args):
        self.calls += 1
        if self.interrupt_at is not None and self.calls >= self.interrupt_at:
            raise KeyboardInterrupt
        if self.hook is not None and self.calls == self.at:
            self.hook()
        return super().readline(*args)


class StagingAndCancellation(Base):
    DECOYS = {
        ".AGENTS.md.ai-rules-tmp": b"user file, not ours\n",
        ".CLAUDE.md.ai-rules-tmp": b"also user\n",
        ".claude/skills/.prd-authoring.ai-rules-tmp": b"next to a link destination\n",
        ".ai-rules-generated/.manifest.json.ai-rules-tmp": b"next to the manifest\n",
        ".ai-rules-generated/.apply-journal.json.ai-rules-tmp": b"next to the journal\n",
        ".ai-rules-generated/.AGENTS.md.ai-rules-tmp": b"next to a generated file\n",
    }

    def plant(self):
        for rel, data in self.DECOYS.items():
            self.put(rel, data, 0o640)

    def assertDecoys(self):
        for rel, data in self.DECOYS.items():
            self.assertEqual(self.read(rel), data, rel)
            self.assertEqual(self.mode(rel), 0o640, rel)

    def test_user_files_with_staging_like_names_survive_apply_rollback_and_recovery(self):
        self.plant()
        before = self.snap()
        for point in (0, 3, 20):
            code, out, err = self.gen("generate", env={"AI_RULES_FAIL_AFTER": str(point)})
            self.assertEqual(code, 3, err)
            self.assertIn("rolled back", err)
            self.assertSnapshotEqual(before)
        self.assertDecoys()
        # an interrupted run, then the recovery rerun that completes it
        crash = {"AI_RULES_FAIL_AFTER": "9", "AI_RULES_SKIP_ROLLBACK": "1"}
        self.assertEqual(self.gen("generate", env=crash)[0], 3)
        self.assertTrue((self.root / JOURNAL_REL).exists())
        self.assertDecoys()
        code, out, err = self.gen("generate")
        self.assertEqual(code, 0, err)
        self.assertIn("interrupted", err)
        self.assertDecoys()
        self.assertEqual(self.gen("generate", "--check")[0], 0)
        strays = [p for p in E.file_view(self.root) if p.endswith(".ai-rules-tmp") and p not in self.DECOYS]
        self.assertEqual(strays, [])
        self.assertFalse((self.root / JOURNAL_REL).exists())

    def test_staging_names_are_exclusive_and_journaled(self):
        crash = {"AI_RULES_FAIL_AFTER": "6", "AI_RULES_SKIP_ROLLBACK": "1"}
        self.gen("generate", env=crash)
        journal = json.loads(self.read(JOURNAL_REL).decode())
        self.assertRegex(journal["token"], r"^[0-9a-f]{16}$")
        names = [st["name"] for e in journal["entries"] for st in e["staging"]]
        self.assertTrue(names)
        self.assertEqual(len(set(names)), len(names))
        for name in names:
            self.assertRegex(os.path.basename(name), r"^\..+\.%s\.ai-rules-tmp$" % journal["token"])
        for entry in journal["entries"]:
            for st in entry["staging"]:
                self.assertTrue(all(x.startswith(("file:", "link:")) for x in st["states"]))
        left = [p for p in E.file_view(self.root) if p.endswith(".ai-rules-tmp")]
        self.assertTrue(left)
        self.assertTrue(set(left) <= set(names), "a staged file is missing from the journal")

    def config_session(self, *answers):
        return S.session_lines(S.WIZARD / "vault.session") + list(answers)

    def init(self, stdin, **kw):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["init"], stdin=stdin, stdout=out, stderr=err, cwd=self.root, package_root=E.ROOT,
                        is_tty=True, **kw)
        return code, out.getvalue(), err.getvalue()

    def test_a_config_edited_while_the_wizard_runs_is_not_overwritten(self):
        self.put("ai-rules.yaml", "version: 1\n", 0o640)
        theirs = b"version: 1\n# edited by someone else\nrules:\n  tdd-enforcement: true\n"
        stdin = _ScriptedStdin("\n".join(self.config_session("y")) + "\n", at=3,
                               hook=lambda: self.put("ai-rules.yaml", theirs, 0o640))
        code, out, err = self.init(stdin)
        self.assertEqual(code, 3, (out, err))
        self.assertIn("ai-rules.yaml", err)
        self.assertIn("changed since init read it", err)
        self.assertEqual(self.read("ai-rules.yaml"), theirs)
        self.assertFalse((self.root / ".ai-rules-generated").exists())

    def test_a_config_created_by_someone_else_during_init_is_not_overwritten(self):
        theirs = b"version: 1\nworkflows:\n  shared-local: edit-only\n"
        stdin = _ScriptedStdin("\n".join(self.config_session("y")) + "\n", at=3,
                               hook=lambda: self.put("ai-rules.yaml", theirs))
        code, out, err = self.init(stdin)
        self.assertEqual(code, 3, (out, err))
        self.assertIn("changed since init read it", err)
        self.assertEqual(self.read("ai-rules.yaml"), theirs)
        self.assertFalse((self.root / ".ai-rules-generated").exists())

    def test_a_config_edited_between_planning_and_writing_is_rechecked(self):
        original = b"version: 1\n"
        self.put("ai-rules.yaml", original)
        theirs = b"version: 1\n# raced edit\n"
        real = A._preflight

        def preflight(root, ops):
            real(root, ops)
            Path(root, "ai-rules.yaml").write_bytes(theirs)

        before = self.snap()
        with mock.patch.object(A, "_preflight", preflight):
            code, out, err = self.init(_ScriptedStdin("\n".join(self.config_session("y")) + "\n"))
        self.assertEqual(code, 3, (out, err))
        self.assertIn("ai-rules.yaml changed while generate was running", err)
        self.assertEqual(self.read("ai-rules.yaml"), theirs)
        after = self.snap()
        after["files"].pop("ai-rules.yaml")
        before["files"].pop("ai-rules.yaml")
        self.assertEqual(after["files"], before["files"], "rollback must restore everything else")

    def test_an_unchanged_config_still_saves(self):
        self.put("ai-rules.yaml", "version: 1\n")
        code, out, err = self.init(_ScriptedStdin("\n".join(self.config_session("y")) + "\n"))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("edit-only", self.read("ai-rules.yaml").decode())

    def test_interrupt_during_apply_rolls_back_and_says_so(self):
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        real = A._step
        for point in (0, 1, 7, 25):
            with self.subTest(interrupt_at=point):
                state = {"n": 0}

                def step(run, op, data):
                    if state["n"] == point:
                        raise KeyboardInterrupt
                    state["n"] += 1
                    return real(run, op, data)

                before = self.snap()
                with mock.patch.object(A, "_step", step):
                    code, out, err = self.gen("generate")
                self.assertEqual(code, 3, (out, err))
                self.assertIn("interrupted", err)
                self.assertIn("rolled back, nothing was changed", err)
                self.assertNotIn("nothing was written", err)
                self.assertSnapshotEqual(before)
                self.no_staging_leftovers()
        self.applied("generate")

    def test_interrupt_with_a_failed_rollback_reports_the_journal(self):
        real = A._step
        state = {"n": 0}

        def step(run, op, data):
            result = real(run, op, data)
            state["n"] += 1
            if state["n"] == 2:
                Path(op.abs).write_bytes(b"edited meanwhile\n")
                raise KeyboardInterrupt
            return result

        with mock.patch.object(A, "_step", step):
            code, out, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn("rollback was incomplete", err)
        self.assertIn(JOURNAL_REL, err)
        self.assertNotIn("nothing was changed", err)
        self.assertNotIn("nothing was written", err)
        self.assertTrue((self.root / JOURNAL_REL).exists())

    def test_interrupt_before_any_write_still_says_nothing_was_written(self):
        before = self.snap()
        code, out, err = self.init(_ScriptedStdin("x\n", interrupt_at=1))
        self.assertEqual(code, 2)
        self.assertIn("nothing was written", err)
        self.assertSnapshotEqual(before)


# ---------------------------------------------------------------------------
# Copy fallback for links
# ---------------------------------------------------------------------------


class CopyFallback(Base):
    FORCE = {"AI_RULES_FORCE_COPY_FALLBACK": "1"}

    def agent_entry(self):
        return next(e for e in self.manifest()["entries"] if e["path"] == AGENT)

    def test_a_copy_is_recorded_recognised_later_and_a_modified_copy_is_not_overwritten(self):
        self.applied("generate", env=self.FORCE)
        agent = self.root / AGENT
        generated = self.root / ".ai-rules-generated/agents/implementer-cloud.agent.md"
        self.assertFalse(agent.is_symlink())
        self.assertEqual(agent.read_bytes(), generated.read_bytes())
        self.assertEqual(self.agent_entry()["kind"], "copy")
        self.assertEqual(self.agent_entry()["copy_of"], ".ai-rules-generated/agents/implementer-cloud.agent.md")
        # a later run without the hook still recognises its own unmodified copy
        self.read_only(["generate", "--check"], 0)
        self.read_only(["generate", "--check"], 0, env=self.FORCE)
        before = self.snap()
        out, err, _ = self.applied("generate")
        self.assertIn("created 0, updated 0, removed 0", out)
        self.assertSnapshotEqual(before)
        self.assertFalse(agent.is_symlink())
        # now the user edits the copy: never overwritten, named, nothing else changes
        agent.write_bytes(agent.read_bytes() + b"\nMY LOCAL ADDITION\n")
        os.chmod(str(agent), 0o640)
        for env in (None, self.FORCE):
            self.blocked(["generate", "--dry-run"], [AGENT], env=env)
            self.blocked(["generate", "--check"], [AGENT], code=1, env=env)
            self.blocked(["generate"], [AGENT, "never overwritten"], env=env)
        self.assertTrue(agent.read_bytes().endswith(b"MY LOCAL ADDITION\n"))
        self.assertEqual(self.mode(AGENT), 0o640)

    def test_copy_removal_when_unmodified_and_release_when_modified(self):
        self.applied("generate", env=self.FORCE)
        self.applied("generate", *platforms_arg("claude"))
        self.assertFalse(os.path.lexists(str(self.root / AGENT)))
        self.assertFalse((self.root / ".github/copilot-instructions.md").exists())
        self.applied("generate", env=self.FORCE)
        (self.root / AGENT).write_bytes(b"my edited copy\n")
        _, err, _ = self.applied("generate", *platforms_arg("claude"))
        self.assertIn(AGENT, err)
        self.assertEqual(self.read(AGENT), b"my edited copy\n")

    def test_an_unrecorded_copy_equal_to_the_generated_file_is_upgraded_to_a_link(self):
        self.applied("generate", env=self.FORCE)
        (self.root / MANIFEST_REL).unlink()
        out = self.read_only(["generate", "--dry-run"], 0)[1]
        self.assertIn("unrecorded copy equal to the generated file", out)
        self.applied("generate")
        self.assertTrue((self.root / AGENT).is_symlink())

    def test_a_known_unmodified_legacy_copy_is_replaced_and_a_customized_one_is_not(self):
        legacy = (E.ROOT / AGENT).read_bytes()
        self.put(AGENT, legacy, 0o644)
        self.read_only(["generate", "--dry-run"], 0)
        self.applied("generate")
        self.assertTrue((self.root / AGENT).is_symlink())
        other = self.second_consumer()
        self.put(AGENT, legacy + b"\ncustomized\n", 0o640, root=other)
        before = self.snap(other)
        self.blocked(["generate"], [AGENT], root=other)
        self.assertSnapshotEqual(before, other)


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------


class Cancellation(Base):
    def test_init_cancelled_by_end_of_input_changes_nothing(self):
        before = self.snap()
        code, out, err = self.gen("init", stdin="", tty=True)
        self.assertEqual(code, 2)
        self.assertIn("cancelled", err)
        self.assertSnapshotEqual(before)
        lines = S.session_lines(S.WIZARD / "vault.session")
        for cut in (3, 10, len(lines) - 1):
            with self.subTest(eof_after=cut):
                code, out, err = self.gen("init", stdin="\n".join(lines[:cut]) + "\n", tty=True)
                self.assertEqual(code, 2, (out, err))
                self.assertSnapshotEqual(before)

    def test_declining_the_save_prompt_writes_nothing(self):
        lines = S.session_lines(S.WIZARD / "vault.session")
        before = self.snap()
        for answer in ("n", "", "no", "maybe"):
            with self.subTest(answer=answer):
                code, out, err = self.gen("init", stdin="\n".join(lines + [answer]) + "\n", tty=True)
                self.assertEqual(code, 2, (out, err))
                self.assertIn("cancelled", err)
                self.assertIn("Write the config and the generated files?", out)
                self.assertSnapshotEqual(before)
        code, out, err = self.gen("init", stdin="\n".join(lines) + "\n", tty=True)  # input ends at the save prompt
        self.assertEqual(code, 2)
        self.assertSnapshotEqual(before)

    def test_init_without_a_terminal_and_a_cancelled_run_with_existing_files(self):
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        self.applied("generate")
        before = self.snap()
        self.assertEqual(self.gen("init", stdin="y\n", tty=False)[0], 3)
        self.assertSnapshotEqual(before)
        lines = S.session_lines(S.WIZARD / "vault.session")
        code, out, err = self.gen("init", stdin="\n".join(lines + ["n"]) + "\n", tty=True)
        self.assertEqual(code, 2)
        self.assertSnapshotEqual(before)

    def test_accepting_the_save_prompt_afterwards_still_works(self):
        lines = S.session_lines(S.WIZARD / "vault.session") + ["y"]
        before = self.snap()
        code, out, err = self.gen("init", stdin="\n".join(lines) + "\n", tty=True)
        self.assertEqual((code, err), (0, ""))
        after = self.snap()
        self.assertGitUntouched(before)
        self.assertTrue((self.root / "ai-rules.yaml").exists())

    def test_invalid_input_exits_two_and_changes_nothing(self):
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        for argv in (["generate", "--set", "nonsense=1"], ["generate", "--set", "platforms=[\"vim\"]"],
                     ["generate", "--check", "--dry-run"], ["generate", "--config", "missing.yaml"],
                     ["init", "--yes", "--no-config", "--config", "x.yaml"]):
            with self.subTest(argv=argv):
                self.blocked(argv, code=2)


# ---------------------------------------------------------------------------
# Read-only runs at every stage
# ---------------------------------------------------------------------------


class ReadOnlyInvariance(Base):
    MODES = (["generate", "--dry-run"], ["generate", "--check"], ["generate", "--print-config"],
             ["init", "--yes", "--dry-run"])

    def test_read_only_runs_never_change_the_consumer(self):
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        for argv in self.MODES:
            self.read_only(argv, {"--check": 1}.get(argv[1], 0))
        self.applied("generate")
        for argv in self.MODES:
            self.read_only(argv, 0)
        self.put(".ai-rules-generated/rules/02-prd.md", "edited\n")
        self.read_only(["generate", "--check"], 1)
        self.read_only(["generate", "--dry-run"], 3)
        os.unlink(str(self.root / ".ai-rules-generated/rules/02-prd.md"))
        self.read_only(["generate", "--check"], 1)
        self.read_only(["generate", "--dry-run", "--set", "skills=false"], 0)
        self.read_only(["generate", "--check", "--set", "skills=false"], 1)

    def test_dry_run_preview_matches_what_apply_then_does(self):
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        preview = self.read_only(["generate", "--dry-run"], 0)[1]
        self.assertIn("## CLAUDE.md: insert", preview)
        self.applied("generate")
        self.assertEqual(self.gen("generate", "--dry-run")[1].strip().splitlines()[0], "no changes")


# ---------------------------------------------------------------------------
# Optional-rule selections on adoption
# ---------------------------------------------------------------------------


def edit_lists(pkg: Path, enable: Sequence[str] = (), disable: Sequence[str] = ()) -> None:
    """Move optional-rule items between the Available and Enabled lists of the package AGENTS.md."""
    path = pkg / "AGENTS.md"
    text = path.read_text(encoding="utf-8")
    for rule_file, target in [(r, True) for r in enable] + [(r, False) for r in disable]:
        line = next(l for l in text.split("\n") if "](rules/%s" % rule_file in l)
        text = text.replace(line + "\n", "", 1)
        label = "**Enabled:**\n" if target else "**Available:**\n"
        text = text.replace(label, label + line + "\n", 1)
    path.write_text(text, encoding="utf-8")


class OptionalRuleAdoption(Base):
    def setUp(self):
        super().setUp()
        self.pkg = E.packed_package(self.base)

    def test_the_shipped_lists_agree_with_the_defaults(self):
        self.assertEqual(legacy_optional_selection(E.ROOT), {
            "rules/08-tdd-enforcement.md": False, "rules/11-styleguide-overlays.md": False,
            "rules/10-branch-pr-commit-conventions.md": True, "rules/12-human-copyable-outputs.md": True})
        self.read_only(["generate", "--dry-run"], 0)
        self.applied("generate")
        self.applied("generate", package_root=self.pkg)

    def test_edited_lists_block_adoption_with_actionable_choices(self):
        edit_lists(self.pkg, enable=["08-tdd-enforcement.md"], disable=["12-human-copyable-outputs.md"])
        self.assertEqual(legacy_optional_selection(self.pkg)["rules/08-tdd-enforcement.md"], True)
        for argv in (["generate"], ["generate", "--dry-run"]):
            err = self._conflict(argv)
            self.assertIn("tdd-enforcement", err)
            self.assertIn("human-copyable-outputs", err)
            self.assertIn("legacy Optional Rules list in AGENTS.md has it enabled", err)
            self.assertIn("would make it off", err)
            self.assertIn("--set rules.tdd-enforcement=true", err)
            self.assertIn("--set rules.tdd-enforcement=false", err)
            self.assertIn("`tdd-enforcement: true` under `rules:`", err)
            self.assertIn("--set rules.human-copyable-outputs=false", err)
            self.assertIn("--set rules.human-copyable-outputs=true", err)
            self.assertNotIn("branch-pr-commit-conventions", err)
        # check and print-config are unaffected
        before = self.snap()
        self.assertEqual(self.gen("generate", "--check", package_root=self.pkg)[0], 1)
        code, out, _ = self.gen("generate", "--print-config", package_root=self.pkg)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["config"]["rules"]["tdd-enforcement"], False)
        self.assertSnapshotEqual(before)

    def _conflict(self, argv):
        before = self.snap()
        code, out, err = self.gen(*argv, package_root=self.pkg)
        self.assertEqual(code, 3, (out, err))
        self.assertSnapshotEqual(before)
        self.assertEqual(out, "")
        return err

    def test_setting_the_value_explicitly_proceeds(self):
        edit_lists(self.pkg, enable=["08-tdd-enforcement.md"])
        err = self._conflict(["generate"])
        self.assertNotIn("human-copyable", err)
        before = self.snap()
        code, out, err = self.gen("generate", "--set", "rules.tdd-enforcement=true", package_root=self.pkg)
        self.assertEqual((code, err), (0, ""))
        self.assertGitUntouched(before)
        self.assertIn("08-tdd-enforcement.md", self.read(".ai-rules-generated/AGENTS.md").decode())
        self.assertTrue((self.root / ".ai-rules-generated/rules/08-tdd-enforcement.md").exists())

    def test_confirming_the_new_value_in_a_config_file_proceeds(self):
        edit_lists(self.pkg, enable=["08-tdd-enforcement.md"])
        self.put("ai-rules.yaml", "version: 1\nrules:\n  tdd-enforcement: false\n")
        code, out, err = self.gen("generate", package_root=self.pkg)
        self.assertEqual((code, err), (0, ""))
        self.assertFalse((self.root / ".ai-rules-generated/rules/08-tdd-enforcement.md").exists())

    def test_an_inherited_or_default_value_is_flagged_but_an_interactive_one_is_not(self):
        edit_lists(self.pkg, enable=["11-styleguide-overlays.md"])
        err = self._conflict(["generate"])
        self.assertIn("styleguide-overlays", err)
        self.assertIn("(default)", err)

    def test_rerun_after_adoption_raises_no_conflict(self):
        edit_lists(self.pkg, enable=["08-tdd-enforcement.md"])
        self.applied("generate", "--set", "rules.tdd-enforcement=true", package_root=self.pkg)
        before = self.snap()
        code, out, err = self.gen("generate", package_root=self.pkg)
        self.assertEqual(code, 0, err)
        self.assertNotIn("legacy Optional Rules", err)
        self.assertGitUntouched(before)
        self.assertEqual(self.gen("generate", "--dry-run", package_root=self.pkg)[0], 0)

    def test_agreeing_lists_never_conflict(self):
        edit_lists(self.pkg, enable=["08-tdd-enforcement.md"])
        self.applied("generate", "--set", "rules.tdd-enforcement=true", package_root=self.pkg)
        other = self.second_consumer()
        self.applied("generate", "--set", "rules.tdd-enforcement=true", package_root=self.pkg, root=other)


# ---------------------------------------------------------------------------
# Second round: legacy entry points, fallback outcomes, escapes, races, baseline copies
# ---------------------------------------------------------------------------

LEGACY_AGENT_LINK = "../../.ai-rules/.github/agents/implementer-cloud.agent.md"


class LegacyEntryPoints(Base):
    """First adoption must not leave an unselected legacy stub or link active."""

    def test_deselected_legacy_stub_blocks_adoption_with_both_resolutions(self):
        for name in ("cursor", "windsurf"):
            dest = PLATFORMS[name][0]
            for label, suffix in (("bare", b""), ("suffix", USER_TAIL.encode())):
                with self.subTest(platform=name, variant=label):
                    root = E.make_consumer(self.base, "%s %s legacy" % (name, label))
                    self.put(dest, stub_bytes(name) + suffix, 0o640, root=root)
                    err = self.collision([dest], check_code=1, root=root)[2]
                    for needle in ("legacy ai-rules stub", "nothing was changed", "--set 'platforms=",
                                   "delete the stub lines 1-", LEGACY):
                        self.assertIn(needle, err)
                    self.assertIn('"%s"' % name, err)
                    self.assertEqual(self.read(dest, root=root), stub_bytes(name) + suffix)
                    # resolution 1: select it
                    sel = platforms_arg("claude", "copilot", name)
                    self.applied("generate", *sel, root=root)
                    self.assertTrue(self.read(dest, root=root).endswith(suffix))
                    self.assertIn(b"ai-rules:generated:begin", self.read(dest, root=root))
                    # resolution 2 (fresh consumer): delete the stub lines yourself
                    other = E.make_consumer(self.base, "%s %s legacy two" % (name, label))
                    self.put(dest, stub_bytes(name) + suffix, 0o640, root=other)
                    self.blocked(["generate"], [dest], root=other)
                    self.put(dest, suffix or b"my own text\n", 0o640, root=other)
                    self.applied("generate", root=other)
                    self.assertEqual(self.read(dest, root=other), suffix or b"my own text\n")

    def test_deselected_legacy_skill_links_block_adoption(self):
        for parent, platform, fix in ((".windsurf/skills", "windsurf", "--set 'platforms="),
                                      (".claude/skills", "claude", "--set skills=true")):
            with self.subTest(parent=parent):
                root = E.make_consumer(self.base, "skills %s" % platform)
                link = parent + "/prd-authoring"
                (root / parent).mkdir(parents=True)
                os.symlink("../../.ai-rules/skills/prd-authoring", str(root / link))
                argv = ["--set", "skills=false"] if platform == "claude" else []
                err = self.collision([link], root=root, argv=argv)[2]
                self.assertIn(fix, err)
                self.assertIn("rm " + link, err)
                self.assertIn("legacy skill link", err)
                self.assertTrue(os.path.islink(str(root / link)))
                os.unlink(str(root / link))  # resolution: delete the link yourself
                self.applied("generate", *argv, root=root)
                self.assertFalse(os.path.lexists(str(root / link)))
        root = E.make_consumer(self.base, "skills select")
        (root / ".windsurf/skills").mkdir(parents=True)
        os.symlink("../../.ai-rules/skills/prd-authoring", str(root / ".windsurf/skills/prd-authoring"))
        self.blocked(["generate"], [".windsurf/skills/prd-authoring"], root=root)
        self.applied("generate", *platforms_arg("claude", "copilot", "windsurf"), root=root)  # resolution: select it
        self.assertEqual(os.readlink(str(root / ".windsurf/skills/prd-authoring")),
                         "../../.ai-rules-generated/skills/prd-authoring")

    def test_deselected_legacy_agent_link_and_copies_block_adoption(self):
        current = (E.ROOT / AGENT).read_bytes()
        baseline = strip_markers(current.decode()).encode()
        off = ["--set", "agents.implementer-cloud=false"]
        for label in ("link", "current copy", "baseline copy"):
            with self.subTest(label):
                root = E.make_consumer(self.base, "agent %s" % label.split()[0] + label[-1])
                (root / AGENT).parent.mkdir(parents=True)
                if label == "link":
                    os.symlink(LEGACY_AGENT_LINK, str(root / AGENT))
                else:
                    (root / AGENT).write_bytes(current if label == "current copy" else baseline)
                err = self.collision([AGENT], root=root, argv=off)[2]
                self.assertIn("legacy native agent", err)
                self.assertIn("agents.implementer-cloud=true", err)
                self.assertIn("rm " + AGENT, err)
                if label == "link":
                    self.applied("generate", root=root)  # resolution: select it (the default)
                    self.assertEqual(os.readlink(str(root / AGENT)), "../../.ai-rules-generated/agents/implementer-cloud.agent.md")
                else:
                    os.unlink(str(root / AGENT))  # resolution: delete it yourself
                    self.applied("generate", *off, root=root)
                    self.assertFalse(os.path.lexists(str(root / AGENT)))

    def test_user_files_at_unselected_legacy_paths_are_left_alone_silently(self):
        mine = {
            ".cursor/rules/ai-rules.mdc": b"my own cursor rule, no stub\n",
            ".windsurf/rules/ai-rules.md": b"# my windsurf rules\nnothing from the legacy package here\n",
            ".windsurf/skills/prd-authoring": None,  # a link somewhere else
            AGENT: b"my own agent profile\n",
        }
        for rel, data in mine.items():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            if data is None:
                os.symlink("../../somewhere/else", str(self.root / rel))
            else:
                (self.root / rel).write_bytes(data)
                os.chmod(str(self.root / rel), 0o640)
        before = E.file_view(self.root)
        out, err, _ = self.applied("generate", "--set", "agents.implementer-cloud=false")
        self.assertEqual(err, "")
        after = E.file_view(self.root)
        for rel in mine:
            self.assertEqual(after[rel], before[rel], rel)

    def test_customized_legacy_stub_of_a_deselected_platform_blocks_with_a_manual_migration(self):
        for name in ("cursor", "windsurf", "claude", "copilot"):
            dest = PLATFORMS[name][0]
            variants = {
                "marker kept": stub_bytes(name).decode().replace(LEGACY + "\n", LEGACY + "\nCUSTOM LINE\n") + "mine\n",
                "delimiter only": "my intro\n" + stub_bytes(name).decode().split(LEGACY + "\n")[-1].replace(
                    "@.ai-rules/AGENTS.md", "see something else"),
                "reference only": "# my rules\nRead .ai-rules/AGENTS.md first.\n",
            }
            drop = ["--set", "platforms=[]"] if name != "copilot" else ["--set", 'platforms=["claude"]']
            for label, text in variants.items():
                with self.subTest(platform=name, variant=label):
                    self.assertIn("Project-specific", text if label != "reference only" else "Project-specific")
                    root = E.make_consumer(self.base, "custom %s %s" % (name, label.replace(" ", "-")))
                    self.put(dest, text, 0o640, root=root)
                    err = self.collision([dest], root=root, argv=drop)[2]
                    for needle in ("customized legacy ai-rules stub", "preserved", "nothing was changed",
                                   "--set 'platforms=", ".ai-rules/AGENTS.md"):
                        self.assertIn(needle, err)
                    self.assertEqual(self.read(dest, root=root), text.encode())
                    self.assertEqual(self.mode(dest, root=root), 0o640)
                    # resolution (2): the manual migration, then the run succeeds and the file is untouched
                    clean = "# my own text only\n"
                    self.put(dest, clean, 0o640, root=root)
                    self.applied("generate", *drop, root=root)
                    self.assertEqual(self.read(dest, root=root), clean.encode())

    def test_only_the_first_adoption_inventories_legacy_paths(self):
        self.applied("generate")
        self.put(PLATFORMS["cursor"][0], stub_bytes("cursor"), 0o640)
        self.applied("generate")  # a manifest exists: this is not an adoption, the file is simply not ours
        self.read_only(["generate", "--check"], 0)


class FallbackOutcomes(Base):
    def test_a_repaired_link_that_falls_back_to_a_copy_is_recorded(self):
        self.applied("generate")
        self.assertEqual(self.manifest_kind(), "symlink")
        os.unlink(str(self.root / AGENT))
        self.applied("generate", env={"AI_RULES_FORCE_COPY_FALLBACK": "1"})
        self.assertFalse((self.root / AGENT).is_symlink())
        self.assertEqual(self.manifest_kind(), "copy")
        self.read_only(["generate", "--check"], 0)
        out, err, _ = self.applied("generate")
        self.assertIn("created 0, updated 0, removed 0", out)
        self.assertNotIn("released", out)
        self.assertFalse((self.root / AGENT).is_symlink())

    def test_a_real_symlink_failure_during_repair_is_recorded_too(self):
        self.applied("generate")
        os.unlink(str(self.root / AGENT))
        real = os.symlink

        def failing(src, dst, *a, **k):
            if os.path.basename(dst).startswith(".implementer-cloud.agent.md."):
                raise OSError(1, "Operation not permitted", dst)
            return real(src, dst, *a, **k)

        with mock.patch("os.symlink", failing):
            self.applied("generate")
        self.assertEqual(self.manifest_kind(), "copy")
        self.read_only(["generate", "--check"], 0)
        out, _, _ = self.applied("generate")
        self.assertIn("created 0, updated 0, removed 0", out)

    def manifest_kind(self):
        return next(e["kind"] for e in self.manifest()["entries"] if e["path"] == AGENT)


@unittest.skipIf(IS_ROOT, "root ignores permission bits")
class UnreadableState(Base):
    def test_unreadable_inputs_never_traceback_and_never_exit_one(self):
        cases = {
            "generated file": (".ai-rules-generated/AGENTS.md", "file"),
            "manifest": (MANIFEST_REL, "file"),
            "journal": (JOURNAL_REL, "file"),
            "generated directory": (".ai-rules-generated/rules", "dir"),
            "claude file": ("CLAUDE.md", "file"),
            "link parent": (".claude", "dir"),
        }
        for label, (rel, kind) in cases.items():
            with self.subTest(label):
                root = E.make_consumer(self.base, "unreadable %s" % label.replace(" ", "-"))
                self.assertEqual(self.gen("generate", root=root)[0], 0)
                if rel == JOURNAL_REL:
                    self.put(rel, "{}", root=root)
                os.chmod(str(root / rel), 0o000)
                try:
                    before = self.snap(root)
                    for argv in (["generate", "--check"], ["generate", "--dry-run"], ["generate"]):
                        code, out, err = self.gen(*argv, root=root)
                        self.assertEqual(code, 3, (argv, out[:200], err[:400]))
                        self.assertNotIn("Traceback", err)
                        self.assertTrue(err.strip(), "an unreadable path must be explained")
                    self.assertSnapshotEqual(before, root)
                finally:
                    os.chmod(str(root / rel), 0o755 if kind == "dir" else 0o644)

    def test_the_last_resort_handler_reports_an_oserror_as_exit_three(self):
        from ai_rules_generator import engine

        def boom(*a, **k):
            raise PermissionError(13, "Permission denied", "/somewhere/secret")

        with mock.patch.object(cli, "run_engine", boom):
            code, out, err = self.gen("generate", "--check")
        self.assertEqual(code, 3)
        self.assertIn("/somewhere/secret", err)
        self.assertNotIn("Traceback", err)
        del engine


class EscapesAndRaces(Base):
    def crafted_outside(self, name="outside-gen"):
        outside = self.base / name
        outside.mkdir()
        staging = outside / ".x.0123456789abcdef.ai-rules-tmp"
        staging.write_bytes(b"outside staging-named file\n")
        body = jbody([jentry("CLAUDE.md", staging=[jstage(".ai-rules-generated/.x.0123456789abcdef.ai-rules-tmp")])])
        (outside / ".apply-journal.json").write_text(json.dumps(body))
        return outside

    def test_recovery_never_follows_a_symlinked_generated_directory(self):
        outside = self.crafted_outside()
        os.symlink(str(outside), str(self.root / ".ai-rules-generated"))
        outside_before = E.file_view(outside)
        for argv in (["generate", "--check"], ["generate", "--dry-run"], ["generate"]):
            before = self.snap()
            code, out, err = self.gen(*argv)
            self.assertIn(code, (1, 3), (argv, out, err))
            self.assertEqual(E.file_view(outside), outside_before, argv)
            self.assertSnapshotEqual(before)
        code, out, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertIn("refuses to touch anything", err)
        self.assertIn("Recovery:", err)

    def test_recovery_refuses_a_journal_that_is_a_symlink_or_names_a_symlinked_path(self):
        (self.root / ".ai-rules-generated").mkdir()
        outside = self.crafted_outside("outside-two")
        os.symlink(str(outside / ".apply-journal.json"), str(self.root / JOURNAL_REL))
        outside_before = E.file_view(outside)
        self.blocked(["generate"], ["refuses to touch anything"])
        self.assertEqual(E.file_view(outside), outside_before)
        os.unlink(str(self.root / JOURNAL_REL))
        # a real journal whose entries run through a symlinked directory
        os.symlink(str(outside), str(self.root / ".cursor"))
        body = jbody([jentry(".cursor/rules/ai-rules.mdc",
                             staging=[jstage(".cursor/rules/.ai-rules.mdc.%s.ai-rules-tmp" % TOKEN)])])
        (outside / ".y.0123456789abcdef.ai-rules-tmp").write_text("keep\n")
        outside_before = E.file_view(outside)
        self.put(JOURNAL_REL, json.dumps(body))
        self.blocked(["generate"], ["refuses to touch anything", ".cursor"])
        self.assertEqual(E.file_view(outside), outside_before)

    def test_a_parent_swapped_for_a_symlink_before_the_preflight_is_refused(self):
        (self.root / ".ai-rules-generated").mkdir()
        outside = self.base / "swap-outside"
        outside.mkdir()
        real = A._preflight

        def preflight(root, ops):
            os.rmdir(os.path.join(root, ".ai-rules-generated"))
            os.symlink(str(outside), os.path.join(root, ".ai-rules-generated"))
            real(root, ops)

        with mock.patch.object(A, "_preflight", preflight):
            code, out, err = self.gen("generate")
        self.assertEqual(code, 3, (out, err))
        self.assertIn("is a symlink", err)
        self.assertEqual(os.listdir(str(outside)), [])
        self.assertFalse((self.root / "CLAUDE.md").exists())

    def test_a_parent_swapped_for_a_symlink_between_writes_aborts_and_rolls_back(self):
        (self.root / ".claude/skills").mkdir(parents=True)
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        outside = self.base / "swap-outside"
        outside.mkdir()
        moved = self.base / "moved-skills"
        before = self.snap()
        real = A._step
        state = {"n": 0}

        def step(run, op, data):
            state["n"] += 1
            if state["n"] == 2:  # after the first write, before the skill links
                os.rename(str(self.root / ".claude/skills"), str(moved))
                os.symlink(str(outside), str(self.root / ".claude/skills"))
            return real(run, op, data)

        with mock.patch.object(A, "_step", step):
            code, out, err = self.gen("generate")
        self.assertEqual(code, 3, (out, err))
        self.assertIn("a directory changed while generate was running", err)
        self.assertEqual(os.listdir(str(outside)), [], "wrote through the swapped parent")
        self.assertEqual(os.listdir(str(moved)), [])
        after = E.file_view(self.root)
        for path, view in before["files"].items():
            if not path.startswith(".claude/skills"):
                self.assertEqual(after.get(path), view, path)
        self.assertEqual(sorted(p for p in after if p not in before["files"]), [])

    def test_a_parent_swapped_while_staging_never_writes_outside(self):
        outside = self.base / "swap-outside"
        outside.mkdir()
        moved = self.base / "moved-generated"
        real = A._Dir.write_excl
        state = {"n": 0}

        def write(bound, name, data, mode, created):
            state["n"] += 1
            if state["n"] == 6:
                os.rename(str(self.root / ".ai-rules-generated"), str(moved))
                os.symlink(str(outside), str(self.root / ".ai-rules-generated"))
            return real(bound, name, data, mode, created)

        with mock.patch.object(A._Dir, "write_excl", write):
            code, out, err = self.gen("generate")
        self.assertIn(code, (0, 3), (out, err))
        self.assertEqual(os.listdir(str(outside)), [], "wrote through the swapped parent")

    # -- config preconditions -----------------------------------------------

    def test_init_with_unchanged_answers_notices_a_config_edited_mid_session(self):
        self.put("ai-rules.yaml", "version: 1\n", 0o640)
        theirs = b"version: 1\n# edited by someone else\nrules:\n  tdd-enforcement: true\n"
        lines = S.session_lines(S.WIZARD / "defaults.session") + ["y"]
        stdin = _ScriptedStdin("\n".join(lines) + "\n", at=1, hook=lambda: self.put("ai-rules.yaml", theirs, 0o640))
        self.assertIsNotNone(stdin.hook)
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["init"], stdin=stdin, stdout=out, stderr=err, cwd=self.root, package_root=E.ROOT, is_tty=True)
        self.assertEqual(code, 3, (out.getvalue()[-300:], err.getvalue()))
        self.assertIn("is unchanged", out.getvalue())
        self.assertIn("ai-rules.yaml changed since it was read", err.getvalue())
        self.assertEqual(self.read("ai-rules.yaml"), theirs)
        self.assertFalse((self.root / ".ai-rules-generated").exists())

    def test_generate_notices_a_config_changed_after_it_was_read(self):
        self.put("ai-rules.yaml", "version: 1\n")
        theirs = b"version: 1\nrules:\n  tdd-enforcement: true\n"
        real = cli.parse_config

        def parse(path, label):
            result = real(path, label)
            Path(path).write_bytes(theirs)
            return result

        before = self.snap()
        with mock.patch.object(cli, "parse_config", parse):
            code, out, err = self.gen("generate")
        self.assertEqual(code, 3, (out, err))
        self.assertIn("ai-rules.yaml changed since it was read", err)
        after = self.snap()
        self.assertEqual(sorted(after["files"]), sorted(before["files"]))
        self.assertEqual(self.read("ai-rules.yaml"), theirs)

    def test_generate_rechecks_the_config_right_before_writing(self):
        self.put("ai-rules.yaml", "version: 1\n")
        theirs = b"version: 1\nrules:\n  tdd-enforcement: true\n"
        real = A._preflight

        def preflight(root, ops):
            real(root, ops)
            Path(root, "ai-rules.yaml").write_bytes(theirs)

        before = self.snap()
        with mock.patch.object(A, "_preflight", preflight):
            code, out, err = self.gen("generate")
        self.assertEqual(code, 3, (out, err))
        self.assertIn("ai-rules.yaml changed while generate was running", err)
        self.assertIn("rolled back", err)
        # The other editor's bytes stay; the mode is whatever the file had
        # (it depends on the umask, so it is not hardcoded).
        kind, mode, _ = before["files"]["ai-rules.yaml"]
        before["files"]["ai-rules.yaml"] = (kind, mode, theirs)
        self.assertSnapshotEqual(before)


class JournalTrust(Base):
    """Recovery deletes only staging files it can prove its own run created."""

    def staged(self, rel, dest, data, token=TOKEN):
        d, base = os.path.split(dest)
        name = (d + "/" if d else "") + "." + base + "." + token + ".ai-rules-tmp"
        return name

    def test_a_staging_shaped_user_file_is_never_deleted_by_recovery(self):
        self.put("docs/.notes.0123456789abcdef.ai-rules-tmp", "my file\n", 0o640)
        self.put("docs/notes.md", "notes\n")
        real = b"user bytes in a staging-shaped name next to a real destination\n"
        self.put(".CLAUDE.md.%s.ai-rules-tmp" % TOKEN, real, 0o640)
        (self.root / ".ai-rules-generated").mkdir()
        cases = {
            "not a generator destination": jbody([jentry("docs/notes.md", staging=[
                jstage("docs/.notes.%s.ai-rules-tmp" % TOKEN, ["file:" + sha(b"my file\n")])])]),
            "name belongs to another destination": jbody([jentry("AGENTS.md", staging=[
                jstage("docs/.notes.%s.ai-rules-tmp" % TOKEN, ["file:" + sha(b"my file\n")])])]),
            "different content": jbody([jentry("CLAUDE.md", staging=[
                jstage(".CLAUDE.md.%s.ai-rules-tmp" % TOKEN, ["file:" + sha(b"what the run staged\n")])])]),
            "other run token": jbody([jentry("CLAUDE.md", staging=[
                jstage(".CLAUDE.md.%s.ai-rules-tmp" % TOKEN, ["file:" + sha(real)])])], token="fedcba9876543210"),
        }
        for label, body in cases.items():
            with self.subTest(label):
                self.put(JOURNAL_REL, json.dumps(body))
                before = self.snap()
                for argv in (["generate"], ["generate", "--dry-run"], ["generate", "--check"]):
                    code, out, err = self.gen(*argv)
                    self.assertEqual(code, 3, (argv, out[:200], err))
                    self.assertNotIn("Traceback", err)
                self.assertIn("Nothing was changed", self.gen("generate")[2])
                self.assertSnapshotEqual(before)
                self.assertEqual(self.read("docs/.notes.%s.ai-rules-tmp" % TOKEN), b"my file\n")
                self.assertEqual(self.read(".CLAUDE.md.%s.ai-rules-tmp" % TOKEN), real)

    def test_a_staging_file_that_matches_the_journal_is_cleaned_up(self):
        data = b"staged by the interrupted run\n"
        name = ".CLAUDE.md.%s.ai-rules-tmp" % TOKEN
        self.put(name, data)
        (self.root / ".ai-rules-generated").mkdir()
        self.put(JOURNAL_REL, json.dumps(jbody([jentry("CLAUDE.md", pre="absent", post=["file:00"], staging=[
            jstage(name, ["file:" + sha(data)])])])))
        _, err, _ = self.applied("generate")
        self.assertIn("interrupted", err)
        self.assertFalse((self.root / name).exists())
        self.assertFalse((self.root / JOURNAL_REL).exists())

    def test_a_genuine_interrupted_run_still_recovers(self):
        for point in (0, 4, 30, 49):
            with self.subTest(fail_after=point):
                root = E.make_consumer(self.base, "genuine %d" % point)
                self.put("CLAUDE.md", "# Mine\n", 0o640, root=root)
                crash = {"AI_RULES_FAIL_AFTER": str(point), "AI_RULES_SKIP_ROLLBACK": "1"}
                self.assertEqual(self.gen("generate", env=crash, root=root)[0], 3)
                self.assertTrue((root / JOURNAL_REL).exists())
                self.assertEqual(self.gen("generate", "--check", root=root)[0], 1)
                self.applied("generate", root=root)
                self.clean(root=root)
                self.no_staging_leftovers(root)

    def test_malformed_journals_are_blocked_without_a_traceback(self):
        good = jentry("CLAUDE.md", staging=[jstage(".CLAUDE.md.%s.ai-rules-tmp" % TOKEN)])

        def without(key):
            e = dict(good)
            del e[key]
            return e

        table = {
            "missing pre": jbody([without("pre")]),
            "missing kind": jbody([without("kind")]),
            "missing staging": jbody([without("staging")]),
            "staging null": jbody([dict(good, staging=None)]),
            "staging not a list": jbody([dict(good, staging="x")]),
            "staging record a string": jbody([dict(good, staging=["x"])]),
            "staging states empty": jbody([dict(good, staging=[jstage("x", [])])]),
            "staging name a number": jbody([dict(good, staging=[{"name": 5, "states": ["file:1"]}])]),
            "entries not a list": {"format": 2, "token": TOKEN, "entries": {}},
            "entries null": {"format": 2, "token": TOKEN, "entries": None},
            "entry not an object": jbody(["x"]),
            "entry a list": jbody([[]]),
            "path not a string": jbody([dict(good, path=5)]),
            "path null": jbody([dict(good, path=None)]),
            "path escapes": jbody([dict(good, path="../x")]),
            "pre a number": jbody([dict(good, pre=5)]),
            "post not a list": jbody([dict(good, post="file:1")]),
            "post has numbers": jbody([dict(good, post=[1])]),
            "kind unknown": jbody([dict(good, kind="rm -rf")]),
            "extra key on entry": jbody([dict(good, extra=1)]),
            "extra top-level key": dict(jbody([good]), extra=1),
            "token missing": {"format": 2, "entries": []},
            "token a number": jbody([good], token=5),
            "token not hex": jbody([good], token="../../etc/passwd"),
            "format unknown": dict(jbody([good]), format=1),
            "format a bool": dict(jbody([good]), format=True),
            "top level a list": [],
            "top level a string": "x",
            "top level null": None,
            "top level a number": 7,
        }
        raw = {"not json": "{nope", "empty": "", "binary": b"\xff\xfe", "deeply nested": "[" * 5000 + "]" * 5000,
               "bom": "\ufeff{}"}
        (self.root / ".ai-rules-generated").mkdir()
        for label, body in list(table.items()) + list(raw.items()):
            with self.subTest(label):
                data = body if isinstance(body, (str, bytes)) else json.dumps(body)
                self.put(JOURNAL_REL, data)
                before = self.snap()
                for argv in (["generate"], ["generate", "--dry-run"], ["generate", "--check"]):
                    code, out, err = self.gen(*argv)
                    self.assertEqual(code, 3, (argv, out[:200], err[:300]))
                    self.assertNotIn("Traceback", err)
                    self.assertIn(JOURNAL_REL, err)
                    self.assertIn("delete", err)
                self.assertSnapshotEqual(before)


# ---------------------------------------------------------------------------
# Round 4: the apply/rollback/recovery boundary, by invariant
# ---------------------------------------------------------------------------

_REAL_OS = {n: getattr(os, n) for n in ("open", "replace", "unlink", "symlink", "mkdir", "rmdir")}
_REAL_RENAME = os.rename


def _arg_name(args, index):
    return os.path.basename(str(args[index])) if len(args) > index else ""


def _excl(args):
    return len(args) > 1 and bool(args[1] & os.O_EXCL)


class SwapOnce:
    """Just before the nth matching os call runs, a second actor renames the real parent away and
    puts a symlink to a sibling directory in its place."""

    def __init__(self, root, outside, moved, parent, fname, match, nth=1):
        self.root, self.outside, self.moved = root, outside, moved
        self.parent, self.fname, self.match, self.nth = parent, fname, match, nth
        self.seen = 0
        self.swapped = False

    def wrapper(self):
        real = _REAL_OS[self.fname]

        def call(*args, **kwargs):
            if not self.swapped and self.match(args):
                self.seen += 1
                if self.seen == self.nth:
                    _REAL_RENAME(str(self.root / self.parent), str(self.moved))
                    _REAL_OS["symlink"](str(self.outside), str(self.root / self.parent))
                    self.swapped = True
            return real(*args, **kwargs)

        return call


SWAP_CASES = {
    # execute
    "journal staging write": dict(fname="open", parent=".ai-rules-generated",
                                  match=lambda a: _excl(a) and _arg_name(a, 0).lstrip(".").startswith("apply-journal.json.")),
    "journal replace": dict(fname="replace", parent=".ai-rules-generated", decoy_tmp=["..apply-journal.json"],
                            match=lambda a: _arg_name(a, 1) == ".apply-journal.json"),
    "content staging write": dict(fname="open", parent=".ai-rules-generated",
                                  match=lambda a: _excl(a) and _arg_name(a, 0).startswith(".routes.json.")),
    "content replace": dict(fname="replace", parent=".ai-rules-generated", decoy_tmp=[".routes.json"],
                            match=lambda a: _arg_name(a, 1) == "routes.json"),
    "symlink create": dict(fname="symlink", parent=".claude/skills",
                           match=lambda a: _arg_name(a, 1).startswith(".prd-authoring.")),
    "fallback copy": dict(fname="open", parent=".github/agents", nth=2, env={"AI_RULES_FORCE_COPY_FALLBACK": "1"},
                          match=lambda a: _excl(a) and _arg_name(a, 0).startswith(".implementer-cloud.agent.md.")),
    "unlink of a deselected output": dict(fname="unlink", parent=".ai-rules-generated/rules", pre=True,
                                          argv=["--set", "rules.human-copyable-outputs=false"],
                                          match=lambda a: _arg_name(a, 0) == "12-human-copyable-outputs.md"),
    "directory create": dict(fname="mkdir", parent=".ai-rules-generated",
                             match=lambda a: _arg_name(a, 0) == "rules"),
    "directory removal": dict(fname="rmdir", parent=".ai-rules-generated/skills/prd-authoring", pre=True,
                              argv=["--set", "skills=false"], match=lambda a: _arg_name(a, 0) == "references"),
    "manifest write": dict(fname="replace", parent=".ai-rules-generated", decoy_tmp=[".manifest.json"],
                           match=lambda a: _arg_name(a, 1) == "manifest.json"),
    "config write": dict(fname="replace", parent="conf", init=True, decoy_tmp=[".ai-rules.yaml"],
                         match=lambda a: _arg_name(a, 1) == "ai-rules.yaml"),
    "journal unlink": dict(fname="unlink", parent=".ai-rules-generated",
                           match=lambda a: _arg_name(a, 0) == ".apply-journal.json"),
    # rollback
    "rollback restore replace": dict(fname="replace", parent=".github", nth=2, fail="last", user_copilot=True,
                                     decoy_tmp=[".copilot-instructions.md"], restore_tmp=True,
                                     match=lambda a: _arg_name(a, 1) == "copilot-instructions.md"),
    "rollback staging unlink": dict(fname="unlink", parent=".ai-rules-generated", fail="0", fixed_token=True,
                                    match=lambda a: _arg_name(a, 0).startswith(".routes.json.")),
    "rollback journal unlink": dict(fname="unlink", parent=".ai-rules-generated", fail="0",
                                    match=lambda a: _arg_name(a, 0) == ".apply-journal.json"),
    "rollback directory removal": dict(fname="rmdir", parent=".ai-rules-generated", fail="0",
                                       match=lambda a: _arg_name(a, 0) == "rules"),
    # recover
    "recover staging unlink": dict(fname="unlink", parent=".ai-rules-generated", crash=True, match=None),
    "recover journal unlink": dict(fname="unlink", parent=".ai-rules-generated", crash=True,
                                   match=lambda a: _arg_name(a, 0) == ".apply-journal.json"),
}
DECOYS = {
    ".apply-journal.json": b"decoy journal\n", "routes.json": b"decoy routes\n",
    "manifest.json": b"decoy manifest\n", "12-human-copyable-outputs.md": b"decoy rule\n",
    "ai-rules.yaml": b"decoy config\n",
}


class DirectoryBinding(Base):
    """I1: no mutation resolves its parent directory by path at the time of the system call."""

    def make_outside(self, case):
        outside = self.base / "outside"
        outside.mkdir()
        for name, data in DECOYS.items():
            (outside / name).write_bytes(data)
        for name in ("references", "rules"):
            (outside / name).mkdir()
        if case.get("fixed_token"):
            (outside / (".routes.json.%s.ai-rules-tmp" % TOKEN)).write_bytes(b"decoy staging\n")
        for base in case.get("decoy_tmp", []):  # a staged source that a path-based replace would pick up
            suffix = "r" if case.get("restore_tmp") else ""
            (outside / ("%s.%s.ai-rules-tmp%s" % (base, TOKEN, suffix))).write_bytes(b"decoy staging\n")
        return outside

    def run_case(self, label, case):
        if case.get("init"):
            (self.root / "conf").mkdir()
        if case.get("user_copilot"):
            self.put(".github/copilot-instructions.md", "# my copilot notes\n", 0o640)
        if case.get("pre"):
            self.applied("generate")
        outside = self.make_outside(case)
        env = dict(case.get("env", {}))
        argv = ["init", "--yes", "--config", "conf/ai-rules.yaml"] if case.get("init") else \
            ["generate"] + list(case.get("argv", []))
        if case.get("fail") == "last":
            ref = self.second_consumer("swap reference")
            self.put(".github/copilot-instructions.md", "# my copilot notes\n", 0o640, root=ref)
            out = self.gen("generate", root=ref)[1]
            env["AI_RULES_FAIL_AFTER"] = str(total_writes(out) - 1)
        elif case.get("fail") is not None:
            env["AI_RULES_FAIL_AFTER"] = case["fail"]
        if case.get("crash"):
            self.gen("generate", env={"AI_RULES_FAIL_AFTER": "9", "AI_RULES_SKIP_ROLLBACK": "1"})
            leftovers = sorted(p for p in E.file_view(self.root)
                               if p.startswith(".ai-rules-generated/") and p.endswith(".ai-rules-tmp"))
            self.assertTrue(leftovers, "the crashed run must leave a staging file to recover")
            (outside / os.path.basename(leftovers[0])).write_bytes(b"decoy staging\n")
            if case["match"] is None:
                target = os.path.basename(leftovers[0])
                case = dict(case, match=lambda a: _arg_name(a, 0) == target,
                            parent=os.path.dirname(leftovers[0]))
        before_outside = E.file_view(outside)
        hook = SwapOnce(self.root, outside, self.base / "moved", case["parent"], case["fname"], case["match"],
                        case.get("nth", 1))
        patches = [mock.patch.object(os, case["fname"], hook.wrapper())]
        if case.get("fixed_token") or case.get("decoy_tmp"):
            patches.append(mock.patch.object(A.secrets, "token_hex", return_value=TOKEN))
        for patch in patches:
            patch.start()
        try:
            code, out, err = self.gen(*argv, env=env)
        finally:
            for patch in patches:
                patch.stop()
        if os.environ.get("AI_RULES_DEBUG_SWAP"):
            print(label, code, out[-100:], err[-300:])
        self.assertTrue(hook.swapped, "%s: the hook never fired (%d matches)" % (label, hook.seen))
        self.assertEqual(E.file_view(outside), before_outside, "%s: something outside the consumer changed" % label)
        self.assertIn(code, (0, 3), "%s: %s %s" % (label, out[-200:], err[-400:]))
        self.assertNotIn("Traceback", err)

    def test_a_parent_swapped_just_before_a_mutation_never_redirects_it(self):
        for label, case in SWAP_CASES.items():
            with self.subTest(label):
                self.tmp.cleanup()
                self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
                self.base = Path(self.tmp.name)
                self.root = E.make_consumer(self.base)
                self.run_case(label, case)

    def test_the_reviewers_journal_case(self):
        outside = self.base / "outside"
        outside.mkdir()
        hook = SwapOnce(self.root, outside, self.base / "moved", ".ai-rules-generated", "open",
                        SWAP_CASES["journal staging write"]["match"])
        with mock.patch.object(os, "open", hook.wrapper()):
            code, out, err = self.gen("generate")
        self.assertTrue(hook.swapped)
        self.assertFalse(os.path.lexists(str(outside / ".apply-journal.json")))
        self.assertEqual(os.listdir(str(outside)), [])
        self.assertNotIn("Traceback", err)

    def test_an_ordinary_generate_still_passes_with_handles(self):
        self.applied("generate")
        self.read_only(["generate", "--check"], 0)
        self.applied("generate", "--set", "skills=false")
        self.no_staging_leftovers()


    def test_the_marked_path_fallback_still_applies_and_rolls_back(self):
        with mock.patch.object(A, "HAVE_DIR_FD", False):
            self.applied("generate")
            self.read_only(["generate", "--check"], 0)
            self.applied("generate", "--set", "skills=false")
            before = self.snap()
            code, out, err = self.gen("generate", "--set", "skills=true", env={"AI_RULES_FAIL_AFTER": "3"})
            self.assertEqual(code, 3, err)
            self.assertIn("rolled back, nothing was changed", err)
            self.assertSnapshotEqual(before)


class CreatedByThisRun(Base):
    """I2: a staging path is removed only if this run's exclusive create of that exact path succeeded."""

    def collide(self, rel, make):
        make(self.root / rel)
        before = self.snap()
        with mock.patch.object(A.secrets, "token_hex", return_value=TOKEN):
            code, out, err = self.gen("generate")
        self.assertEqual(code, 3, (out[-200:], err))
        self.assertNotIn("Traceback", err)
        self.assertIn(os.path.basename(rel), err, "the colliding path must be named")
        self.assertIn("already exists", err)
        self.assertSnapshotEqual(before)
        return err

    def test_user_bytes_at_the_journal_staging_name_survive(self):
        name = ".ai-rules-generated/..apply-journal.json.%s.ai-rules-tmp" % TOKEN
        self.collide(name, lambda p: (p.parent.mkdir(parents=True, exist_ok=True), p.write_bytes(b"user bytes\n"),
                                      os.chmod(str(p), 0o640)))
        self.assertEqual(self.read(name), b"user bytes\n")
        self.assertEqual(self.mode(name), 0o640)

    def test_user_bytes_at_a_content_staging_name_survive(self):
        name = ".ai-rules-generated/.routes.json.%s.ai-rules-tmp" % TOKEN
        self.collide(name, lambda p: (p.parent.mkdir(parents=True, exist_ok=True), p.write_bytes(b"user bytes\n")))
        self.assertEqual(self.read(name), b"user bytes\n")

    def test_a_user_symlink_at_a_link_staging_name_survives(self):
        name = ".claude/skills/.prd-authoring.%s.ai-rules-tmp" % TOKEN

        def make(p):
            p.parent.mkdir(parents=True, exist_ok=True)
            os.symlink("../../somewhere/else", str(p))

        self.collide(name, make)
        self.assertEqual(os.readlink(str(self.root / name)), "../../somewhere/else")

    def test_a_genuine_interrupted_run_still_recovers_and_checks_clean(self):
        for point in (0, 1, 7, 20, 45):
            with self.subTest(fail_after=point):
                root = E.make_consumer(self.base, "i2 genuine %d" % point)
                crash = {"AI_RULES_FAIL_AFTER": str(point), "AI_RULES_SKIP_ROLLBACK": "1"}
                self.assertEqual(self.gen("generate", env=crash, root=root)[0], 3)
                self.applied("generate", root=root)
                self.clean(root=root)
                self.no_staging_leftovers(root)


class RollbackTruth(Base):
    """I3: rollback state is recorded before each mutation; the message matches the tree."""

    def interrupt_after(self, fname, match, nth, exc=KeyboardInterrupt, argv=("generate",)):
        real = _REAL_OS[fname]
        state = {"seen": 0}

        def call(*args, **kwargs):
            result = real(*args, **kwargs)
            if state["seen"] < nth and match(args):
                state["seen"] += 1
                if state["seen"] == nth:
                    raise exc()
            return result

        before = self.snap()
        raised = None
        with mock.patch.object(os, fname, call):
            try:
                code, out, err = self.gen(*argv)
            except SystemExit as stop:
                raised, code, out, err = stop, None, "", ""
        self.assertEqual(state["seen"], nth, "the interrupt point was never reached")
        return before, code, out, err, raised

    def assert_truthful(self, before, code, err, raised, label):
        journal = (self.root / JOURNAL_REL).exists()
        self.assertNotIn("Traceback", err, label)
        if raised is None:
            self.assertEqual(code, 3, (label, err))
        if "nothing was changed" in err or (raised is not None and not journal):
            self.assertFalse(journal, "%s: the message says nothing changed but a journal remains" % label)
            self.assertSnapshotEqual(before, msg=label)
            self.no_staging_leftovers()
        else:
            self.assertTrue(journal, "%s: no journal and the tree differs: %s" % (label, err))
            self.assertIn(JOURNAL_REL, err, label)
            self.applied("generate")
            self.clean()
            self.no_staging_leftovers()

    def test_an_interrupt_right_after_a_content_replace_is_never_silently_lost(self):
        ref = self.second_consumer()
        counts = {"n": 0}
        real = _REAL_OS["replace"]

        def counting(*args, **kwargs):
            if _arg_name(args, 1) not in (".apply-journal.json",):
                counts["n"] += 1
            return real(*args, **kwargs)

        with mock.patch.object(os, "replace", counting):
            self.gen("generate", root=ref)
        total = counts["n"]
        self.assertGreater(total, 40)

        def content(args):
            return _arg_name(args, 1) != ".apply-journal.json"

        for exc in (KeyboardInterrupt, SystemExit):
            for nth in (1, 2, total - 1, total):
                with self.subTest(exc=exc.__name__, replace=nth):
                    self.tmp.cleanup()
                    self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
                    self.base = Path(self.tmp.name)
                    self.root = E.make_consumer(self.base)
                    self.put("CLAUDE.md", "# Mine\n", 0o640)
                    before, code, out, err, raised = self.interrupt_after("replace", content, nth, exc)
                    self.assert_truthful(before, code, err, raised, "%s after replace %d" % (exc.__name__, nth))

    def test_an_interrupt_right_after_an_unlink_of_a_deselected_output(self):
        self.applied("generate")
        before, code, out, err, raised = self.interrupt_after(
            "unlink", lambda a: _arg_name(a, 0) == "12-human-copyable-outputs.md", 1,
            argv=("generate", "--set", "rules.human-copyable-outputs=false"))
        self.assert_truthful(before, code, err, raised, "unlink")

    def test_an_interrupt_right_after_a_symlink_replace(self):
        for nth in (1, 3):
            with self.subTest(link=nth):
                self.tmp.cleanup()
                self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
                self.base = Path(self.tmp.name)
                self.root = E.make_consumer(self.base)
                before, code, out, err, raised = self.interrupt_after(
                    "replace", lambda a: _arg_name(a, 0).startswith(".prd-authoring.") or
                    _arg_name(a, 0).startswith(".implementer-cloud.agent.md."), nth)
                self.assert_truthful(before, code, err, raised, "symlink replace %d" % nth)

    def test_the_message_never_claims_more_than_the_tree_shows(self):
        self.put("CLAUDE.md", "# Mine\n", 0o640)
        real = _REAL_OS["replace"]
        state = {"n": 0}

        def call(*args, **kwargs):
            result = real(*args, **kwargs)
            if _arg_name(args, 1) == "CLAUDE.md":
                state["n"] += 1
                if state["n"] == 1:
                    Path(str(self.root / "CLAUDE.md")).write_bytes(b"edited meanwhile\n")
                    raise KeyboardInterrupt
            return result

        with mock.patch.object(os, "replace", call):
            code, out, err = self.gen("generate")
        self.assertEqual(code, 3)
        self.assertNotIn("nothing was changed", err)
        self.assertIn("rollback was incomplete", err)
        self.assertTrue((self.root / JOURNAL_REL).exists())
        self.assertEqual(self.read("CLAUDE.md"), b"edited meanwhile\n")


# ---------------------------------------------------------------------------
# Round 5: a staging object is removed only if this run created it and still owns it
# ---------------------------------------------------------------------------

USER_BYTES = b"user bytes that must survive\n"
USER_MODE = 0o640

STAGING_KINDS = {
    "journal staging": dict(create="write_excl", prefix="..apply-journal.json.", fail="replace"),
    "content staging": dict(create="write_excl", prefix=".routes.json.", fail_after="0"),
    "manifest staging": dict(create="write_excl", prefix=".manifest.json.", fail="replace"),
    "config staging": dict(create="write_excl", prefix=".ai-rules.yaml.", fail_after="0", init=True),
    "symlink staging": dict(create="symlink", prefix=".prd-authoring.", fail="replace"),
    "fallback-copy staging": dict(create="write_excl", prefix=".implementer-cloud.agent.md.", fail="replace",
                                  env={"AI_RULES_FORCE_COPY_FALLBACK": "1"}),
}


def put_user_object(path, data=USER_BYTES, mode=USER_MODE):
    """Replace whatever is at ``path`` with a user's regular file (real os calls, no handle)."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    fd = _REAL_OS["open"](path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        os.fchmod(handle.fileno(), mode)


class StagingOwnership(Base):
    """One rule for every staging removal: only the object this run created, still there, is unlinked."""

    def argv(self, kind):
        if kind.get("init"):
            (self.root / "conf").mkdir(exist_ok=True)
            return ["init", "--yes", "--config", "conf/ai-rules.yaml"]
        return ["generate"]

    def run_replaced_after_creation(self, label, kind, identical=False):
        env = dict(kind.get("env", {}))
        if "fail_after" in kind:
            env["AI_RULES_FAIL_AFTER"] = kind["fail_after"]
        prefix, created = kind["prefix"], kind["create"]
        seen = {"path": None}
        real_create = getattr(A._Dir, created)
        real_replace = A._Dir.replace

        def create(bound, *args, **kwargs):
            result = real_create(bound, *args, **kwargs)
            name = args[0] if created == "write_excl" else args[1]
            if seen["path"] is None and name.startswith(prefix) and name.endswith(TOKEN + ".ai-rules-tmp"):
                seen["path"] = os.path.join(bound.path, name)
                data = args[1] if (identical and created == "write_excl") else USER_BYTES
                put_user_object(seen["path"], data, USER_MODE)
            return result

        def replace(bound, src, dst):
            if kind.get("fail") == "replace" and src.startswith(prefix) and src.endswith(TOKEN + ".ai-rules-tmp"):
                raise OSError(5, "injected failure at replace")
            return real_replace(bound, src, dst)

        with mock.patch.object(A._Dir, created, create), mock.patch.object(A._Dir, "replace", replace), \
                mock.patch.object(A.secrets, "token_hex", return_value=TOKEN):
            code, out, err = self.gen(*self.argv(kind), env=env)
        self.assertIsNotNone(seen["path"], "%s: the staging object was never created" % label)
        rel = os.path.relpath(os.path.realpath(seen["path"]), os.path.realpath(str(self.root)))
        self.assertEqual(code, 3, (label, out[-200:], err[-500:]))
        self.assertNotIn("Traceback", err)
        return seen["path"], rel, err

    def test_a_replacement_after_creation_survives_rollback_with_bytes_and_mode(self):
        for label, kind in STAGING_KINDS.items():
            with self.subTest(label):
                self.tmp.cleanup()
                self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
                self.base = Path(self.tmp.name)
                self.root = E.make_consumer(self.base)
                path, rel, err = self.run_replaced_after_creation(label, kind)
                st = os.lstat(path)
                self.assertEqual(Path(path).read_bytes(), USER_BYTES, label)
                self.assertEqual(st.st_mode & 0o777, USER_MODE, label)
                self.assertIn(rel, err, label)
                self.assertIn("replaced by something else", err, label)
                self.assertNotIn("nothing was changed", err, label)
                self.assertIn("rollback was incomplete", err, label)

    def test_a_replacement_with_identical_bytes_still_survives_rollback(self):
        for label in ("content staging", "manifest staging", "journal staging"):
            with self.subTest(label):
                self.tmp.cleanup()
                self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
                self.base = Path(self.tmp.name)
                self.root = E.make_consumer(self.base)
                path, rel, err = self.run_replaced_after_creation(label, STAGING_KINDS[label], identical=True)
                self.assertTrue(os.path.lexists(path), "identity, not content, decides: %s was deleted" % rel)
                self.assertEqual(os.lstat(path).st_mode & 0o777, USER_MODE)
                self.assertNotIn("nothing was changed", err)

    def test_a_rerun_after_moving_the_foreign_file_aside_completes_and_checks_clean(self):
        for label in ("content staging", "manifest staging", "symlink staging", "fallback-copy staging"):
            with self.subTest(label):
                self.tmp.cleanup()
                self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
                self.base = Path(self.tmp.name)
                self.root = E.make_consumer(self.base)
                kind = STAGING_KINDS[label]
                path, rel, err = self.run_replaced_after_creation(label, kind)
                self.assertTrue((self.root / JOURNAL_REL).exists(), "an unverified rollback keeps the journal")
                refused = self.gen("generate")
                self.assertEqual(refused[0], 3, refused[2][-400:])
                self.assertIn(rel, refused[2])
                self.assertEqual(Path(path).read_bytes(), USER_BYTES)
                os.rename(path, str(self.base / "moved-aside"))
                self.assertEqual(self.gen("generate", env=kind.get("env"))[0], 0)
                self.clean()

    def crash_leaving(self, label):
        """An interrupted run (rollback skipped) that leaves staging objects of the given kind."""
        kind = STAGING_KINDS[label]
        env = {"AI_RULES_SKIP_ROLLBACK": "1"}
        env.update(kind.get("env", {}))
        real_replace = A._Dir.replace
        prefix = kind["prefix"]

        def replace(bound, src, dst):
            if "fail_after" not in kind and src.startswith(prefix) and src.endswith(TOKEN + ".ai-rules-tmp"):
                raise OSError(5, "injected failure at replace")
            return real_replace(bound, src, dst)

        if "fail_after" in kind:
            env["AI_RULES_FAIL_AFTER"] = "9"
        with mock.patch.object(A._Dir, "replace", replace), mock.patch.object(A.secrets, "token_hex",
                                                                               return_value=TOKEN):
            code = self.gen("generate", env=env)[0]
        self.assertEqual(code, 3)
        found = sorted(p for p in E.file_view(self.root) if p.endswith(TOKEN + ".ai-rules-tmp")
                       and os.path.basename(p).startswith(prefix if "fail_after" not in kind else "."))
        self.assertTrue(found, "no staging object left behind")
        return kind, found[0]

    def recover_with_swap(self, rel, kind):
        """Swap ``rel`` for a user file after recovery validated it and before it removes it."""
        name = os.path.basename(rel)
        hits = {"n": 0}
        attr = "unlink_owned" if hasattr(A._Dir, "unlink_owned") else "unlink"
        real = getattr(A._Dir, attr)

        def hook(bound, target, *args, **kwargs):
            if target == name and hits["n"] == 0:
                hits["n"] += 1
                put_user_object(os.path.join(bound.path, target))
            return real(bound, target, *args, **kwargs)

        with mock.patch.object(A._Dir, attr, hook):
            result = self.gen("generate", env=kind.get("env"))
        self.assertEqual(hits["n"], 1, "the swap never happened")
        return result

    def test_a_replacement_after_recovery_validated_a_file_survives(self):
        kind, rel = self.crash_leaving("content staging")
        code, out, err = self.recover_with_swap(rel, kind)
        self.assertEqual(code, 3, (out[-200:], err[-500:]))
        self.assertNotIn("Traceback", err)
        path = self.root / rel
        self.assertEqual(path.read_bytes(), USER_BYTES)
        self.assertEqual(os.lstat(str(path)).st_mode & 0o777, USER_MODE)
        self.assertIn(rel, err)
        self.assertTrue((self.root / JOURNAL_REL).exists(), "the journal is kept until every staging file is settled")
        os.rename(str(path), str(self.base / "moved-aside"))
        self.assertEqual(self.gen("generate")[0], 0)
        self.clean()
        self.no_staging_leftovers()

    def test_a_replacement_after_recovery_validated_a_symlink_survives(self):
        kind, rel = self.crash_leaving("symlink staging")
        self.assertTrue(os.path.islink(str(self.root / rel)))
        code, out, err = self.recover_with_swap(rel, kind)
        self.assertEqual(code, 3, (out[-200:], err[-500:]))
        path = self.root / rel
        self.assertFalse(os.path.islink(str(path)))
        self.assertEqual(path.read_bytes(), USER_BYTES)
        self.assertEqual(os.lstat(str(path)).st_mode & 0o777, USER_MODE)
        self.assertIn(rel, err)
        os.rename(str(path), str(self.base / "moved-aside"))
        self.assertEqual(self.gen("generate")[0], 0)
        self.clean()

    def test_unchanged_interrupted_runs_still_recover_at_several_crash_points(self):
        for label in ("content staging", "symlink staging", "manifest staging"):
            with self.subTest(label):
                self.tmp.cleanup()
                self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
                self.base = Path(self.tmp.name)
                self.root = E.make_consumer(self.base)
                kind, rel = self.crash_leaving(label)
                code, out, err = self.gen("generate", env=kind.get("env"))
                self.assertEqual(code, 0, err[-400:])
                self.clean()
                self.no_staging_leftovers()


class JournalReadIsNonBlocking(Base):
    """F6: a FIFO swapped in at the open of the journal must not hang any mode."""

    def crash(self):
        self.assertEqual(self.gen("generate", env={"AI_RULES_FAIL_AFTER": "5", "AI_RULES_SKIP_ROLLBACK": "1"})[0], 3)
        self.assertTrue((self.root / JOURNAL_REL).exists())

    def run_with_fifo(self, argv):
        import signal
        journal = str(self.root / JOURNAL_REL)
        real = os.open
        state = {"swapped": False}

        def opener(path, flags, *args, **kwargs):
            if not state["swapped"] and os.path.basename(str(path)) == ".apply-journal.json" \
                    and not flags & os.O_CREAT:
                state["swapped"] = True
                os.unlink(journal)
                os.mkfifo(journal)
            return real(path, flags, *args, **kwargs)

        class Hung(BaseException):
            pass

        def alarm(signum, frame):
            raise Hung()

        old = signal.signal(signal.SIGALRM, alarm)
        signal.alarm(10)
        try:
            with mock.patch.object(os, "open", opener):
                return self.gen(*argv)
        except Hung:
            self.fail("%s hung on a FIFO swapped in for the journal" % list(argv))
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)
            self.assertTrue(state["swapped"], "the swap never happened")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs mkfifo")
    def test_every_mode_returns_promptly_when_the_journal_becomes_a_fifo(self):
        for argv in (["generate"], ["generate", "--check"], ["generate", "--dry-run"]):
            with self.subTest(argv=argv):
                self.tmp.cleanup()
                self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-own-")
                self.base = Path(self.tmp.name)
                self.root = E.make_consumer(self.base)
                self.crash()
                code, out, err = self.run_with_fifo(argv)
                self.assertEqual(code, 3, (out[-200:], err[-500:]))
                self.assertNotIn("Traceback", err)
                self.assertIn(JOURNAL_REL, err)
                import stat as _stat
                self.assertTrue(_stat.S_ISFIFO(os.lstat(str(self.root / JOURNAL_REL)).st_mode))


class StaticBoundary(unittest.TestCase):
    """apply.py may mutate the consumer only inside the bound-directory classes."""

    MUTATORS = {"open", "unlink", "remove", "rename", "replace", "symlink", "mkdir", "makedirs", "rmdir", "chmod",
                "link", "truncate", "utime", "fchmod", "chown", "removedirs", "renames", "write", "mkfifo", "mknod"}
    PATH_ONLY = {"write_text", "write_bytes", "touch", "symlink_to", "hardlink_to", "rename", "chmod", "unlink_path"}
    ALLOWED = ("_Dir", "_Tree")
    FORBIDDEN_IMPORTS = {"shutil", "pathlib", "tempfile", "subprocess"}

    def tree(self):
        import ast
        return ast.parse(Path(A.__file__).read_text(encoding="utf-8"))

    def calls(self):
        import ast
        found = []

        def visit(node, scope):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef)):
                scope = scope + [node.name]
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "os" \
                        and fn.attr in self.MUTATORS:
                    found.append(("os." + fn.attr, scope, node.lineno))
                if isinstance(fn, ast.Attribute) and fn.attr in self.PATH_ONLY:
                    found.append(("." + fn.attr, scope, node.lineno))
                if isinstance(fn, ast.Name) and fn.id == "open":
                    mode = node.args[1] if len(node.args) > 1 else None
                    text = mode.value if isinstance(mode, ast.Constant) else "?"
                    if any(c in str(text) for c in "wax+?"):
                        found.append(("open(write)", scope, node.lineno))
            for child in ast.iter_child_nodes(node):
                visit(child, scope)

        visit(self.tree(), [])
        return found

    def test_every_mutation_goes_through_the_bound_directory_abstraction(self):
        offenders = ["%s at apply.py:%d in %s" % (call, line, ".".join(scope) or "<module>")
                     for call, scope, line in self.calls() if not scope or scope[0] not in self.ALLOWED]
        self.assertEqual(offenders, [], "path-based mutation outside _Dir/_Tree")

    def test_no_path_library_that_could_mutate_by_name_is_imported(self):
        import ast
        names = set()
        for node in ast.walk(self.tree()):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            if isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        self.assertEqual(names & self.FORBIDDEN_IMPORTS, set())

    def test_no_staging_object_is_unlinked_except_through_unlink_owned(self):
        import ast
        tree = self.tree()
        sites = []

        def visit(node, scope):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef)):
                scope = scope + [node.name]
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "unlink":
                sites.append(".".join(scope))
            for child in ast.iter_child_nodes(node):
                visit(child, scope)

        visit(tree, [])
        # destination removals of a deselected output and the rollback of a created destination: they act on
        # content-fingerprinted destinations, never on a staging name
        allowed = {"_Dir.unlink", "_Dir.unlink_owned", "_step", "_restore"}
        stray = sorted(set(sites) - allowed)
        self.assertEqual(stray, [], "an unlink outside unlink_owned, the destination steps and the primitive")
        self.assertIn("_Dir.unlink_owned", sites)

    def test_the_abstraction_exists_and_uses_directory_handles(self):
        inside = [c for c, scope, _ in self.calls() if scope and scope[0] in self.ALLOWED]
        self.assertGreaterEqual(len(inside), 8, "the check would be vacuous")
        self.assertTrue(A.HAVE_DIR_FD, "this platform must use directory handles")
        self.assertIn("dir_fd=self.fd", Path(A.__file__).read_text(encoding="utf-8"))


class BaselineCopies(Base):
    def test_an_untouched_baseline_era_agent_copy_is_adopted_and_a_customized_one_is_not(self):
        current = (E.ROOT / AGENT).read_bytes()
        baseline = strip_markers(current.decode()).encode()
        self.assertNotEqual(baseline, current, "the test is only meaningful if the current source has markers")
        self.put(AGENT, baseline, 0o644)
        out = self.read_only(["generate", "--dry-run"], 0)[1]
        self.assertIn("known unmodified legacy copy", out)
        self.applied("generate")
        self.assertTrue((self.root / AGENT).is_symlink())
        other = self.second_consumer()
        self.put(AGENT, baseline + b"\nlocal change\n", 0o640, root=other)
        self.blocked(["generate"], [AGENT], root=other)
        self.put(AGENT, baseline.replace(b"asynchronous", b"synchronous", 1), 0o640, root=other)
        self.blocked(["generate"], [AGENT], root=other)


if __name__ == "__main__":
    unittest.main()
