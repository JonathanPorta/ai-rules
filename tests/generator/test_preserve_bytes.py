"""F9: every byte outside the managed markers survives every transition; only proven separators are removed."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
