"""Old CLI behavior: install.sh and setup.sh keep their captured behavior.

Compares a fresh capture from the CURRENT checkout with cli.json (captured
from the pinned revision). install.sh --help may gain lines (new subcommands);
every baseline help line must remain, in order. Everything else is exact.
"""

from __future__ import annotations

import json
import os
import unittest

from tests.generator import baseline_extract as be

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURE = os.path.join(ROOT, "tests", "generator", "fixtures", "baseline", "cli.json")
GUIDANCE = (
    "If this change to legacy CLI behavior is intentional and approved, update "
    "the fixture and record the reason; otherwise revert."
)
HELP_KEYS = ("install --help",)


def is_subsequence(needle, haystack):
    position = iter(haystack)
    return all(line in position for line in needle)


class LegacyCliTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        with open(FIXTURE, encoding="utf-8") as handle:
            cls.expected = json.load(handle)
        cls.actual = be.capture_cli(ROOT)

    def test_same_scenarios(self):
        self.assertEqual(sorted(self.actual), sorted(self.expected))

    def test_install_help_keeps_every_baseline_line(self):
        base = self.expected["install --help"]
        now = self.actual["install --help"]
        self.assertEqual(now["exit_code"], base["exit_code"])
        missing_or_reordered = not is_subsequence(
            base["stdout"].split("\n"), now["stdout"].split("\n")
        )
        self.assertFalse(
            missing_or_reordered,
            "install.sh --help lost or reordered a baseline line.\n"
            "baseline:\n%s\ncurrent:\n%s\n%s"
            % (base["stdout"], now["stdout"], GUIDANCE),
        )

    def test_exact_scenarios(self):
        for key in sorted(self.expected):
            if key in HELP_KEYS:
                continue
            with self.subTest(scenario=key):
                self.assertEqual(
                    self.actual[key], self.expected[key], "%s changed. %s" % (key, GUIDANCE)
                )


if __name__ == "__main__":
    unittest.main()
