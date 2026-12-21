"""Old CLI behavior: install.sh and setup.sh keep their captured behavior.

Compares a fresh capture from the CURRENT checkout with cli.json (captured
from the pinned revision).

Two things may legitimately differ from the pinned capture, and nothing else:

* install.sh usage text may gain lines (new subcommands). Every baseline line
  must remain, in order. This covers ``install --help`` and the stdout of
  ``install --bogus``, whose unknown-option branch prints the same usage.
* The release workflow restamps ``.version`` on every release, and
  ``setup.sh --check`` prints that tag. The expected text is compared with the
  pinned tag replaced by the tag in the current ``.version``.

Exit codes, stderr and every other scenario are compared exactly.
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
# Scenarios whose stdout is install.sh usage text.
USAGE_STDOUT_KEYS = ("install --help", "install --bogus")


def current_tag():
    with open(os.path.join(ROOT, ".version"), encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("tag="):
                return line[len("tag="):].strip()
    raise AssertionError(".version has no tag= line")


def restamp(value, tag):
    """Replace the pinned revision's version with the current one, at any depth."""
    if isinstance(value, str):
        return value.replace(be.PINNED_VERSION, tag)
    if isinstance(value, list):
        return [restamp(item, tag) for item in value]
    if isinstance(value, dict):
        return {key: restamp(item, tag) for key, item in value.items()}
    return value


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
        for key in USAGE_STDOUT_KEYS:
            with self.subTest(scenario=key):
                base = dict(self.expected[key])
                now = dict(self.actual[key])
                base_stdout = base.pop("stdout")
                now_stdout = now.pop("stdout")
                self.assertTrue(
                    is_subsequence(base_stdout.split("\n"), now_stdout.split("\n")),
                    "install.sh usage lost or reordered a baseline line (%s).\n"
                    "baseline:\n%s\ncurrent:\n%s\n%s"
                    % (key, base_stdout, now_stdout, GUIDANCE),
                )
                # Exit code, stderr and anything else captured stay exact.
                self.assertEqual(now, base, "%s changed. %s" % (key, GUIDANCE))

    def test_exact_scenarios(self):
        tag = current_tag()
        for key in sorted(self.expected):
            if key in USAGE_STDOUT_KEYS:
                continue
            with self.subTest(scenario=key):
                self.assertEqual(
                    self.actual[key],
                    restamp(self.expected[key], tag),
                    "%s changed. %s" % (key, GUIDANCE),
                )

    def test_restamp_only_touches_the_release_tag(self):
        sample = {"stdout": "ai-rules %s\nline" % be.PINNED_VERSION, "exit_code": 0, "created": [{"path": "a"}]}
        self.assertEqual(
            restamp(sample, "v9.9.9"),
            {"stdout": "ai-rules v9.9.9\nline", "exit_code": 0, "created": [{"path": "a"}]},
        )
        self.assertEqual(restamp(sample, be.PINNED_VERSION), sample)


if __name__ == "__main__":
    unittest.main()
