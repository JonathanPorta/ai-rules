"""Executable proof of the contributor guide (CONTRIBUTING.md, "Add a Rule").

The guide's walkthrough adds a sample rule, ``rules.example-rule``, to a
disposable copy of the package. This module runs that walkthrough:

* The shell blocks in CONTRIBUTING.md whose fence is tagged ``guide-*`` are
  executed as written, with ``SANDBOX`` and ``REPO`` set in the environment.
* The catalog entry, the rule file and the ``AGENTS.md`` line are read from the
  tagged fenced blocks in the guide and applied to the copy, so the guide and
  the test cannot disagree about them.
* ``guide-expect-NAME`` blocks must appear in the output of block ``guide-NAME``.

The test then checks, against the copy only, that the one catalog entry reached
the schema, the ``init`` prompts, ``--print-config``/``--set``, ``--help``, the
rendered output (on and off), the docs and the pinned inventory tests, that
removing it restores the shipped schema, default render and docs byte for byte,
and that the shipped tree was never modified and never gains an
``example-rule`` of its own.

Stdlib only. Takes about 20 seconds: a dozen generator processes, two docs builds and two
runs of the static suite.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from tests.generator import render_support as rs

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "CONTRIBUTING.md"
README = ROOT / "README.md"
THIS_FILE = "tests/generator/test_contributor_guide.py"
MAY_MENTION_THE_EXAMPLE = {"CONTRIBUTING.md", "README.md", THIS_FILE}
RULE_ID = "example-rule"
RULE_KEY = "rules.example-rule"
RULE_FILE = "rules/14-example-rule.md"
FENCE_ANY = re.compile(r"^```.*?^```$", re.S | re.M)
FENCE = re.compile(r"^```(\w+) (guide-[\w-]+)\n(.*?)^```$", re.S | re.M)
DIGESTED = ("generator/catalog.json", "AGENTS.md", "schemas/ai-rules.v1.schema.json")
TOPICS = (
    "Naming", "Numbering", "Source", "Applicability", "Default", "Dependencies", "Conflicts",
    "Rendering and Conditional Markers", "Tests", "Docs", "Compatibility", "Deprecation", "Migration",
    "Recover From Drift", "Contributor Drift", "Consumer Drift",
)

# Hook for mutation checks: called with the copy's package directory right after
# the guide's copy step. The default does nothing.
AFTER_COPY = lambda package: None  # noqa: E731


def guide_blocks() -> Dict[str, str]:
    return {tag: body for _lang, tag, body in FENCE.findall(GUIDE.read_text(encoding="utf-8"))}


def digest(root: Path, rel: str) -> str:
    return hashlib.sha256((root / rel).read_bytes()).hexdigest()


def tracked_and_untracked(root: Path) -> List[str]:
    """Files git would show (tracked, or untracked and not ignored); a walk if git is unavailable."""
    probe = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "-c", "-o", "--exclude-standard"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if probe.returncode == 0 and probe.stdout:
        return sorted(p for p in probe.stdout.decode("utf-8").split("\0") if p)
    found = []
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = [d for d in dirnames if d not in (".git", "_site", "__pycache__")]
        found.extend(os.path.relpath(os.path.join(dirpath, n), str(root)) for n in filenames)
    return sorted(found)


WIZARD_DRIVER = r'''
import io, json, os, re, sys
from pathlib import Path
from ai_rules_generator import cli
from ai_rules_generator.catalog import load_catalog
from ai_rules_generator.wizard import run_wizard

root = Path(os.environ["AI_RULES_PACKAGE_ROOT"])
consumer = sys.argv[1]
catalog = load_catalog(root)
HEAD = re.compile(r"^(\S+)   \(current: ")


def reply(prompt, seen):
    if prompt.startswith("Accept all"):
        return "n"
    if prompt.startswith("Change individual rules"):
        return "y"
    keys = [m.group(1) for m in map(HEAD.match, seen.splitlines()) if m]
    return "y" if keys and keys[-1] == "rules.example-rule" else ""


out = io.StringIO()
edits = run_wizard(catalog, file_flat={}, cli_flat={}, input_fn=lambda p: reply(p, out.getvalue()), output=out)
transcript = out.getvalue()


class Stdin:
    def __init__(self, sink):
        self.sink = sink
        self.last = ""

    def readline(self):
        text = self.sink.getvalue()
        prompt = text.splitlines()[-1] if text and not text.endswith("\n") else ""
        return reply(prompt, text) + "\n"


sink, err = io.StringIO(), io.StringIO()
code = cli.main(["init", "--project-root", consumer, "--dry-run"], stdin=Stdin(sink), stdout=sink, stderr=err,
                package_root=root, is_tty=True)
print(json.dumps({"edits": edits, "transcript": transcript, "init_code": code, "init_out": sink.getvalue(),
                  "init_err": err.getvalue()}))
'''


class Result:
    def __init__(self, code: int, text: str) -> None:
        self.code = code
        self.text = text


class ContributorGuideTests(unittest.TestCase):
    """One walkthrough in setUpClass; one test per surface so a failure names the surface."""

    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.blocks = guide_blocks()
        cls.before = {rel: digest(ROOT, rel) for rel in DIGESTED}
        cls.shipped_files = tracked_and_untracked(ROOT)
        cls.tmp = Path(tempfile.mkdtemp(prefix="ai-rules-guide-"))
        cls.addClassCleanup(shutil.rmtree, str(cls.tmp), True)
        cls.sandbox = cls.tmp / "sandbox"
        cls.sandbox.mkdir()
        cls.package = cls.sandbox / "package"
        cls.consumer = cls.sandbox / "consumer"
        cls.env = dict(os.environ, SANDBOX=str(cls.sandbox), REPO=str(ROOT))
        for name in ("AI_RULES_PACKAGE_ROOT", "PYTHONPATH"):
            cls.env.pop(name, None)
        cls.results: Dict[str, Result] = {}
        cls.internal_errors: List[str] = []
        cls.same: Dict[str, bool] = {}
        cls.extra: Dict[str, Result] = {}

        cls.run_block("guide-copy")
        AFTER_COPY(cls.package)
        cls.run_block("guide-start")
        cls.apply_the_three_pieces()
        for tag in ("guide-stale-schema", "guide-schema", "guide-init", "guide-cli", "guide-render-on",
                    "guide-render-off", "guide-docs"):
            cls.run_block(tag)
        cls.schema_with_example = json.loads(
            (cls.package / "schemas/ai-rules.v1.schema.json").read_text(encoding="utf-8"))
        cls.results["set-false"] = cls.gen("generate", "--project-root", str(cls.consumer), "--set",
                                           RULE_KEY + "=false", "--print-config")
        cls.run_wizard_driver()
        cls.run_static_suite("with-example")
        cls.run_list_placement_probe()
        cls.run_block("guide-remove")
        cls.run_block("guide-docs-stale")
        cls.run_block("guide-verify")
        cls.guard("compare after removal", cls.compare_after_removal)
        cls.guard("reproduce drift", cls.reproduce_drift)

    # ------------------------------------------------------------------ steps

    @classmethod
    def sh(cls, command: str, cwd: Optional[Path] = None) -> Result:
        done = subprocess.run(["bash", "-euo", "pipefail", "-c", command], cwd=str(cwd or ROOT), env=cls.env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
        return Result(done.returncode, done.stdout.decode("utf-8", "replace"))

    @classmethod
    def guard(cls, name: str, step) -> None:
        """Run an in-process step; record a failure instead of aborting the whole walkthrough."""
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - reported by test_the_walkthrough_needed_no_internal_recovery
            cls.internal_errors.append("%s: %s: %s" % (name, type(exc).__name__, exc))

    @classmethod
    def run_block(cls, tag: str) -> None:
        cls.results[tag] = cls.sh(cls.blocks[tag]) if tag in cls.blocks else Result(-1, "missing guide block " + tag)

    @classmethod
    def gen(cls, *args: str) -> Result:
        quoted = " ".join(shlex.quote(a) for a in args)
        return cls.sh('cd "$SANDBOX/package" && generator/run.sh ' + quoted)

    @classmethod
    def apply_the_three_pieces(cls) -> None:
        """Do what the guide says in step 3, from the guide's own blocks."""
        entry = json.loads(cls.blocks["guide-catalog-entry"])
        path = cls.package / "generator" / "catalog.json"
        catalog = json.loads(path.read_text(encoding="utf-8"))
        ids = [r["id"] for r in catalog["rules"]]
        catalog["rules"].insert(ids.index("human-copyable-outputs") + 1, entry)
        path.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
        (cls.package / entry["source"]).write_text(cls.blocks["guide-rule-file"], encoding="utf-8")
        agents = cls.package / "AGENTS.md"
        lines = agents.read_text(encoding="utf-8").split("\n")
        anchor = next(i for i, line in enumerate(lines) if "rules/11-styleguide-overlays.md" in line)
        lines.insert(anchor + 1, cls.blocks["guide-agents-line"].rstrip("\n"))
        agents.write_text("\n".join(lines), encoding="utf-8")

    @classmethod
    def run_wizard_driver(cls) -> None:
        wizard_consumer = cls.sandbox / "wizard-consumer"
        wizard_consumer.mkdir()
        subprocess.run(["git", "init", "-q", str(wizard_consumer)], check=True)
        cls.results["wizard"] = cls.gen("--python", "-c", WIZARD_DRIVER, str(wizard_consumer))

    @classmethod
    def run_static_suite(cls, label: str) -> None:
        result = cls.gen("--python", "-m", "unittest", "discover", "-s", "tests/generator/static", "-t", ".",
                         "-p", "test_*.py")
        cls.extra["static-" + label] = result

    @classmethod
    def run_list_placement_probe(cls) -> None:
        """The example line under Enabled while its default is false must stop generate."""
        agents = cls.package / "AGENTS.md"
        original = agents.read_text(encoding="utf-8")
        line = cls.blocks["guide-agents-line"].rstrip("\n")
        moved = original.replace(line + "\n", "").replace("**Enabled:**\n", "**Enabled:**\n" + line + "\n")
        try:
            agents.write_text(moved, encoding="utf-8")
            probe = cls.sandbox / "placement-consumer"
            probe.mkdir()
            subprocess.run(["git", "init", "-q", str(probe)], check=True)
            cls.extra["placement-check"] = cls.gen("--python", "-m", "ai_rules_generator.dev", "check")
            cls.extra["placement-generate"] = cls.gen("generate", "--project-root", str(probe), "--dry-run")
        finally:
            agents.write_text(original, encoding="utf-8")

    @classmethod
    def compare_after_removal(cls) -> None:
        from ai_rules_generator import docs
        from ai_rules_generator.catalog import load_catalog
        from ai_rules_generator.render import render
        from ai_rules_generator.schema import render_schema

        shipped, copy = load_catalog(ROOT), load_catalog(cls.package)
        cls.same = {
            "schema file": (cls.package / "schemas/ai-rules.v1.schema.json").read_bytes()
            == (ROOT / "schemas/ai-rules.v1.schema.json").read_bytes(),
            "schema rendered": render_schema(copy) == render_schema(shipped),
            "default config": copy.default_config() == shipped.default_config(),
            "default render": rs.snapshot(render(copy, cls.package, copy.default_config()))
            == rs.snapshot(render(shipped, ROOT, shipped.default_config())),
            "docs in memory": docs.site_files(copy, cls.package) == docs.site_files(shipped, ROOT),
            "docs built in the copy": docs.read_site(cls.package / "_site") == docs.site_files(shipped, ROOT),
            "catalog bytes": digest(cls.package, "generator/catalog.json") == cls.before["generator/catalog.json"],
            "AGENTS.md bytes": digest(cls.package, "AGENTS.md") == cls.before["AGENTS.md"],
        }

    @classmethod
    def reproduce_drift(cls) -> None:
        """Reproduce the contributor drift messages quoted in the guide, in the copy."""
        stray = cls.package / "rules" / "15-stray.md"
        stray.write_text("# Stray\n", encoding="utf-8")
        try:
            cls.extra["unregistered"] = cls.gen("--python", "-m", "ai_rules_generator.dev", "check")
        finally:
            stray.unlink()
        target = cls.package / "rules" / "12-human-copyable-outputs.md"
        original = target.read_bytes()
        try:
            target.write_bytes(original + b"extra line\n")
            cls.extra["golden"] = cls.gen("--python", "-m", "unittest",
                                          "tests.generator.test_render.GoldenTreeTests.test_default_golden")
        finally:
            target.write_bytes(original)

    # ------------------------------------------------------------------ helpers

    def out(self, tag: str) -> str:
        return self.results[tag].text

    def assert_block_ok(self, tag: str) -> None:
        result = self.results[tag]
        self.assertEqual(result.code, 0, "guide block %s exited %d:\n%s" % (tag, result.code, result.text))

    def assert_expected(self, name: str) -> None:
        """Every line of guide-expect-NAME appears in the output of guide-NAME."""
        expected = self.blocks.get("guide-expect-" + name)
        self.assertIsNotNone(expected, "the guide has no guide-expect-%s block" % name)
        actual = self.out("guide-" + name)
        for line in expected.splitlines():
            if line.strip():
                self.assertIn(line, actual, "the guide quotes a line that guide-%s does not print" % name)

    def rules_schema(self) -> dict:
        return self.schema_with_example["properties"]["rules"]["properties"]

    # -------------------------------------------------------------------- guide

    def test_guide_has_every_block_and_topic(self) -> None:
        text = GUIDE.read_text(encoding="utf-8")
        for tag in ("guide-copy", "guide-start", "guide-catalog-entry", "guide-rule-file", "guide-agents-line",
                    "guide-stale-schema", "guide-schema", "guide-init", "guide-cli", "guide-render-on",
                    "guide-render-off", "guide-docs", "guide-remove", "guide-docs-stale", "guide-verify"):
            self.assertIn(tag, self.blocks, tag)
        for topic in TOPICS:
            self.assertRegex(text, r"(?m)^#{2,3} %s$" % re.escape(topic))
        for command in ("make setup", "make check", "make test", "make install-test", "make docs",
                        "regen_rendered.py", "schema --write", "docs --check", "AI_RULES_PACKAGE_ROOT",
                        "generate --check", "generate --dry-run"):
            self.assertIn(command, text, command)

    def test_every_guide_block_exits_zero(self) -> None:
        for tag in ("guide-copy", "guide-start", "guide-stale-schema", "guide-schema", "guide-init", "guide-cli",
                    "guide-render-on", "guide-render-off", "guide-docs", "guide-remove", "guide-docs-stale",
                    "guide-verify"):
            self.assert_block_ok(tag)

    def test_the_walkthrough_needed_no_internal_recovery(self) -> None:
        self.assertEqual(self.internal_errors, [])

    def test_the_copy_is_a_separate_package_with_its_own_catalog(self) -> None:
        self.assertTrue((self.package / "generator" / "catalog.json").is_file())
        self.assertNotEqual(self.package.resolve(), ROOT.resolve())
        self.assertTrue((self.consumer / ".git").exists())

    def test_starting_point_is_clean(self) -> None:
        self.assert_block_ok("guide-start")
        self.assert_expected("start")

    # ------------------------------------------------------------------ surfaces

    def test_schema_gets_the_rule_through_the_catalog(self) -> None:
        self.assert_expected("stale-schema")
        self.assert_expected("schema")
        prop = self.rules_schema().get(RULE_ID)
        self.assertIsNotNone(prop, "the regenerated schema has no %s property" % RULE_ID)
        self.assertEqual(prop["type"], "boolean")
        self.assertIs(prop["default"], False)
        self.assertIn("Rehearsal rule", prop["description"])

    def test_wizard_prompts_for_the_rule(self) -> None:
        result = self.results["wizard"]
        self.assertEqual(result.code, 0, result.text)
        data = json.loads(result.text.strip().splitlines()[-1])
        self.assertIn("%s   (current: false)" % RULE_KEY, data["transcript"], "init has no prompt for the rule")
        self.assertIn("Rehearsal rule used by the contributor guide. Off by default.", data["transcript"])
        self.assertIn("Applies: Loads only when selected, for a rehearsal of the contributor guide.", data["transcript"])
        self.assertIn("yes: Select example-rule.", data["transcript"])
        self.assertEqual(data["edits"], {RULE_KEY: True})
        self.assertEqual(data["init_code"], 0, data["init_err"])
        self.assertIn("+  example-rule: true", data["init_out"])
        self.assertIn("%s   (current: false)" % RULE_KEY, data["init_out"])

    def test_init_yes_accepts_the_key(self) -> None:
        self.assert_expected("init")

    def test_print_config_and_set_accept_the_rule(self) -> None:
        text = self.out("guide-cli")
        self.assertIn('"example-rule": false', text)
        self.assertIn('"rules.example-rule": "default"', text)
        self.assertIn('"example-rule": true', text)
        self.assertIn('"rules.example-rule": "cli"', text)

    def test_set_to_the_default_is_also_accepted_and_reflected(self) -> None:
        result = self.results["set-false"]
        self.assertEqual(result.code, 0, result.text)
        data = json.loads(result.text)
        self.assertIs(data["config"]["rules"][RULE_ID], False)
        self.assertEqual(data["sources"][RULE_KEY], "cli")

    def test_settings_reference_in_help_lists_the_rule(self) -> None:
        text = self.out("guide-cli")
        self.assertIn("rules.example-rule  [boolean]", text)
        self.assertIn("Rehearsal rule used by the contributor guide. Off by default.", text)
        self.assertIn("default: false", text)
        self.assertIn("spell:   --set rules.example-rule=true", text)

    def test_rendering_includes_the_rule_when_enabled(self) -> None:
        text = self.out("guide-render-on")
        self.assertIn(".ai-rules-generated/rules/14-example-rule.md", text)
        self.assertIn("AGENTS.md:", text)
        for needle in ("[Example Rule](rules/14-example-rule.md)", "[Example Rule](../rules/14-example-rule.md)",
                       '"rules/14-example-rule.md"', '"path": ".ai-rules-generated/rules/14-example-rule.md"'):
            self.assertIn(needle, text, "enabled render does not list the rule as %s" % needle)

    def test_rendering_omits_the_rule_when_disabled(self) -> None:
        self.assert_block_ok("guide-render-off")
        self.assert_expected("render-off")
        self.assertFalse((self.consumer / ".ai-rules-generated/rules/14-example-rule.md").exists())

    def test_docs_have_a_section_and_an_anchor(self) -> None:
        self.assert_block_ok("guide-docs")
        self.assert_expected("docs")
        self.assertIn("docs check: OK", self.out("guide-docs"))

    def test_the_agents_list_line_must_match_the_default(self) -> None:
        self.assertEqual(self.extra["placement-check"].code, 0, "dev check is expected to pass either way")
        placed = self.extra["placement-generate"]
        self.assertEqual(placed.code, 3, placed.text)
        self.assertIn("the legacy Optional Rules selection", placed.text)
        self.assertIn("example-rule: the legacy Optional Rules list in AGENTS.md has it enabled, but the config "
                      "(default) would make it off.", placed.text)
        guide = GUIDE.read_text(encoding="utf-8")
        self.assertIn("example-rule: the legacy Optional Rules list in AGENTS.md has it enabled, but the config "
                      "(default) would make it off.", guide)

    def test_the_example_trips_the_pins_on_the_shipped_inventory(self) -> None:
        text = self.extra["static-with-example"].text
        failed = set(re.findall(r"^FAIL: (\w+) ", text, re.M))
        self.assertIn("test_rule_inventory", failed, "the pinned inventory must notice the extra rule")
        self.assertIn("test_default_config_is_the_independent_literal", failed)
        self.assertEqual(len(failed), 6, text[-1500:])
        guide = GUIDE.read_text(encoding="utf-8")
        for name in failed:
            self.assertIn("`%s`" % name, guide, "the guide does not list the pinned test %s" % name)
        self.assertNotIn("ERROR:", text)

    # ------------------------------------------------------------------ removal

    def test_removal_leaves_the_copy_identical_to_the_checkout(self) -> None:
        self.assert_block_ok("guide-remove")
        self.assert_block_ok("guide-verify")
        self.assert_expected("verify")
        self.assertFalse((self.package / RULE_FILE).exists())

    def test_after_removal_the_schema_default_render_and_docs_are_byte_identical(self) -> None:
        self.assertTrue(self.same, "the comparison did not run")
        for name, same in self.same.items():
            self.assertTrue(same, "after removing the example, %s differs from the shipped tree" % name)

    def test_after_removal_the_pinned_defaults_pass_again(self) -> None:
        self.assertIn("make check: OK", self.out("guide-verify"))

    def test_a_stale_built_site_is_reported_and_rebuilding_fixes_it(self) -> None:
        self.assert_block_ok("guide-docs-stale")
        self.assert_expected("docs-stale")
        self.assertIn("docs check: OK", self.out("guide-verify"))

    # -------------------------------------------------------------------- drift

    def test_contributor_drift_messages_in_the_guide_are_real(self) -> None:
        guide = GUIDE.read_text(encoding="utf-8")
        unregistered = self.extra["unregistered"]
        self.assertEqual(unregistered.code, 1)
        self.assertIn("catalog check: unregistered source rules/15-stray.md: register it in generator/catalog.json",
                      unregistered.text)
        self.assertIn("catalog check: unregistered source rules/15-stray.md: register it in generator/catalog.json",
                      guide)
        golden = self.extra["golden"]
        self.assertNotEqual(golden.code, 0)
        self.assertIn("default golden tree differs:", golden.text)
        hint = ("If the change is intended, run `generator/run.sh --python tests/generator/regen_rendered.py`, "
                "review the diff of tests/generator/fixtures/rendered/ and commit it; otherwise revert.")
        self.assertIn(hint, golden.text)
        self.assertIn(hint, guide)
        self.assertIn("catalog check: stale schema: schemas/ai-rules.v1.schema.json does not match "
                      "generator/catalog.json; run: python -m ai_rules_generator.dev schema --write", guide)

    # ------------------------------------------------------------------- shipped

    def test_the_shipped_tree_was_never_modified(self) -> None:
        after = {rel: digest(ROOT, rel) for rel in DIGESTED}
        self.assertEqual(after, self.before)
        self.assertFalse((ROOT / RULE_FILE).exists())

    def test_the_shipped_tree_has_no_example_rule_outside_the_guide(self) -> None:
        offenders = []
        for rel in self.shipped_files:
            if rel in MAY_MENTION_THE_EXAMPLE:
                continue
            path = ROOT / rel
            if not path.is_file() or path.is_symlink():
                continue
            data = path.read_bytes()
            if b"example-rule" in data or b"14-example" in data:
                offenders.append(rel)
        self.assertEqual(offenders, [], "the shipped tree must not register or mention the example rule")
        catalog = json.loads((ROOT / "generator/catalog.json").read_text(encoding="utf-8"))
        self.assertNotIn(RULE_ID, [r["id"] for r in catalog["rules"]])

    def test_the_readme_leads_new_users_to_the_generator_and_the_guide(self) -> None:
        text = README.read_text(encoding="utf-8")
        for needle in (".ai-rules/install.sh init", ".ai-rules/install.sh init --yes",
                       ".ai-rules/install.sh generate", ".ai-rules/install.sh generate --check",
                       ".ai-rules/install.sh generate --dry-run", "ai-rules.yaml", ".ai-rules-generated/",
                       "setup.sh", "(CONTRIBUTING.md)",
                       "https://jonathanporta.github.io/ai-rules/",
                       "https://jonathanporta.github.io/ai-rules/schemas/ai-rules.v1.schema.json"):
            self.assertIn(needle, text, needle)
        for link in re.findall(r"\]\(([^)#:]+\.md)\)", text):
            self.assertTrue((ROOT / link).is_file(), "README links to a missing file: " + link)
        prose = FENCE_ANY.sub("", GUIDE.read_text(encoding="utf-8"))
        for link in re.findall(r"\]\(([^)#:]+\.md)\)", prose):
            self.assertTrue((ROOT / link).is_file(), "CONTRIBUTING.md links to a missing file: " + link)


if __name__ == "__main__":
    unittest.main()
