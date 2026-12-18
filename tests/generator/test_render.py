"""Rendering contract (AC4): the file map matches independent expectations.

Expectations are written by hand or read from the AC1 baseline fixtures; none
is recomputed through the renderer or the catalog.
"""

from __future__ import annotations

import copy
import difflib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from ai_rules_generator.catalog import load_catalog
from ai_rules_generator.errors import GeneratorError
from ai_rules_generator.filemap import FileEntry, render_block_text
from ai_rules_generator.refcheck import check_references, check_route_boundaries
from ai_rules_generator.render import (
    BlockEntry,
    LinkEntry,
    RenderError,
    fill_template,
    render,
)
from tests.generator import baseline_extract as be
from tests.generator import render_support as rs

ROOT = rs.ROOT
G = rs.GENERATED
BASELINE = ROOT / "tests" / "generator" / "fixtures" / "baseline"
REGEN_HINT = (
    "The rendered output no longer matches the committed golden tree. If the change is "
    "intended, run `generator/run.sh --python tests/generator/regen_rendered.py`, review the "
    "diff of tests/generator/fixtures/rendered/ and commit it; otherwise revert."
)

# Hand-written: rule file -> names that must vanish with it.
RULE_NAMES = {
    "08": ("08-tdd-enforcement", "TDD Enforcement"),
    "10": ("10-branch-pr-commit-conventions", "Branch, PR, and Commit Conventions"),
    "11": ("11-styleguide-overlays", "Styleguide Overlays"),
    "12": ("12-human-copyable-outputs", "Human-Copyable Outputs"),
    "30": ("30-design-principles", "Design Principles"),
    "31": ("31-ux-brief-and-intent", "UX Brief and Intent"),
    "32": ("32-information-architecture", "Information Architecture"),
    "33": ("33-user-journeys-and-state-inventory", "User Journeys and State Inventory"),
    "34": ("34-trust-feedback-and-confirmation", "Trust, Feedback, and Confirmation"),
    "35": ("35-visual-system-and-hierarchy", "Visual System and Hierarchy"),
    "36": ("36-screen-review-and-critique", "Screen Review and Critique"),
    "37": ("37-accessibility-and-legibility", "Accessibility and Legibility"),
    "38": ("38-design-memory-and-consistency", "Design Memory and Consistency"),
}
RULE_PATHS = {
    "08": "rules/08-tdd-enforcement.md",
    "10": "rules/10-branch-pr-commit-conventions.md",
    "11": "rules/11-styleguide-overlays.md",
    "12": "rules/12-human-copyable-outputs.md",
}
for _n, (_stem, _title) in RULE_NAMES.items():
    if int(_n) >= 30:
        RULE_PATHS[_n] = "rules/design/%s.md" % _stem
SLUG_FOR = {
    "08": "tdd-enforcement",
    "10": "branch-pr-commit-conventions",
    "11": "styleguide-overlays",
    "12": "human-copyable-outputs",
    "30": "design-principles",
    "31": "ux-brief-and-intent",
    "32": "information-architecture",
    "33": "user-journeys-and-state-inventory",
    "34": "trust-feedback-and-confirmation",
    "35": "visual-system-and-hierarchy",
    "36": "screen-review-and-critique",
    "37": "accessibility-and-legibility",
    "38": "design-memory-and-consistency",
}
CORE_FILES = [
    "rules/00-project-planning.md", "rules/01-workflow-overview.md", "rules/02-prd.md",
    "rules/03-task-generation.md", "rules/04-validation-first.md", "rules/05-task-execution.md",
    "rules/06-session-state.md", "rules/07-command-surface.md",
    "rules/09-git-and-publication-boundaries.md", "rules/13-phase-gate-audits.md",
]
ROLE_FILES = [
    "agents/implementer.md", "agents/planner.md", "agents/python-sec31.md",
    "agents/reviewer.md", "agents/validator.md",
]
LIST_ITEM = re.compile(r"^\s*(?:\d+\.|-)\s+\[[^\]]+\]\(([^)\s]+)\)")


def baseline(name):
    with open(str(BASELINE / name), encoding="utf-8") as handle:
        return json.load(handle)


def tree_paths(filemap):
    prefix = G + "/"
    return sorted(p[len(prefix):] for p in filemap if p.startswith(prefix))


def text_of(filemap, path):
    return filemap[path].content.decode("utf-8")


def list_section(text, heading):
    """Link targets (``../`` removed) listed in one level-2 section, in order."""
    out, active = [], False
    for line in text.split("\n"):
        if line.startswith("## "):
            active = line[3:].strip() == heading
            continue
        if active:
            match = LIST_ITEM.match(line)
            if match:
                out.append(match.group(1).replace("../", "", 1))
    return out


class RenderBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog(ROOT)
        cls.default = render(cls.catalog, ROOT, rs.make_config())
        cls.vault = render(cls.catalog, ROOT, rs.resolved_config("vault"))

    def render(self, **kwargs):
        return render(self.catalog, ROOT, rs.make_config(**kwargs))


class DefaultMatchesBaselineTests(RenderBase):
    """AC4: the default generated selection matches AC1."""

    def test_rule_files_and_order_match_baseline(self):
        rules = baseline("rules.json")
        expected = [
            e["path"]
            for e in rules["rules"]
            if e["agents_md_list"] in ("required", "domain", "optional-enabled")
        ]
        generated = [p for p in tree_paths(self.default) if p.startswith("rules/")]
        self.assertEqual(sorted(generated), sorted(expected))
        # 23 registered rules, minus the two baseline "Available" optional rules.
        self.assertEqual(len(generated), 21)
        omitted = set(rules["agents_md_lists"]["optional-available"])
        self.assertEqual(omitted, {RULE_PATHS["08"], RULE_PATHS["11"]})
        self.assertFalse(omitted & set(generated))

    def test_standard_route_lists_match_baseline_membership_and_order(self):
        text = text_of(self.default, G + "/routes/standard.md")
        lists = baseline("rules.json")["agents_md_lists"]
        self.assertEqual(list_section(text, "Required Rules"), lists["required"])
        self.assertEqual(list_section(text, "Domain Rule Sets"), lists["domain"])
        self.assertEqual(list_section(text, "Optional Rules"), lists["optional-enabled"])
        self.assertNotIn("**Available:**", text)
        self.assertEqual(
            sorted(re.findall(r"^## (.+)$", text, re.M)),
            sorted(h["text"] for h in baseline("agents-md.json")["headings"] if h["level"] == 2),
        )

    def test_core_principles_survive(self):
        text = text_of(self.default, G + "/routes/standard.md")
        principles = baseline("agents-md.json")["core_principles"]
        found = re.findall(r"^\d+\.\s+\*\*(.+?)\*\*", text.split("## Core Principles")[1], re.M)
        self.assertEqual(found, principles)

    def test_reviewer_entry_loads_and_triggers(self):
        want = baseline("reviewer-entry.json")
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "agents"))
            with open(os.path.join(tmp, "agents", "reviewer.md"), "w", encoding="utf-8") as h:
                h.write(text_of(self.default, G + "/agents/reviewer.md"))
            with open(os.path.join(tmp, "AGENTS.md"), "w", encoding="utf-8") as h:
                h.write(text_of(self.default, G + "/routes/standard.md"))
            got = be.extract_reviewer_entry(tmp)
        self.assertEqual(got["reviewer_entry_loads"], want["reviewer_entry_loads"])
        self.assertEqual(got["reviewer_inline_essentials"], want["reviewer_inline_essentials"])
        triggers = want["reviewer_on_demand_triggers"]
        self.assertEqual(len(got["reviewer_on_demand_triggers"]), len(triggers))
        for generated, legacy in zip(got["reviewer_on_demand_triggers"], triggers):
            if legacy["rule"].startswith("01 Workflow Overview"):
                # Rule 08 is off by default, so its mentions are absent, nothing else changes.
                self.assertEqual(generated["rule"], "01 Workflow Overview, 05 Task Execution")
                self.assertEqual(
                    generated["trigger"],
                    "You need the workflow definition or the full execution rules",
                )
                self.assertEqual(
                    generated["where"],
                    "[rules/01](../rules/01-workflow-overview.md), "
                    "[rules/05](../rules/05-task-execution.md)",
                )
            else:
                self.assertEqual(generated, legacy)

    def test_roles_match_baseline(self):
        roles = baseline("roles.json")
        names = sorted("agents/" + os.path.basename(r["file"]) for r in roles["agents"])
        self.assertEqual(names, ROLE_FILES)
        for role in roles["agents"]:
            text = text_of(self.default, G + "/" + role["file"])
            meta, _ = be.split_frontmatter(text)
            self.assertEqual(meta.get("name"), role["name"])
            self.assertEqual(meta.get("description"), role["description"])
            self.assertEqual(meta.get("tools"), role["tools"])
            self.assertEqual(sorted(meta), role["frontmatter_keys"])
        cloud = [g for g in roles["github_agents"] if g["path"].endswith("implementer-cloud.agent.md")]
        self.assertEqual(len(cloud), 1)
        meta, _ = be.split_frontmatter(text_of(self.default, G + "/agents/implementer-cloud.agent.md"))
        self.assertEqual(meta, cloud[0]["frontmatter"])

    def test_skill_files_and_wiring_match_baseline(self):
        skills = baseline("skills.json")["skills"]
        self.assertEqual([s["folder"] for s in skills], ["prd-authoring"])
        want = sorted(f["path"] for f in skills[0]["files"])
        got = [p for p in tree_paths(self.default) if p.startswith("skills/")]
        self.assertEqual(sorted(got), want)
        wiring = {w["platform"]: w for w in baseline("platforms.json")["skills_wiring"]}
        expected_links = {}
        for platform in ("claude", "copilot"):
            self.assertEqual(wiring[platform]["mode"], "symlink-dir")
            expected_links[wiring[platform]["skills_dir"] + "/prd-authoring"] = (
                "../../.ai-rules-generated/skills/prd-authoring"
            )
        links = {p: e.target for p, e in self.default.items() if isinstance(e, LinkEntry)
                 and p.endswith("/prd-authoring")}
        self.assertEqual(links, expected_links)
        self.assertNotIn(".windsurf/skills/prd-authoring", self.default)

    def test_platform_destinations_and_defaults_match_baseline(self):
        platforms = baseline("platforms.json")
        self.assertEqual(platforms["default_platforms"], "claude,copilot")
        self.assertEqual(rs.resolved_config("default")["platforms"], ["claude", "copilot"])
        dest = {p["name"]: p["destination"] for p in platforms["platforms"]}
        for name in ("claude", "copilot"):
            entry = self.default[dest[name]]
            self.assertIsInstance(entry, BlockEntry)
            legacy = [p for p in platforms["platforms"] if p["name"] == name][0]
            self.assertEqual(entry.legacy_template, legacy["template_text"])
        self.assertIsInstance(self.default[dest["amp"]], BlockEntry)  # the root AGENTS.md block
        self.assertEqual(self.default[dest["amp"]].legacy_template,
                         [p for p in platforms["platforms"] if p["name"] == "amp"][0]["template_text"])
        self.assertNotIn(dest["cursor"], self.default)
        self.assertNotIn(dest["windsurf"], self.default)
        native = platforms["native_agents"][0]
        link = self.default[native["target"]]
        self.assertEqual(link.target, "../../.ai-rules-generated/agents/implementer-cloud.agent.md")
        self.assertEqual(
            link.target, native["link_target"].replace(".ai-rules/.github/agents", ".ai-rules-generated/agents")
        )
        self.assertEqual(link.fallback_copy_of, G + "/agents/implementer-cloud.agent.md")

    def test_default_has_no_workflow_route_files(self):
        paths = tree_paths(self.default)
        self.assertNotIn("routes/shared-local-edit-only.md", paths)
        self.assertNotIn("routes/remote-github-pull-request.md", paths)
        self.assertEqual(
            [p for p in paths if p.startswith("routes")],
            ["routes.json", "routes/review.md", "routes/standard.md"],
        )

    def test_default_install_adds_entry_point_and_keeps_policy(self):
        self.assertIn(G + "/AGENTS.md", self.default)
        self.assertEqual(
            sorted(p for p in self.default if not p.startswith(G + "/") and "skills" not in p),
            [".github/agents/implementer-cloud.agent.md", ".github/copilot-instructions.md",
             "AGENTS.md", "CLAUDE.md"],
        )
        for rule in CORE_FILES:
            self.assertIn(G + "/" + rule, self.default)


class GoldenTreeTests(RenderBase):
    def check(self, name, filemap):
        want = rs.read_fixture_tree(rs.RENDERED / name)
        got = rs.snapshot(filemap)
        problems = []
        for path in sorted(set(want) | set(got)):
            if path not in got:
                problems.append("only in fixture: " + path)
            elif path not in want:
                problems.append("only rendered:   " + path)
            elif want[path] != got[path]:
                diff = difflib.unified_diff(
                    want[path].decode("utf-8", "replace").splitlines(),
                    got[path].decode("utf-8", "replace").splitlines(),
                    "fixture/" + path, "rendered/" + path, n=1, lineterm="",
                )
                problems.append("\n".join(list(diff)[:20]))
        if problems:
            self.fail("%s golden tree differs:\n%s\n\n%s" % (name, "\n".join(problems[:12]), REGEN_HINT))

    def test_default_golden(self):
        self.check("default", self.default)

    def test_vault_golden(self):
        self.check("vault", self.vault)

    def test_vault_bytes_independent_of_directory(self):
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            pkg_a = rs.copy_package(Path(one) / "deep" / "dir with spaces")
            pkg_b = rs.copy_package(Path(two) / "x")
            config = rs.resolved_config("vault")
            a = rs.snapshot(render(load_catalog(pkg_a), pkg_a, config))
            b = rs.snapshot(render(load_catalog(pkg_b), pkg_b, copy.deepcopy(config)))
        self.assertEqual(a, b)
        self.assertEqual(a, rs.snapshot(self.vault))

    def test_no_directory_or_host_text_in_output(self):
        text = rs.all_text(self.vault) + rs.all_text(self.default)
        for needle in (str(ROOT), "/Users/", "/private/"):
            self.assertNotIn(needle, text)

    def test_modes_and_newlines(self):
        for path, entry in self.default.items():
            if isinstance(entry, FileEntry):
                self.assertIn(entry.mode, (0o644, 0o755), path)
                self.assertNotIn(b"\r", entry.content, path)

    def test_rendering_twice_is_identical(self):
        again = render(self.catalog, ROOT, rs.make_config())
        self.assertEqual(rs.snapshot(again), rs.snapshot(self.default))


class MarkerAndLeakTests(RenderBase):
    def test_no_marker_text_in_any_output(self):
        for filemap in (self.default, self.vault):
            text = rs.all_text(filemap)
            for needle in ("ai-rules:when", "ai-rules:region", "ai-rules:endregion",
                           "ai-rules:end ", "ai-rules:line"):
                self.assertNotIn(needle, text)
            self.assertNotRegex(text, r"<!--\s*ai-rules:(?!generated:)")

    def test_blocks_use_only_generated_markers(self):
        for filemap in (self.default, self.vault):
            for path, entry in filemap.items():
                if isinstance(entry, BlockEntry):
                    text = render_block_text(entry)
                    self.assertEqual(text.count("ai-rules:generated:begin"), 1, path)
                    self.assertEqual(text.count("ai-rules:generated:end"), 1, path)

    def test_never_reads_ai_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = rs.copy_package(Path(tmp) / "pkg")
            local = pkg / ".ai-local"
            local.mkdir()
            (local / "secret.md").write_text("TOPSECRET-AI-LOCAL-MARKER\n", encoding="utf-8")
            (local / "styleguides.yaml").write_text("TOPSECRET-AI-LOCAL-MARKER: 1\n", encoding="utf-8")
            config = rs.make_config(rules_on=["styleguide-overlays"])
            result = render(load_catalog(pkg), pkg, config)
        self.assertNotIn("TOPSECRET-AI-LOCAL-MARKER", rs.all_text(result))
        self.assertFalse([p for p in result if ".ai-local" in p and not p.endswith(".md")
                          and "secret" in p])
        self.assertEqual(rs.snapshot(result),
                         rs.snapshot(render(self.catalog, ROOT, config)))


class PermutationTests(RenderBase):
    def assert_omitted(self, filemap, numbers):
        text = rs.all_text(filemap)
        for number in numbers:
            stem, title = RULE_NAMES[number]
            self.assertNotIn(G + "/" + RULE_PATHS[number], filemap, number)
            self.assertNotIn(stem, text, "mention of omitted rule " + number)
            self.assertNotIn(title, text, "title of omitted rule " + number)
            self.assertNotRegex(text, r"rules/%s\b" % number, number)
        self.assertEqual(check_references(filemap), [])

    def test_remove_10_and_12_enable_08_and_11_disable_design_enable_37(self):
        fm = self.render(rules_off=["branch-pr-commit-conventions", "human-copyable-outputs"],
                         rules_on=["tdd-enforcement", "styleguide-overlays"], design=False)
        fm_37 = self.render(rules_off=["branch-pr-commit-conventions", "human-copyable-outputs"],
                            rules_on=["tdd-enforcement", "styleguide-overlays", "accessibility-and-legibility"],
                            design=False)
        # design fully off
        self.assert_omitted(fm, ["10", "12", "30", "31", "32", "33", "34", "35", "36", "37", "38"])
        for number in ("08", "11"):
            self.assertIn(G + "/" + RULE_PATHS[number], fm)
        standard = text_of(fm, G + "/routes/standard.md")
        self.assertNotIn("## Domain Rule Sets", standard)
        self.assertEqual(list_section(standard, "Optional Rules"),
                         [RULE_PATHS["08"], RULE_PATHS["11"]])
        self.assertNotIn("Design the state machine", standard)
        self.assertIn(G + "/templates/styleguides/README.md", fm)
        self.assertNotIn(G + "/templates/design/ux-brief-template.md", fm)
        self.assertNotIn(G + "/examples/sample-ux-brief.md", fm)
        # re-enable just 37
        self.assert_omitted(fm_37, ["10", "12", "30", "31", "32", "33", "34", "35", "36", "38"])
        self.assertIn(G + "/" + RULE_PATHS["37"], fm_37)
        standard = text_of(fm_37, G + "/routes/standard.md")
        self.assertEqual(list_section(standard, "Domain Rule Sets"), [RULE_PATHS["37"]])
        dispatcher = text_of(fm_37, G + "/AGENTS.md")
        self.assertEqual(list_section(dispatcher, "Domain Rule Sets"), [RULE_PATHS["37"]])
        reviewer = text_of(fm_37, G + "/agents/reviewer.md")
        self.assertIn("| 30-38 Design |", reviewer)
        self.assertIn("red-then-green", reviewer)
        self.assertNotIn("| 12 Human-Copyable", reviewer)
        rule09 = text_of(fm_37, G + "/rules/09-git-and-publication-boundaries.md")
        self.assertNotIn("rules/10", rule09)
        self.assertNotIn("rules/12", rule09)

    def test_default_render_omits_the_default_off_rules(self):
        self.assert_omitted(self.default, ["08", "11"])
        self.assertNotIn(G + "/scripts/tdd-check.sh", self.default)
        self.assertNotIn(G + "/templates/styleguides/README.md", self.default)

    def test_each_selectable_rule_off_alone_vanishes_everywhere(self):
        for number, slug in sorted(SLUG_FOR.items()):
            with self.subTest(rule=number):
                fm = self.render(rules_off=[slug])
                self.assert_omitted(fm, [number])
                for other in SLUG_FOR:
                    if other != number and rs.make_config()["rules"][SLUG_FOR[other]]:
                        self.assertIn(G + "/" + RULE_PATHS[other], fm, other)

    def test_each_default_off_rule_on_alone_is_listed_and_reachable(self):
        for number, slug in (("08", "tdd-enforcement"), ("11", "styleguide-overlays")):
            fm = self.render(rules_on=[slug])
            self.assertIn(G + "/" + RULE_PATHS[number], fm)
            self.assertIn(RULE_PATHS[number],
                          list_section(text_of(fm, G + "/routes/standard.md"), "Optional Rules"))
            self.assertEqual(check_references(fm), [])
        tdd = self.render(rules_on=["tdd-enforcement"])
        script = tdd[G + "/scripts/tdd-check.sh"]
        self.assertEqual(script.mode, 0o755)
        self.assertIn("`scripts/tdd-check.sh`", text_of(tdd, G + "/rules/08-tdd-enforcement.md"))
        self.assertIn("08 TDD", text_of(tdd, G + "/agents/reviewer.md"))
        self.assertIn("[rules/08](../rules/08-tdd-enforcement.md)", text_of(tdd, G + "/agents/reviewer.md"))

    def test_examples_are_not_part_of_the_generated_tree(self):
        self.assertEqual([p for p in self.default if "/examples/" in p], [])

    def test_each_design_rule_alone(self):
        for number in ("30", "31", "32", "33", "34", "35", "36", "37", "38"):
            fm = self.render(design=False, rules_on=[SLUG_FOR[number]])
            others = [n for n in RULE_NAMES if n >= "30" and n != number]
            self.assert_omitted(fm, others)
            self.assertEqual(
                list_section(text_of(fm, G + "/routes/standard.md"), "Domain Rule Sets"),
                [RULE_PATHS[number]],
            )

    def test_skills_off(self):
        fm = self.render(skills=False, platforms=rs.ALL_PLATFORMS)
        self.assertEqual([p for p in tree_paths(fm) if p.startswith("skills")], [])
        self.assertEqual([p for p in fm if p.endswith("prd-authoring")], [])
        text = rs.all_text(fm)
        for needle in ("prd-authoring", "Triggerable workflow skills", "skills/", "SKILL.md"):
            self.assertNotIn(needle, text)
        for rule in CORE_FILES:  # underlying rules stay intact
            self.assertIn(G + "/" + rule, fm)
        self.assertIn(G + "/templates/prd.md", fm)
        self.assertEqual(check_references(fm), [])

    def test_skills_on_references_and_links(self):
        fm = self.render(platforms=rs.ALL_PLATFORMS)
        self.assertIn("Triggerable workflow skills live in `.ai-rules-generated/skills/`",
                      render_block_text(fm["AGENTS.md"]))
        self.assertIn("Cursor does not", render_block_text(fm[".cursor/rules/ai-rules.mdc"]))
        for link in (".claude/skills/prd-authoring", ".windsurf/skills/prd-authoring",
                     ".github/skills/prd-authoring"):
            self.assertEqual(fm[link].target, "../../.ai-rules-generated/skills/prd-authoring")
        self.assertIn("prd-authoring", text_of(fm, G + "/agents/reviewer.md"))
        self.assertIn("Triggerable workflow skills", render_block_text(fm["AGENTS.md"]))

    def test_no_platforms_is_tree_plus_root_block(self):
        fm = self.render(platforms=[])
        outside = sorted(p for p in fm if not p.startswith(G + "/"))
        self.assertEqual(outside, ["AGENTS.md"])
        self.assertIsInstance(fm["AGENTS.md"], BlockEntry)
        self.assertNotIn(G + "/agents/implementer-cloud.agent.md", fm)
        self.assertEqual(check_references(fm), [])

    def test_all_platforms_and_amp_once(self):
        fm = self.render(platforms=rs.ALL_PLATFORMS)
        outside = sorted(p for p in fm if not p.startswith(G + "/"))
        self.assertEqual(
            outside,
            [".claude/skills/prd-authoring", ".cursor/rules/ai-rules.mdc",
             ".github/agents/implementer-cloud.agent.md", ".github/copilot-instructions.md",
             ".github/skills/prd-authoring", ".windsurf/rules/ai-rules.md",
             ".windsurf/skills/prd-authoring", "AGENTS.md", "CLAUDE.md"],
        )
        root = fm["AGENTS.md"]
        self.assertEqual(root.block_id, "root-agents")
        text = render_block_text(root)
        self.assertEqual(text.count("ai-rules:generated:begin"), 1)
        self.assertEqual(text.count("Amp does not auto-discover"), 1)
        # Cursor and Windsurf frontmatter stays on top of a new file.
        cursor = fm[".cursor/rules/ai-rules.mdc"]
        self.assertTrue(cursor.new_file_prefix.startswith("---\ndescription:"))
        self.assertIn("alwaysApply: true", cursor.new_file_prefix)
        self.assertNotIn("ai-rules:generated", cursor.new_file_prefix)
        windsurf = fm[".windsurf/rules/ai-rules.md"]
        self.assertTrue(windsurf.new_file_prefix.startswith("---\ntrigger: always_on"))
        self.assertEqual(fm["CLAUDE.md"].content.splitlines()[0], "@.ai-rules-generated/AGENTS.md")

    def test_amp_without_skills_adds_nothing(self):
        without = self.render(platforms=["amp"], skills=False)
        self.assertNotIn("Amp", render_block_text(without["AGENTS.md"]))
        none = self.render(platforms=[], skills=False)
        self.assertEqual(without["AGENTS.md"], none["AGENTS.md"])

    def test_copilot_without_native_agent(self):
        fm = self.render(platforms=["claude", "copilot"], cloud=False)
        self.assertIn(".github/copilot-instructions.md", fm)
        self.assertNotIn(".github/agents/implementer-cloud.agent.md", fm)
        self.assertNotIn(G + "/agents/implementer-cloud.agent.md", fm)
        self.assertNotIn("implementer-cloud", rs.all_text(fm))
        for role in ROLE_FILES:
            self.assertIn(G + "/" + role, fm)
        self.assertEqual(check_references(fm), [])

    def test_every_single_toggle_renders_clean(self):
        flips = [
            {"rules_on": ["tdd-enforcement"]}, {"rules_on": ["styleguide-overlays"]},
            {"rules_off": ["branch-pr-commit-conventions"]}, {"rules_off": ["human-copyable-outputs"]},
        ] + [{"design": False, "rules_on": [slug]} for slug in rs.DESIGN_RULES] + [
            {"rules_off": [slug]} for slug in rs.DESIGN_RULES
        ] + [{"design": False}, {"skills": False}, {"cloud": False}]
        for flip in flips:
            with self.subTest(flip=flip):
                fm = self.render(**flip)
                self.assertEqual(check_references(fm), [])

    def test_workflows_and_platforms_matrix_renders_clean(self):
        for local in ("standard", "edit-only"):
            for remote in ("standard", "pull-request"):
                for platforms in ([], ["claude"], ["copilot"], ["cursor"], ["windsurf"], ["amp"],
                                  rs.ALL_PLATFORMS):
                    with self.subTest(local=local, remote=remote, platforms=platforms):
                        fm = self.render(shared_local=local, remote_github=remote, platforms=platforms)
                        self.assertEqual(check_references(fm), [])
                        routes = json.loads(text_of(fm, G + "/routes.json"))["routes"]
                        self.assertEqual(check_route_boundaries(fm, routes), [])
                        self.assertEqual(("shared-local-edit-only" in routes), local == "edit-only")
                        self.assertEqual(("remote-github-pull-request" in routes), remote == "pull-request")

    def test_preamble_everywhere_it_belongs(self):
        fm = self.vault
        for path in (G + "/agents/implementer.md", G + "/agents/planner.md", G + "/agents/validator.md",
                     G + "/agents/python-sec31.md", G + "/agents/reviewer.md",
                     G + "/agents/implementer-cloud.agent.md", G + "/skills/prd-authoring/SKILL.md"):
            text = text_of(fm, path)
            self.assertEqual(text.count("**Route first.**"), 1, path)
            body = text.split("\n---\n", 1)[1].lstrip("\n")
            self.assertTrue(body.startswith("> **Route first.**"), path)
            self.assertIn("`.ai-rules-generated/AGENTS.md`", body.split("\n", 1)[0])
        self.assertIn("this profile does not apply", text_of(fm, G + "/agents/implementer.md"))
        self.assertIn("this skill does not apply", text_of(fm, G + "/skills/prd-authoring/SKILL.md"))
        self.assertIn("`review`", text_of(fm, G + "/agents/reviewer.md").split("\n---\n", 1)[1][:400])
        cloud = text_of(fm, G + "/agents/implementer-cloud.agent.md")
        self.assertIn("keep this profile's draft-only restrictions", cloud)
        self.assertIn("routes/remote-github-pull-request.md", cloud)
        default_cloud = text_of(self.default, G + "/agents/implementer-cloud.agent.md")
        self.assertNotIn("remote-github-pull-request", default_cloud)

    def test_installed_root_retargeted(self):
        text = rs.all_text(self.default)
        self.assertNotRegex(text, r"(?<![\w.-])\.ai-rules/")
        cloud = text_of(self.default, G + "/agents/implementer-cloud.agent.md")
        self.assertIn("set `AI_RULES_ROOT` to `.ai-rules-generated`", cloud)
        self.assertNotIn("canonical ai-rules repository layout", cloud)
        self.assertIn("`.ai-rules-generated/AGENTS.md`", cloud)
        planner = text_of(self.default, G + "/agents/planner.md")
        self.assertIn("Use the templates in `.ai-rules-generated/templates/`", planner)
        skill = text_of(self.default, G + "/skills/prd-authoring/SKILL.md")
        self.assertIn("Read `.ai-rules-generated/rules/02-prd.md` first.", skill)
        self.assertNotIn(".ai-rules/", skill)
        styleguides = render(self.catalog, ROOT, rs.make_config(rules_on=["styleguide-overlays"]))
        self.assertIn("path: .ai-rules-generated/templates/styleguides/example-voice-styleguide.md",
                      text_of(styleguides, G + "/rules/11-styleguide-overlays.md"))


class FailureInjectionTests(RenderBase):
    def routes_of(self, filemap):
        return json.loads(text_of(filemap, G + "/routes.json"))["routes"]

    def mutated(self, path, suffix):
        fm = dict(self.vault)
        entry = fm[path]
        fm[path] = FileEntry(content=entry.content + suffix.encode("utf-8"), mode=entry.mode)
        return fm

    def test_clean_vault_passes_both_checks(self):
        self.assertEqual(check_references(self.vault), [])
        self.assertEqual(check_route_boundaries(self.vault, self.routes_of(self.vault)), [])

    def test_link_to_rule_in_edit_only_route_fails(self):
        fm = self.mutated(G + "/routes/shared-local-edit-only.md",
                          "\nSee [Task Execution](../rules/05-task-execution.md).\n")
        problems = check_route_boundaries(fm, self.routes_of(fm))
        self.assertTrue([p for p in problems if "05-task-execution" in p], problems)

    def test_mandatory_commit_sentence_in_edit_only_route_fails(self):
        fm = self.mutated(G + "/routes/shared-local-edit-only.md",
                          "\nCreate the per-parent-task commit before reporting.\n")
        problems = check_route_boundaries(fm, self.routes_of(fm))
        self.assertTrue([p for p in problems if "per-parent-task commit" in p], problems)

    def test_task_file_mandate_in_pull_request_route_fails(self):
        fm = self.mutated(G + "/routes/remote-github-pull-request.md",
                          "\nWrite the task file to tasks/tasks-feature.md.\n")
        self.assertTrue(check_route_boundaries(fm, self.routes_of(fm)))
        fm = self.mutated(G + "/routes/remote-github-pull-request.md", "\nMerge the pull request when green.\n")
        self.assertTrue(check_route_boundaries(fm, self.routes_of(fm)))

    def test_prohibitions_are_not_mandates(self):
        fm = self.mutated(G + "/routes/shared-local-edit-only.md",
                          "\nDo not create a commit. Never open a pull request. No commit after editing.\n")
        self.assertEqual(check_route_boundaries(fm, self.routes_of(fm)), [])

    def test_extra_loaded_file_in_edit_only_route_fails(self):
        routes = copy.deepcopy(self.routes_of(self.vault))
        routes["shared-local-edit-only"]["loaded_files"].append("rules/05-task-execution.md")
        problems = check_route_boundaries(self.vault, routes)
        self.assertTrue([p for p in problems if "only its own file" in p], problems)

    def test_stale_reference_in_standard_route_fails(self):
        fm = self.mutated(G + "/routes/standard.md", "\nSee [missing](../rules/99-missing.md).\n")
        problems = check_references(fm)
        self.assertTrue([p for p in problems if "99-missing" in p], problems)

    def test_other_stale_references_fail(self):
        fm = self.mutated(G + "/AGENTS.md", "\nRead `.ai-rules-generated/rules/99-missing.md`.\n")
        self.assertTrue([p for p in check_references(fm) if "99-missing" in p])
        fm = self.mutated(G + "/agents/planner.md", "\nSee rules/98-gone.md and .ai-rules/rules/02-prd.md.\n")
        problems = check_references(fm)
        self.assertTrue([p for p in problems if "98-gone" in p], problems)
        self.assertTrue([p for p in problems if "stale installed-root" in p], problems)
        fm = dict(self.vault)
        fm["CLAUDE.md"] = BlockEntry(block_id="claude", content="@.ai-rules-generated/nope.md\n")
        self.assertTrue([p for p in check_references(fm) if "nope.md" in p])
        fm = dict(self.vault)
        fm[".claude/skills/prd-authoring"] = LinkEntry(target="../../.ai-rules-generated/skills/missing")
        self.assertTrue([p for p in check_references(fm) if "symlink target" in p])
        fm = dict(self.vault)
        fm[".github/agents/implementer-cloud.agent.md"] = LinkEntry(
            target="../../.ai-rules-generated/agents/implementer-cloud.agent.md",
            fallback_copy_of=G + "/agents/nope.agent.md")
        self.assertTrue([p for p in check_references(fm) if "fallback copy" in p])

    def test_render_raises_on_mandate_in_package_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = rs.copy_package(Path(tmp) / "pkg")
            template = pkg / "generator" / "templates" / "routes" / "shared-local-edit-only.md"
            template.write_text(
                template.read_text(encoding="utf-8")
                + "\nCreate the per-parent-task commit before reporting.\n", encoding="utf-8")
            with self.assertRaises(RenderError) as raised:
                render(load_catalog(pkg), pkg, rs.resolved_config("vault"))
        self.assertIn("per-parent-task commit", str(raised.exception))

    def test_render_raises_on_stale_link_in_package_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = rs.copy_package(Path(tmp) / "pkg")
            template = pkg / "generator" / "templates" / "routes" / "review.md"
            template.write_text(
                template.read_text(encoding="utf-8") + "\nSee [x](../rules/99-missing.md).\n",
                encoding="utf-8")
            with self.assertRaises(RenderError) as raised:
                render(load_catalog(pkg), pkg, rs.make_config())
        self.assertIn("99-missing", str(raised.exception))

    def test_render_raises_on_unmarked_reference_to_omitted_rule(self):
        # A canonical edit that links a selectable rule without a marker must not be emitted.
        with tempfile.TemporaryDirectory() as tmp:
            pkg = rs.copy_package(Path(tmp) / "pkg")
            target = pkg / "agents" / "planner.md"
            target.write_text(target.read_text(encoding="utf-8")
                              + "\nSee rules/11-styleguide-overlays.md.\n", encoding="utf-8")
            with self.assertRaises(RenderError) as raised:
                render(load_catalog(pkg), pkg, rs.make_config())
        self.assertIn("11-styleguide-overlays", str(raised.exception))

    def test_marker_errors_name_file_and_line(self):
        bad = {
            "unknown key": '<!-- ai-rules:when key="rules.nope" -->\nx\n<!-- ai-rules:end -->\n',
            "unbalanced": '<!-- ai-rules:when key="skills" -->\nx\n',
            "nested": '<!-- ai-rules:when key="skills" -->\n<!-- ai-rules:when key="skills" -->\n'
                      "x\n<!-- ai-rules:end -->\n<!-- ai-rules:end -->\n",
            "stray end": "x\n<!-- ai-rules:end -->\n",
            "unknown region": '<!-- ai-rules:region id="nope" -->\nx\n<!-- ai-rules:endregion -->\n',
            "malformed": '<!-- ai-rules:whenn key="skills" -->\n',
        }
        for label, text in bad.items():
            with tempfile.TemporaryDirectory() as tmp:
                pkg = rs.copy_package(Path(tmp) / "pkg")
                target = pkg / "agents" / "planner.md"
                target.write_text(target.read_text(encoding="utf-8") + "\n" + text, encoding="utf-8")
                with self.assertRaises(GeneratorError, msg=label) as raised:
                    render(load_catalog(pkg), pkg, rs.make_config())
            self.assertIn("agents/planner.md:", str(raised.exception), label)

    def test_template_slots_are_strict(self):
        self.assertEqual(fill_template("a {{x}} b", {"x": "1"}, "t"), "a 1 b")
        with self.assertRaises(RenderError):
            fill_template("a {{x}} {{y}}", {"x": "1"}, "t")
        with self.assertRaises(RenderError):
            fill_template("a {{x}}", {"x": "1", "z": "2"}, "t")
        with self.assertRaises(RenderError):
            fill_template("a {{X y}}", {}, "t")


if __name__ == "__main__":
    unittest.main()
