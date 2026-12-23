"""Compatibility baseline: shipping defaults must match the pinned revision.

The fixtures in tests/generator/fixtures/baseline/ were captured from the
pinned revision (see provenance.json) by tests/generator/capture_baseline.py,
independently of the generator catalog. These tests re-extract the same facts
from the current checkout and compare.
"""

from __future__ import annotations

import difflib
import json
import os
import subprocess
import unittest

from tests.generator import baseline_extract as be
from tests.generator import capture_baseline as cb

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
FIXTURES = os.path.join(ROOT, "tests", "generator", "fixtures", "baseline")
GUIDANCE = (
    "If this change to shipping defaults is intentional and approved, update "
    "the fixture and record the reason; otherwise revert."
)


def load_fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return handle.read()


class BaselineTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.current = be.extract_all(ROOT)

    def check_fixture(self, name):
        expected = load_fixture(name)
        actual = be.dumps(self.current[name])
        if expected == actual:
            return
        diff = list(
            difflib.unified_diff(
                expected.splitlines(),
                actual.splitlines(),
                "fixtures/baseline/" + name,
                "current checkout",
                n=1,
                lineterm="",
            )
        )
        shown = "\n".join(diff[:60])
        if len(diff) > 60:
            shown += "\n... (%d more diff lines)" % (len(diff) - 60)
        self.fail(
            "baseline fixture %s does not match the current checkout:\n%s\n\n%s"
            % (name, shown, GUIDANCE)
        )

    def test_rules(self):
        self.check_fixture("rules.json")

    def test_reviewer_entry(self):
        self.check_fixture("reviewer-entry.json")

    def test_roles(self):
        self.check_fixture("roles.json")

    def test_skills(self):
        self.check_fixture("skills.json")

    def test_platforms(self):
        self.check_fixture("platforms.json")

    def test_agents_md(self):
        self.check_fixture("agents-md.json")

    def test_provenance_pins_release(self):
        data = json.loads(load_fixture("provenance.json"))
        self.assertEqual(data, {"revision": be.PINNED_REVISION, "tag": be.PINNED_TAG})

    def test_pinned_tag_resolves_to_the_pinned_revision(self):
        """A tag is recorded only when it names the pinned commit."""
        if be.PINNED_TAG is None:
            return  # the pin is a commit no release tag names yet
        shown = subprocess.run(
            ["git", "-C", ROOT, "rev-parse", "--verify", "--quiet",
             "refs/tags/%s^{commit}" % be.PINNED_TAG],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        if shown.returncode != 0:
            self.skipTest("tag %s is not in this clone" % be.PINNED_TAG)
        self.assertEqual(
            shown.stdout.decode("ascii").strip(), be.PINNED_REVISION,
            "PINNED_TAG must resolve to PINNED_REVISION",
        )

    def test_pinned_version_is_the_pinned_revisions_own(self):
        shown = subprocess.run(
            ["git", "-C", ROOT, "show", "%s:.version" % be.PINNED_REVISION],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        if shown.returncode != 0:
            self.skipTest("pinned commit %s is not in this clone" % be.PINNED_REVISION[:12])
        self.assertIn("tag=%s\n" % be.PINNED_VERSION, shown.stdout.decode("utf-8"))

    def test_expected_rule_count(self):
        self.assertEqual(json.loads(load_fixture("rules.json"))["rule_count"], 23)

    def test_fixture_set_is_complete(self):
        names = set(os.listdir(FIXTURES))
        self.assertEqual(names, set(be.STATIC_FIXTURES) | {be.CLI_FIXTURE})

    def test_fixtures_reproduce_from_pinned_revision(self):
        revision = be.PINNED_REVISION
        probe = subprocess.run(
            ["git", "-C", ROOT, "cat-file", "-e", revision + "^{commit}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if probe.returncode != 0:
            self.skipTest(
                "pinned commit %s is not in this clone (shallow or fresh "
                "clone); fixtures are checked against the current tree only"
                % revision[:12]
            )
        fresh = cb.capture(revision, ROOT)
        for name in sorted(fresh):
            self.assertEqual(
                fresh[name],
                load_fixture(name),
                "%s is not byte-identical to a fresh capture of %s. "
                "Re-run tests/generator/capture_baseline.py --revision %s"
                % (name, revision[:12], revision),
            )


if __name__ == "__main__":
    unittest.main()
