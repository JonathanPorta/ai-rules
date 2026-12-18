"""Documentation coverage: the site builds from the shipped catalog and has no gaps.

Fast enough for ``make check``. The slower mutation tests live in
``tests/generator/test_docs.py``.
"""

from __future__ import annotations

import html
import json
import os
import re
import unittest
from pathlib import Path

from ai_rules_generator.catalog import load_catalog
from ai_rules_generator.docs import SCHEMA_KEY, anchor_for, check_site, site_files

ROOT = Path(__file__).resolve().parents[3]


class DocsCoverageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = load_catalog(ROOT)
        cls.files = site_files(cls.catalog, ROOT)

    def text(self, rel: str) -> str:
        return self.files[rel].decode("utf-8")

    def test_site_has_no_problems(self) -> None:
        problems = check_site(self.files, package_root=ROOT, catalog=self.catalog)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_every_catalog_key_has_an_anchor_and_a_record(self) -> None:
        page = self.text("settings/index.html")
        data = json.loads(self.text("data/settings.json"))
        records = {r["key"]: r for r in data["settings"]}
        expected = [SCHEMA_KEY] + self.catalog.config_keys()
        self.assertEqual(sorted(records), sorted(expected))
        for key in expected:
            anchor = anchor_for(key)
            self.assertIn('<section class="setting" id="%s"' % anchor, page, key)
            self.assertIn('href="#%s"' % anchor, page, key)
            self.assertEqual(records[key]["anchor"], anchor)
        self.assertEqual(anchor_for("workflows.shared-local"), "workflows-shared-local")

    def test_invariants_page_lists_every_invariant_with_its_reason(self) -> None:
        page = html.unescape(self.text("invariants/index.html"))
        invariants = [r for r in self.catalog.rules if not r.selectable]
        self.assertEqual(len(invariants), 10)
        for rule in invariants:
            self.assertIn(rule.id, page)
            self.assertIn(rule.invariant_reason, page, rule.id)
        self.assertIn("No setting grants publication rights or suppresses a safety or review requirement", page)

    def test_build_is_deterministic(self) -> None:
        again = site_files(self.catalog, ROOT)
        self.assertEqual(sorted(again), sorted(self.files))
        for rel in self.files:
            self.assertEqual(again[rel], self.files[rel], rel)

    def test_no_absolute_path_leaks_into_the_site(self) -> None:
        # The system temp directory itself is not a needle: on Linux it is
        # "/tmp", which the shipped rules legitimately mention (/tmp/ai-*).
        # A leaked build directory is caught by its "ai-rules-docs-" prefix.
        needles = [str(ROOT), str(ROOT.resolve()), os.path.expanduser("~"), "/Users/", "/private/",
                   "/var/folders", "/home/runner", "ai-rules-docs-"]
        for rel, data in self.files.items():
            text = data.decode("utf-8", errors="replace")
            for needle in needles:
                self.assertNotIn(needle, text, "%s contains %s" % (rel, needle))

    def test_every_internal_reference_is_relative(self) -> None:
        for rel, data in self.files.items():
            if not rel.endswith(".html"):
                continue
            for value in re.findall(r'(?:src|href)="([^"]*)"', data.decode("utf-8")):
                self.assertFalse(value.startswith("/"), "%s: %s" % (rel, value))

    def test_site_works_without_javascript(self) -> None:
        # Search and copy buttons are added by script; the content must not depend on it.
        page = self.text("settings/index.html")
        self.assertIn('<div id="search-slot"></div>', page)
        self.assertNotIn("onclick", page)
        self.assertIn('<h1>Settings reference</h1>', page)


if __name__ == "__main__":
    unittest.main()
