"""Conditional markers in canonical Markdown stay sound and invisible (fast, static)."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

from ai_rules_generator.catalog import load_catalog
from ai_rules_generator.markers import MarkerError, apply_markers, strip_markers
from ai_rules_generator.render import REGION_IDS, scan_markers
from tests.generator import baseline_extract as be

ROOT = Path(__file__).resolve().parents[3]
CANONICAL_ROOTS = ("AGENTS.md", "rules", "agents", "skills", "templates", ".github/agents")


def always(key):
    return True


class MarkerScanTests(unittest.TestCase):
    def test_shipped_tree_is_clean(self):
        self.assertEqual(scan_markers(ROOT, load_catalog(ROOT)), [])

    def test_every_marker_key_exists_in_the_catalog(self):
        # scan_markers rejects an unknown key; prove it by naming one that cannot exist.
        with self.assertRaises(MarkerError):
            apply_markers('<!-- ai-rules:when key="rules.not-a-rule" -->\nx\n<!-- ai-rules:end -->\n',
                          "x.md", lambda key: (_ for _ in ()).throw(KeyError(key)), {})

    def test_region_ids_are_the_ones_the_renderer_knows(self):
        self.assertEqual(
            sorted(REGION_IDS),
            ["cloud-root-lookup", "domain-rules", "numbering-comment", "optional-rules",
             "reviewer-workflow-trigger"],
        )


class MarkerEngineTests(unittest.TestCase):
    def apply(self, text, **truth):
        return apply_markers(text, "t.md", lambda key: truth[key.replace(".", "_").replace("-", "_")], {})

    def test_when_keeps_or_drops_block_and_inline(self):
        text = ('a\n<!-- ai-rules:when key="rules.x" -->\nkept\n<!-- ai-rules:end -->\nb '
                '<!-- ai-rules:when key="rules.x" -->inline<!-- ai-rules:end --> c\n')
        self.assertEqual(self.apply(text, rules_x=True), "a\nkept\nb inline c\n")
        self.assertEqual(self.apply(text, rules_x=False), "a\nb  c\n")

    def test_negation_and_line_markers(self):
        text = 'row one\nrow two<!-- ai-rules:line key="!rules.x" -->\nrow three\n'
        self.assertEqual(self.apply(text, rules_x=True), "row one\nrow three\n")
        self.assertEqual(self.apply(text, rules_x=False), "row one\nrow two\nrow three\n")

    def test_region_replaces_body_or_keeps_it(self):
        text = 'a\n<!-- ai-rules:region id="r" -->\nold\n<!-- ai-rules:endregion -->\nb\n'
        replaced = apply_markers(text, "t.md", always, {"r": lambda body, inline: "new\n"})
        self.assertEqual(replaced, "a\nnew\nb\n")
        kept = apply_markers(text, "t.md", always, {"r": lambda body, inline: None})
        self.assertEqual(kept, "a\nold\nb\n")

    def test_unsupported_shapes_raise_with_file_and_line(self):
        for text in (
            '<!-- ai-rules:when key="a" -->\n<!-- ai-rules:when key="b" -->\n',
            '<!-- ai-rules:end -->\n',
            '<!-- ai-rules:when key="a" -->\nx\n',
            '<!-- ai-rules:region id="r" -->\n<!-- ai-rules:when key="a" -->\n',
            'x <!-- ai-rules:line key="a" -->\n<!-- ai-rules:line key="a" -->\n',
            '<!-- ai-rules:when -->\n',
        ):
            with self.assertRaises(MarkerError, msg=text) as raised:
                apply_markers(text, "doc.md", always, {"r": lambda b, i: None})
            self.assertRegex(str(raised.exception), r"^doc\.md:\d+: ")


class LegacyVisibilityTests(unittest.TestCase):
    """Markers are invisible: stripped text equals the pinned revision byte for byte."""

    def marked_files(self):
        found = []
        for rel in CANONICAL_ROOTS:
            base = ROOT / rel
            paths = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file())
            for path in paths:
                if path.is_symlink():
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                if "<!-- ai-rules:" in text and "ai-rules:generated:" not in text:
                    found.append(str(path.relative_to(ROOT)))
        return found

    def test_extractor_and_renderer_strip_identically(self):
        for rel in self.marked_files():
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual(be.strip_markers(text), strip_markers(text), rel)

    def test_stripped_text_equals_pinned_revision(self):
        revision = be.PINNED_REVISION
        probe = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", revision + "^{commit}"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if probe.returncode != 0:
            self.skipTest("pinned commit %s is not available in this clone" % revision[:12])
        files = self.marked_files()
        self.assertTrue(files, "expected canonical files to carry markers")
        for rel in files:
            shown = subprocess.run(["git", "-C", str(ROOT), "show", "%s:%s" % (revision, rel)],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.assertEqual(shown.returncode, 0, "%s is not in the pinned revision" % rel)
            current = strip_markers((ROOT / rel).read_text(encoding="utf-8"))
            # The pinned side is stripped too, so the pin can move to a revision
            # that already carries markers. For a marker-free pin this is a no-op.
            self.assertEqual(
                current, strip_markers(shown.stdout.decode("utf-8")),
                "%s: removing the markers must give the pinned legacy text byte for byte. "
                "A visible edit belongs in an approved change, not in a marker commit." % rel)

    def test_marked_files_are_the_expected_ones(self):
        self.assertEqual(
            sorted(self.marked_files()),
            [".github/agents/implementer-cloud.agent.md", "AGENTS.md", "agents/reviewer.md",
             "rules/09-git-and-publication-boundaries.md"],
        )


if __name__ == "__main__":
    unittest.main()
