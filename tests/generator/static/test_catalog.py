"""Catalog contract: the shipped catalog is valid and every defect class is caught."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_rules_generator.catalog import (
    Catalog,
    CatalogError,
    ID_PATTERN,
    load_catalog,
    validate_catalog,
)

ROOT = Path(__file__).resolve().parents[3]

INVARIANTS = [
    "project-planning", "workflow-overview", "prd", "task-generation", "validation-first",
    "task-execution", "session-state", "command-surface", "git-and-publication-boundaries",
    "phase-gate-audits",
]
SELECTABLE = [
    "tdd-enforcement", "branch-pr-commit-conventions", "styleguide-overlays", "human-copyable-outputs",
    "design-principles", "ux-brief-and-intent", "information-architecture",
    "user-journeys-and-state-inventory", "trust-feedback-and-confirmation",
    "visual-system-and-hierarchy", "screen-review-and-critique", "accessibility-and-legibility",
    "design-memory-and-consistency",
]
EXPECTED_DEFAULTS = {
    "version": 1,
    "workflows": {"shared-local": "standard", "remote-github": "standard"},
    "domains": {"design": True},
    "rules": {
        "tdd-enforcement": False,
        "branch-pr-commit-conventions": True,
        "styleguide-overlays": False,
        "human-copyable-outputs": True,
        "design-principles": True,
        "ux-brief-and-intent": True,
        "information-architecture": True,
        "user-journeys-and-state-inventory": True,
        "trust-feedback-and-confirmation": True,
        "visual-system-and-hierarchy": True,
        "screen-review-and-critique": True,
        "accessibility-and-legibility": True,
        "design-memory-and-consistency": True,
    },
    "platforms": ["claude", "copilot"],
    "skills": True,
    "agents": {"implementer-cloud": True},
}


def _doc(**extra):
    base = dict(
        help="Plain help.", example="x: 1", applicability="Always.", deprecated=None,
    )
    base.update(extra)
    return base


def synthetic_catalog():
    return {
        "catalog_version": 1,
        "config_version": 1,
        "config_order": ["version", "domains", "rules", "platforms"],
        "rules": [
            _doc(id="core-one", number="00", source="rules/00-core-one.md", section="required", group="core",
                 selectable=False, invariant_reason="Needed.", requires=[], conflicts=[],
                 outputs=["rules/00-core-one.md"]),
            _doc(id="opt-two", number="01", source="rules/01-opt-two.md", section="optional", group="optional",
                 selectable=True, default=True, requires=["core-one"], conflicts=[],
                 outputs=["rules/01-opt-two.md"], cli="--set rules.opt-two=false"),
            _doc(id="des-three", number="30", source="rules/design/30-des-three.md", section="domain",
                 group="design", selectable=True, default={"inherit": "domains.design"}, requires=[],
                 conflicts=[], outputs=["rules/design/30-des-three.md"], cli="--set rules.des-three=false"),
        ],
        "settings": [
            _doc(key="version", type="integer", values=[1], default=1, required_in_file=True,
                 effect={"1": "Selects v1."}, cli="--set version=1", requires=[], conflicts=[]),
            _doc(key="domains.design", type="boolean", values=[True, False], default=True,
                 required_in_file=False, effect={"true": "On.", "false": "Off."},
                 cli="--set domains.design=false", requires=[], conflicts=[]),
            _doc(key="platforms", type="list", values=["x", "y"], default=["x"], required_in_file=False,
                 effect={"x": "X.", "y": "Y."}, cli="--set 'platforms=[\"x\",\"y\"]'", requires=[],
                 conflicts=[]),
        ],
        "assets": {
            "agents": [{"id": "role-a", "sources": ["agents/a.md"], "help": "Role.",
                        "depends_on": {"rules": ["core-one"], "settings": {}}}],
            "skills": [{"id": "skill-s", "sources": ["skills/s/"], "help": "Skill.",
                        "depends_on": {"rules": [], "settings": {}}}],
            "templates": [{"id": "template-t", "sources": ["templates/t.md"], "help": "Template.",
                           "depends_on": {"rules": [], "settings": {}}}],
            "platforms": [{"id": "platform-x", "name": "x", "destination": "X.md",
                           "legacy_template": "templates/platform-stubs/x.md", "help": "X.",
                           "skills": {"mode": "reference", "target_dir": None}, "native_agents": []},
                          {"id": "platform-y", "name": "y", "destination": "Y.md",
                           "legacy_template": "templates/platform-stubs/y.md", "help": "Y.",
                           "skills": {"mode": "reference", "target_dir": None}, "native_agents": []}],
        },
    }


SYNTHETIC_FILES = [
    "rules/00-core-one.md", "rules/01-opt-two.md", "rules/design/30-des-three.md", "agents/a.md",
    "skills/s/SKILL.md", "templates/t.md", "templates/platform-stubs/x.md",
    "templates/platform-stubs/y.md",
]


def write_package(root: Path, raw=None, files=None):
    for rel in SYNTHETIC_FILES if files is None else files:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# placeholder\n", encoding="utf-8")
    (root / "generator").mkdir(exist_ok=True)
    (root / "generator" / "catalog.json").write_text(json.dumps(raw or synthetic_catalog()), encoding="utf-8")


class ShippedCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog(ROOT)

    def test_validates_with_zero_problems(self):
        self.assertEqual(validate_catalog(self.catalog, ROOT), [])

    def test_rule_inventory(self):
        ids = [r.id for r in self.catalog.rules]
        self.assertEqual(len(ids), 23)
        self.assertEqual(ids, INVARIANTS + SELECTABLE[:4] + SELECTABLE[4:])
        for rule_id in ids:
            self.assertRegex(rule_id, ID_PATTERN.pattern)
        self.assertEqual([r.id for r in self.catalog.rules if not r.selectable], INVARIANTS)
        self.assertEqual([r.id for r in self.catalog.selectable_rules()], SELECTABLE)
        for r in self.catalog.rules:
            if not r.selectable:
                self.assertTrue(r.invariant_reason.strip(), r.id)

    def test_loading_order_matches_documentation(self):
        numbers = [r.number for r in self.catalog.rules]
        self.assertEqual(
            numbers,
            ["00", "01", "02", "03", "04", "05", "06", "07", "09", "13", "08", "10", "11", "12",
             "30", "31", "32", "33", "34", "35", "36", "37", "38"],
        )

    def test_default_config_is_the_independent_literal(self):
        self.assertEqual(self.catalog.default_config(), EXPECTED_DEFAULTS)
        self.assertEqual(list(self.catalog.default_config()), list(EXPECTED_DEFAULTS))

    def test_issue_named_ids(self):
        r = self.catalog.rule_by_id("human-copyable-outputs")
        self.assertEqual(r.source, "rules/12-human-copyable-outputs.md")
        self.assertEqual(r.cli, "--set rules.human-copyable-outputs=false")

    def test_config_keys_and_key_info_are_uniform(self):
        keys = self.catalog.config_keys()
        self.assertEqual(len(keys), 7 + 13)
        self.assertEqual(len(set(keys)), len(keys))
        for key in keys:
            info = self.catalog.key_info(key)
            self.assertTrue(info.help.strip(), key)
            self.assertTrue(info.example.strip(), key)
            self.assertTrue(info.cli.startswith("--set "), key)
            self.assertTrue(info.applicability.strip(), key)
        with self.assertRaises(KeyError):
            self.catalog.key_info("rules.prd")  # invariant: not a config key

    def test_workflow_help_states_publication_authority(self):
        for key in ("workflows.shared-local", "workflows.remote-github"):
            self.assertIn("Rule 09", self.catalog.key_info(key).help)

    def test_every_source_file_is_registered_exactly_once(self):
        # validate_catalog covers this; the explicit assertion documents the contract.
        problems = [p for p in validate_catalog(self.catalog, ROOT) if "registered" in p]
        self.assertEqual(problems, [])

    def test_duplicate_json_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "generator").mkdir()
            (root / "generator" / "catalog.json").write_text('{"rules": [], "rules": []}', encoding="utf-8")
            with self.assertRaises(CatalogError):
                load_catalog(root)


class MutationTests(unittest.TestCase):
    """One synthetic package per defect class; the problem must name the culprit."""

    def validate(self, mutate=None, extra_files=(), remove_files=(), pre=None):
        raw = synthetic_catalog()
        if pre:
            pre(raw)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_package(root, raw)
            for rel in extra_files:
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x\n", encoding="utf-8")
            for rel in remove_files:
                (root / rel).unlink()
            if mutate:
                mutate(raw)
                (root / "generator" / "catalog.json").write_text(json.dumps(raw), encoding="utf-8")
            return validate_catalog(Catalog.from_dict(raw), root)

    def assertProblem(self, problems, *needles):
        text = "\n".join(problems)
        self.assertTrue(problems, "expected a problem, got none")
        for n in needles:
            self.assertIn(n, text)

    def test_baseline_is_clean(self):
        self.assertEqual(self.validate(), [])

    # (a) unregistered source
    def test_a_unregistered_rule_file(self):
        self.assertProblem(self.validate(extra_files=["rules/99-unregistered.md"]), "rules/99-unregistered.md")

    def test_a_unregistered_in_each_scanned_tree(self):
        for rel in ("agents/b.md", "skills/other/SKILL.md", "templates/u.md",
                    ".github/agents/z.md"):
            self.assertProblem(self.validate(extra_files=[rel]), rel)

    def test_a_double_registration(self):
        def m(raw):
            raw["assets"]["templates"][0]["sources"].append("agents/a.md")
        self.assertProblem(self.validate(m), "agents/a.md", "more than once")

    # (b) duplicates
    def test_b_duplicate_rule_id(self):
        def m(raw):
            raw["rules"][1]["id"] = "core-one"
        self.assertProblem(self.validate(m), "duplicate rule id 'core-one'")

    def test_b_id_collision_after_renumbering(self):
        def m(raw):
            raw["rules"][2]["id"] = "opt-two"
            raw["rules"][2]["id_pinned"] = True
        self.assertProblem(self.validate(m), "duplicate rule id 'opt-two'")

    def test_b_duplicate_setting_key_and_asset_id(self):
        def m(raw):
            raw["settings"].append(copy.deepcopy(raw["settings"][1]))
            raw["assets"]["skills"][0]["id"] = "role-a"
        problems = self.validate(m)
        self.assertProblem(problems, "duplicate setting key 'domains.design'", "duplicate asset id 'role-a'")

    # (c) invalid id pattern
    def test_c_invalid_id_pattern(self):
        for bad in ("Bad_ID", "1abc", "a--b", "a-"):
            def m(raw, bad=bad):
                raw["rules"][1]["id"] = bad
                raw["rules"][1]["id_pinned"] = True
            self.assertProblem(self.validate(m), repr(bad))

    # (d) missing default
    def test_d_missing_defaults(self):
        def rule(raw):
            del raw["rules"][1]["default"]
        def setting(raw):
            del raw["settings"][1]["default"]
        self.assertProblem(self.validate(rule), "rule opt-two", "missing default")
        self.assertProblem(self.validate(setting), "setting domains.design", "missing default")

    # (e) missing asset
    def test_e_missing_asset_and_source(self):
        self.assertProblem(self.validate(remove_files=["agents/a.md"]), "agents/a.md", "missing asset")
        self.assertProblem(self.validate(remove_files=["rules/01-opt-two.md"]), "rules/01-opt-two.md")
        self.assertProblem(self.validate(remove_files=["templates/platform-stubs/x.md"]),
                           "templates/platform-stubs/x.md")

    def test_e_unsafe_output_path(self):
        def m(raw):
            raw["rules"][0]["outputs"] = ["../escape.md"]
        self.assertProblem(self.validate(m), "../escape.md")

    # (f) invalid defaults
    def test_f_invalid_defaults(self):
        cases = {
            "domains.design": ("yes", "domains.design"),
            "platforms": (["x", "x"], "duplicate"),
        }
        for key, (value, needle) in cases.items():
            def m(raw, key=key, value=value):
                next(s for s in raw["settings"] if s["key"] == key)["default"] = value
            self.assertProblem(self.validate(m), key, needle)

    def test_f_list_item_not_allowed_and_bad_enum(self):
        def m(raw):
            raw["settings"][2]["default"] = ["zzz"]
        self.assertProblem(self.validate(m), "'zzz'")

        def m2(raw):
            raw["settings"].append(_doc(key="mode", type="enum", values=["a", "b"], default="c",
                                        required_in_file=False, effect={"a": "A.", "b": "B."},
                                        cli="--set mode=a", requires=[], conflicts=[]))
            raw["config_order"].append("mode")
        self.assertProblem(self.validate(m2), "setting mode", "'c'")

    @staticmethod
    def _two_enums(raw, first_default, second_default):
        for key, values, default in (("mode.a", ["standard", "edit-only"], first_default),
                                     ("mode.b", ["standard", "pull-request"], second_default)):
            raw["settings"].append(_doc(key=key, type="enum", values=values, default=default,
                                        required_in_file=False,
                                        effect={v: "Effect." for v in values},
                                        cli="--set %s=standard" % key, requires=[], conflicts=[]))
        raw["config_order"].append("mode")

    def test_f_inherited_default_must_be_allowed_by_the_receiver(self):
        # Same type is not enough: the inherited value has to be one the
        # receiving setting allows.
        def m(raw):
            self._two_enums(raw, {"inherit": "mode.b"}, "pull-request")
        self.assertProblem(self.validate(m), "setting mode.a", "'pull-request'", "not allowed here")

        def ok(raw):
            self._two_enums(raw, {"inherit": "mode.b"}, "standard")
        self.assertEqual(self.validate(ok), [])

    def test_f_inheritance_cycle(self):
        def m(raw):
            self._two_enums(raw, {"inherit": "mode.b"}, {"inherit": "mode.a"})
        self.assertProblem(self.validate(m), "inheritance cycle")

    def test_f_unknown_inherit_and_derived_targets(self):
        def m(raw):
            raw["rules"][2]["default"] = {"inherit": "domains.nothing"}
        self.assertProblem(self.validate(m), "des-three", "domains.nothing")

        def m2(raw):
            raw["settings"].append(_doc(key="flag", type="boolean", values=[True, False],
                                        default={"contains": {"key": "nolist", "value": "x"}},
                                        required_in_file=False, effect={"true": "T.", "false": "F."},
                                        cli="--set flag=true", requires=[], conflicts=[]))
            raw["config_order"].append("flag")
        self.assertProblem(self.validate(m2), "setting flag", "nolist")

    # (g) conflicting hard dependencies
    def test_g_direct_conflict(self):
        def m(raw):
            raw["rules"][1]["conflicts"] = ["core-one"]
        self.assertProblem(self.validate(m), "conflicting hard dependencies", "opt-two", "core-one")

    def test_g_transitive_conflict(self):
        def m(raw):
            raw["rules"][2]["requires"] = ["opt-two"]
            raw["rules"][0]["conflicts"] = ["opt-two"]
        self.assertProblem(self.validate(m), "conflicting hard dependencies")

    def test_g_invariant_requires_selectable_that_defaults_off(self):
        def m(raw):
            raw["rules"][0]["requires"] = ["opt-two"]
            raw["rules"][1]["default"] = False
        self.assertProblem(self.validate(m), "core-one", "opt-two", "defaults off")

    # (h) circular
    def test_h_circular_dependency(self):
        def m(raw):
            raw["rules"][0]["requires"] = ["opt-two"]
            raw["rules"][1]["requires"] = ["core-one"]
        self.assertProblem(self.validate(m), "circular hard dependency", "core-one", "opt-two")

    # (i) unknown ids
    def test_i_unknown_references(self):
        def m(raw):
            raw["rules"][1]["requires"] = ["ghost"]
            raw["rules"][2]["conflicts"] = ["phantom"]
            raw["assets"]["agents"][0]["depends_on"] = {"rules": ["nope"], "settings": {"missing.key": True}}
        problems = self.validate(m)
        self.assertProblem(problems, "'ghost'", "'phantom'", "'nope'", "'missing.key'")

    def test_i_unknown_setting_condition_key(self):
        def m(raw):
            raw["settings"][1]["requires"] = [{"when": {"key": "domains.design", "equals": True},
                                               "then": {"key": "unknown.key", "contains": "x"},
                                               "message": "m"}]
        self.assertProblem(self.validate(m), "unknown.key")

    # (j) undocumented option
    def test_j_undocumented_options(self):
        for field_name in ("help", "example", "applicability", "cli"):
            def on_setting(raw, f=field_name):
                raw["settings"][1][f] = " "
            self.assertProblem(self.validate(on_setting), "setting domains.design", field_name)
        for field_name in ("help", "example", "applicability", "cli"):
            def on_rule(raw, f=field_name):
                raw["rules"][1][f] = ""
            self.assertProblem(self.validate(on_rule), "rule opt-two", field_name)

    def test_j_bad_cli_spellings(self):
        for bad in ("--set domains.design", "domains.design=false", "--set other.key=false",
                    "--set domains.design=maybe", "--set 'unterminated"):
            def m(raw, bad=bad):
                raw["settings"][1]["cli"] = bad
            self.assertProblem(self.validate(m), "domains.design", "cli")

    def test_j_missing_effect_for_a_value(self):
        def m(raw):
            del raw["settings"][2]["effect"]["y"]
        self.assertProblem(self.validate(m), "platforms", "value y")

    # (k) invariant reason
    def test_k_missing_invariant_reason(self):
        def m(raw):
            raw["rules"][0]["invariant_reason"] = ""
        self.assertProblem(self.validate(m), "core-one", "invariant_reason")

    # (l) numbering and pinned ids
    def test_l_rename_changes_id_unless_pinned(self):
        def rename(raw):
            raw["rules"][1]["source"] = "rules/01-renamed.md"
            raw["rules"][1]["outputs"] = ["rules/01-renamed.md"]

        def run(pinned):
            raw = synthetic_catalog()
            rename(raw)
            raw["rules"][1]["id_pinned"] = pinned
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                write_package(root, raw, files=[f for f in SYNTHETIC_FILES if "opt-two" not in f] + ["rules/01-renamed.md"])
                return validate_catalog(Catalog.from_dict(raw), root)

        self.assertProblem(run(False), "opt-two", "id_pinned")
        self.assertEqual(run(True), [])

    def test_l_number_must_match_filename_prefix(self):
        def m(raw):
            raw["rules"][1]["number"] = "07"
        self.assertProblem(self.validate(m), "opt-two", "number")

    # Prose links are not dependencies
    def test_bidirectional_prose_links_are_valid(self):
        raw = synthetic_catalog()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_package(root, raw)
            (root / "rules/00-core-one.md").write_text("See [two](01-opt-two.md).\n", encoding="utf-8")
            (root / "rules/01-opt-two.md").write_text("See [one](00-core-one.md).\n", encoding="utf-8")
            self.assertEqual(validate_catalog(Catalog.from_dict(raw), root), [])

    def test_shipped_prose_cross_references_stay_valid(self):
        # 04 and 05 link to each other in prose and must not form a dependency cycle.
        text4 = (ROOT / "rules/04-validation-first.md").read_text(encoding="utf-8")
        text5 = (ROOT / "rules/05-task-execution.md").read_text(encoding="utf-8")
        self.assertIn("05-task-execution.md", text4)
        self.assertIn("04-validation-first.md", text5)
        self.assertEqual(validate_catalog(load_catalog(ROOT), ROOT), [])


def _run_dev(root: Path, *args: str):
    env = dict(os.environ)
    env.update(
        PYTHONPATH=str(ROOT / "generator"),
        AI_RULES_PACKAGE_ROOT=str(root),
        PYTHONDONTWRITEBYTECODE="1",
    )
    return subprocess.run(
        [sys.executable, "-m", "ai_rules_generator.dev", *args],
        env=env, cwd=str(root), capture_output=True, text=True, timeout=120,
    )


def copy_package(dest: Path) -> None:
    for name in ("rules", "agents", "skills", "templates", "scripts", "examples", ".github", "schemas", "generator"):
        src = ROOT / name
        if name == ".github":
            shutil.copytree(src / "agents", dest / ".github" / "agents", symlinks=True)
        elif name == "generator":
            (dest / "generator").mkdir()
            shutil.copy(src / "catalog.json", dest / "generator" / "catalog.json")
        else:
            shutil.copytree(src, dest / name, symlinks=True)


class DevCheckTests(unittest.TestCase):
    def test_check_passes_on_the_shipped_tree(self):
        res = _run_dev(ROOT, "check")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("OK", res.stdout)

    def test_check_fails_on_a_mutated_package_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy_package(root)
            ok = _run_dev(root, "check")
            self.assertEqual(ok.returncode, 0, ok.stderr)
            (root / "rules" / "99-unregistered.md").write_text("x\n", encoding="utf-8")
            res = _run_dev(root, "check")
            self.assertEqual(res.returncode, 1)
            self.assertIn("rules/99-unregistered.md", res.stderr)

    def test_check_reports_a_missing_default_instead_of_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy_package(root)
            path = root / "generator" / "catalog.json"
            raw = json.loads(path.read_text(encoding="utf-8"))
            next(s for s in raw["settings"] if s["key"] == "skills").pop("default")
            path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
            res = _run_dev(root, "check")
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("setting skills: missing default", res.stderr)
            self.assertNotIn("Traceback", res.stderr)

    def test_docs_subcommand_checks_without_writing(self):
        existed = (ROOT / "_site").exists()
        res = _run_dev(ROOT, "docs", "--check")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("docs check: OK", res.stdout)
        self.assertEqual((ROOT / "_site").exists(), existed)


if __name__ == "__main__":
    unittest.main()
