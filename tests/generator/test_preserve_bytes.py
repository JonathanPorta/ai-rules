"""F9: every byte outside the managed markers survives every transition; only proven separators are removed."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from ai_rules_generator.errors import BlockedError
from ai_rules_generator.manifest import MANIFEST_REL, load_manifest
from tests.generator import engine_support as E
from tests.generator.test_ownership import Base, platforms_arg, stub_bytes

HOSTS = {
    "claude": "CLAUDE.md",
    "copilot": ".github/copilot-instructions.md",
    "cursor": ".cursor/rules/ai-rules.mdc",
    "windsurf": ".windsurf/rules/ai-rules.md",
    "amp": "AGENTS.md",
}
FM = b"---\ndescription: mine\nalwaysApply: true\n---\n"
BEGIN = b"<!-- ai-rules:generated:begin"
END_PREFIX = b"<!-- ai-rules:generated:end"


def split(data: bytes):
    """(bytes before the begin-marker line, bytes after the end-marker line), or None without a block."""
    start = data.find(BEGIN)
    if start < 0:
        return None
    end = data.index(END_PREFIX, start)
    end = data.index(b"\n", end) + 1
    return data[:start], data[end:]


class PreserveBytes(Base):
    def host(self, platform):
        return HOSTS[platform]

    def other(self, platform):
        return "claude" if platform != "claude" else "copilot"

    def deselect(self, platform, root):
        """Drop ``platform``; the root AGENTS.md block belongs to every selection, so amp has no deselection."""
        if platform == "amp":
            return False
        self.applied("generate", *self.select(self.other(platform)), root=root)
        return True

    def select(self, *names):
        return platforms_arg(*names)

    def test_whitespace_only_files_are_user_content(self):
        shapes = [b" \t\r\n\r\n", b"\n", b"   ", b"\r\n", b"\t\n\n"]
        for platform in HOSTS:
            for shape in shapes:
                with self.subTest(platform=platform, shape=shape):
                    root = E.make_consumer(self.base, "ws-%s-%d" % (platform, hash(shape) % 9999))
                    dest = self.host(platform)
                    self.put(dest, shape, 0o640, root=root)
                    self.applied("generate", *self.select(platform), root=root)
                    data = self.read(dest, root=root)
                    got = split(data)
                    self.assertIsNotNone(got, data)
                    self.assertTrue(got[1].endswith(shape) or got[0].endswith(shape), (shape, data))
                    self.clean(self.select(platform), root=root)
                    if self.deselect(platform, root):
                        self.assertEqual(self.read(dest, root=root), shape, "user bytes changed on deselection")

    def test_user_text_before_after_and_both_survive_every_step(self):
        for platform in HOSTS:
            for before, after in ((b"", b"# Mine\nline\n"), (b"# Top\n", b""), (b"# Top\n\n", b"\n# Bottom\n")):
                with self.subTest(platform=platform, before=before, after=after):
                    root = E.make_consumer(self.base, "ba-%s-%d" % (platform, hash((before, after)) % 9999))
                    dest = self.host(platform)
                    body = before + after
                    head = FM if platform in ("cursor", "windsurf") else b""
                    self.put(dest, head + body if body else head, 0o640, root=root)
                    original = self.read(dest, root=root)
                    self.applied("generate", *self.select(platform), root=root)
                    self.assertIn(body, self.read(dest, root=root))
                    self.clean(self.select(platform), root=root)
                    if self.deselect(platform, root):
                        self.assertEqual(self.read(dest, root=root), original)

    def test_user_note_appended_after_the_end_marker(self):
        for platform in HOSTS:
            for note in (b"# user note\n", b"\n# user note\n", b"\n\n  # indented\n"):
                with self.subTest(platform=platform, note=note):
                    root = E.make_consumer(self.base, "note-%s-%d" % (platform, hash(note) % 9999))
                    dest = self.host(platform)
                    self.applied("generate", *self.select(platform), root=root)
                    created = self.read(dest, root=root)
                    self.put(dest, created + note, 0o640, root=root)
                    self.clean(self.select(platform), root=root)
                    if self.deselect(platform, root):
                        left = self.read(dest, root=root)
                        self.assertTrue(left.endswith(note), (note, left))
                        self.assertEqual(split(left), None)

    def test_a_file_the_generator_created_is_removed_completely(self):
        for platform in HOSTS:
            with self.subTest(platform=platform):
                root = E.make_consumer(self.base, "own-%s" % platform)
                dest = self.host(platform)
                self.applied("generate", *self.select(platform), root=root)
                self.assertTrue((root / dest).exists())
                if not self.deselect(platform, root):
                    continue
                self.assertFalse((root / dest).exists(), "an untouched generated file must not be left behind")

    def test_round_trip_is_stable(self):
        for platform in HOSTS:
            with self.subTest(platform=platform):
                root = E.make_consumer(self.base, "rt-%s" % platform)
                dest = self.host(platform)
                head = FM if platform in ("cursor", "windsurf") else b""
                self.put(dest, head + b"# Mine\n", 0o640, root=root)
                original = self.read(dest, root=root)
                for _ in range(2):
                    self.applied("generate", *self.select(platform), root=root)
                    self.clean(self.select(platform), root=root)
                    if not self.deselect(platform, root):
                        break
                    self.assertEqual(self.read(dest, root=root), original)

    def test_a_block_update_keeps_the_user_regions(self):
        dest = "AGENTS.md"  # the root block changes with the settings
        self.put(dest, b"# Top\n\nmid\n", 0o640)
        self.applied("generate", *self.select("claude"))
        first = self.read(dest)
        self.applied("generate", *self.select("claude"), "--set", "workflows.shared-local=edit-only")
        second = self.read(dest)
        self.assertNotEqual(first, second)
        self.assertEqual(split(first)[1], split(second)[1])
        self.assertEqual(split(first)[0], split(second)[0])
        self.clean(self.select("claude") + ["--set", "workflows.shared-local=edit-only"])

    def test_a_manifest_without_separator_records_still_checks_clean_and_strips_only_the_block(self):
        self.put("CLAUDE.md", b"# Mine\n", 0o640)
        self.applied("generate", *self.select("claude"))
        manifest = self.manifest()
        entry = [e for e in manifest["entries"] if e["path"] == "CLAUDE.md"][0]
        for key in ("separator_before", "separator_after"):
            entry.pop(key, None)  # what the previous version wrote
        self.put(".ai-rules-generated/manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        self.clean(self.select("claude"))
        self.applied("generate", *self.select("copilot"))
        left = self.read("CLAUDE.md")
        self.assertIn(b"# Mine\n", left)
        self.assertEqual(split(left), None)


    def tamper(self, entry_path, **fields):
        manifest = self.manifest()
        entry = [e for e in manifest["entries"] if e["path"] == entry_path][0]
        entry.update(fields)
        self.put(MANIFEST_REL, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    def test_a_manifest_separator_that_covers_user_text_is_refused(self):
        for key in ("separator_after", "separator_before"):
            with self.subTest(key=key):
                root = E.make_consumer(self.base, "tamper-" + key)
                self.applied("generate", *self.select("claude"), root=root)
                self.put("CLAUDE.md", self.read("CLAUDE.md", root=root) + b"\n# user note\n", 0o640, root=root)
                self.applied("generate", *self.select("claude"), root=root)
                self.tamper_in(root, "CLAUDE.md", **{key: "\n# user note\n"})
                before = self.snap(root)
                note = self.read("CLAUDE.md", root=root)
                for argv in (["generate", "--check"], ["generate", "--dry-run"], ["generate"]):
                    got = self.blocked(argv + self.select("copilot"), ["invalid manifest", key], root=root)
                    self.assertIn("nothing was changed", got[2])
                self.assertEqual(self.read("CLAUDE.md", root=root), note)
                self.assertTrue(note.endswith(b"\n# user note\n"))
                self.assertSnapshotEqual(before, root)

    def tamper_in(self, root, entry_path, **fields):
        path = root / MANIFEST_REL
        manifest = json.loads(path.read_text(encoding="utf-8"))
        [e for e in manifest["entries"] if e["path"] == entry_path][0].update(fields)
        path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def test_a_legitimately_recorded_separator_is_still_taken_back(self):
        # A frontmatter-less existing file gets "\n" after the block; deselecting returns the file to its bytes.
        self.put("CLAUDE.md", b"# Mine\n", 0o640)
        self.applied("generate", *self.select("claude"))
        entry = [e for e in self.manifest()["entries"] if e["path"] == "CLAUDE.md"][0]
        self.assertEqual(entry.get("separator_after"), "\n")
        self.clean(self.select("claude"))
        self.applied("generate", *self.select("copilot"))
        self.assertEqual(self.read("CLAUDE.md"), b"# Mine\n")

    def test_every_separator_the_planner_records_is_accepted_by_the_manifest_loader(self):
        """The planner and the loader's allow-list cannot drift: whatever the planner emits must load."""
        crlf_fm = b"---\r\ndescription: mine\r\n---\r\nbody\r\n"
        shapes = {
            "absent": None,
            "empty": b"",
            "plain": b"# Mine\n",
            "plain-no-newline": b"mine",
            "frontmatter-body": FM + b"# Mine\n",
            "frontmatter-only": FM,
            "frontmatter-no-final-newline": FM.rstrip(b"\n"),
            "frontmatter-crlf": crlf_fm,
            "frontmatter-crlf-only": b"---\r\ndescription: mine\r\n---",
        }
        seen = {"separator_before": set(), "separator_after": set()}
        for platform in HOSTS:
            shapes_here = dict(shapes)
            shapes_here["legacy-stub"] = stub_bytes(platform)
            for label, content in shapes_here.items():
                with self.subTest(platform=platform, shape=label):
                    root = E.make_consumer(self.base, "seps-%s-%s" % (platform, label))
                    if content is not None:
                        self.put(self.host(platform), content, 0o640, root=root)
                    for _ in range(2):  # the second run takes the recorded separators back through "kept"
                        code, out, err = self.gen("generate", *self.select(platform), root=root)
                        self.assertIn(code, (0,), out + err)
                        manifest = load_manifest(root)  # raises when the allow-list rejects a recorded value
                        for entry in manifest.entries.values():
                            for key in seen:
                                if key in entry:
                                    seen[key].add((entry["path"], entry[key]))
        before = {value for _, value in seen["separator_before"]}
        after = {value for _, value in seen["separator_after"]}
        self.assertEqual(after, {"\n"})
        self.assertTrue({"\n", "\r\n"} <= before, before)
        for path, template in ((".cursor/rules/ai-rules.mdc", "cursor"), (".windsurf/rules/ai-rules.md", "windsurf")):
            prefix = (E.ROOT / "generator" / "templates" / "blocks" / ("%s.frontmatter.md" % template)).read_text(encoding="utf-8")
            self.assertIn((path, prefix), seen["separator_before"])
        for path, value in seen["separator_before"]:
            self.assertTrue(value in ("\n", "\r\n") or path in (".cursor/rules/ai-rules.mdc", ".windsurf/rules/ai-rules.md"),
                            (path, value))

    def test_an_older_release_frontmatter_prefix_loads_and_is_never_taken_back(self):
        """A prefix this release does not write is treated as not recorded: upgrade works, and it is left in the file."""
        for platform, template in (("cursor", "cursor"), ("windsurf", "windsurf")):
            with self.subTest(platform=platform):
                root = E.make_consumer(self.base, "oldprefix-" + platform)
                dest = self.host(platform)
                self.applied("generate", *self.select(platform), root=root)
                current = (E.ROOT / "generator" / "templates" / "blocks" / ("%s.frontmatter.md" % template)).read_text()
                old = current.replace("Project AI development rules", "Project rules from an earlier release")
                self.assertNotEqual(old, current)
                self.tamper_in(root, dest, separator_before=old)
                data = self.read(dest, root=root)
                self.assertTrue(data.startswith(current.encode()))
                self.put(dest, old.encode() + data[len(current.encode()):], 0o640, root=root)
                code, out, err = self.gen("generate", "--check", *self.select(platform), root=root)
                self.assertNotEqual(code, 3, out + err)
                self.applied("generate", *self.select(platform), root=root)
                self.clean(self.select(platform), root=root)
                self.assertTrue(self.read(dest, root=root).startswith(old.encode()))
                self.deselect(platform, root)
                left = self.read(dest, root=root)
                self.assertTrue(left.startswith(old.encode()), left)
                self.assertIsNone(split(left))

    def test_user_text_named_as_a_prefix_separator_is_not_taken_back(self):
        for platform in ("cursor", "windsurf"):
            with self.subTest(platform=platform):
                root = E.make_consumer(self.base, "prefixtamper-" + platform)
                dest = self.host(platform)
                self.put(dest, b"---\ndescription: mine\n---\n# user text\n", 0o640, root=root)
                self.applied("generate", *self.select(platform), root=root)
                self.tamper_in(root, dest, separator_before="---\ndescription: mine\n---\n")  # the user's own text before the block
                self.assertTrue(self.read(dest, root=root).startswith(b"---\ndescription: mine\n---\n"))
                self.deselect(platform, root)
                self.assertEqual(self.read(dest, root=root), b"---\ndescription: mine\n---\n# user text\n")

    def test_the_current_prefix_is_still_taken_back_for_a_file_the_generator_created(self):
        for platform in ("cursor", "windsurf"):
            with self.subTest(platform=platform):
                root = E.make_consumer(self.base, "created-" + platform)
                self.applied("generate", *self.select(platform), root=root)
                self.assertTrue((root / self.host(platform)).exists())
                self.deselect(platform, root)
                self.assertFalse((root / self.host(platform)).exists())

    def test_the_loader_rejects_a_separator_it_cannot_have_written(self):
        self.applied("generate", *self.select("claude"))
        for key, bad in (("separator_after", "x"), ("separator_before", "\n\n"), ("separator_after", "\r\n"),
                         ("separator_after", " \n"), ("separator_before", "---\n")):
            with self.subTest(key=key, value=bad):
                good = self.read(MANIFEST_REL)
                self.tamper("CLAUDE.md", **{key: bad})
                with self.assertRaises(BlockedError) as ctx:
                    load_manifest(self.root)
                self.assertIn(key, str(ctx.exception))
                self.put(MANIFEST_REL, good)


if __name__ == "__main__":
    unittest.main()
