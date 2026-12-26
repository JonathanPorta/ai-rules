"""Routing contract (AC4): trace instructions from each entry point.

The scenario matrix is checked by following the generated text the way an
agent would: entry point, then dispatcher, then route file, then the files the
route loads. A passing test shows the instructions reach the right route; it
does not show how every model behaves. Read the generated text as well.
"""

from __future__ import annotations

import json
import re
import unittest

from ai_rules_generator import routes as route_model
from ai_rules_generator.catalog import load_catalog
from ai_rules_generator.filemap import render_block_text
from ai_rules_generator.render import render
from tests.generator import render_support as rs

ROOT = rs.ROOT
G = rs.GENERATED
DISPATCHER = G + "/AGENTS.md"

# How the dispatcher words each access context (hand-written, independent).
CONTEXT_PHRASE = {
    "review": "Reviewing a pull request",
    "shared-local": "shared with a person or a sync tool",
    "remote-github": "remotely through GitHub",
    "other": "isolated local clone",
}
ENTRY_POINTS = {
    "root": "AGENTS.md",
    "claude": "CLAUDE.md",
    "copilot": ".github/copilot-instructions.md",
}


class Trace:
    def __init__(self, route, file, text, allowed, prohibited, evidence, loaded, conditions):
        self.route = route
        self.file = file
        self.text = text
        self.allowed = allowed
        self.prohibited = prohibited
        self.evidence = evidence
        self.loaded = loaded
        self.conditions = conditions


def route_text():
    with open(str(ROOT / "generator" / "templates" / "route-text.json"), encoding="utf-8") as handle:
        return json.load(handle)


def entry_text(filemap, entry):
    node = filemap[ENTRY_POINTS[entry] if entry in ENTRY_POINTS else entry]
    return node.new_file_prefix + render_block_text(node) if node.kind == "block" else node.content.decode("utf-8")


def dispatcher_rows(filemap):
    text = filemap[DISPATCHER].content.decode("utf-8")
    return [line for line in text.split("\n") if line.startswith("|")]


def trace(filemap, entry, context):
    """Follow entry point -> dispatcher -> routes.json -> route file -> loaded files."""
    first = entry_text(filemap, entry)
    assert ".ai-rules-generated/AGENTS.md" in first, "entry point %s does not lead to the dispatcher" % entry
    assert ".ai-rules-generated/rules/" not in first, "entry point %s goes straight into the rule set" % entry
    rows = [r for r in dispatcher_rows(filemap) if CONTEXT_PHRASE[context] in r]
    assert len(rows) == 1, "dispatcher has no single row for %s" % context
    linked = re.search(r"\]\((routes/[^)]+)\)", rows[0]).group(1)
    document = json.loads(filemap[G + "/routes.json"].content.decode("utf-8"))
    route_id = document["contexts"][context]["route"]
    route = document["routes"][route_id]
    assert route["file"] == linked, "dispatcher row and routes.json disagree: %s vs %s" % (linked, route["file"])
    pieces = []
    for rel in route["loaded_files"]:
        pieces.append(filemap[G + "/" + rel].content.decode("utf-8"))
    return Trace(route_id, route["file"], "\n".join(pieces), route["allowed"], route["prohibited"],
                 route["required_evidence"], route["loaded_files"], route["conditions"])


class RouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog(ROOT)
        cls.vault = render(cls.catalog, ROOT, rs.resolved_config("vault"))
        cls.default = render(cls.catalog, ROOT, rs.make_config())
        # Only the two workflow settings differ from the defaults, so 10, 12 and design stay on.
        cls.workflow_only = render(
            cls.catalog, ROOT, rs.make_config(shared_local="edit-only", remote_github="pull-request"))

    def doc(self, filemap):
        return json.loads(filemap[G + "/routes.json"].content.decode("utf-8"))

    # (a) confirmed shared checkout -------------------------------------------

    def test_shared_checkout_is_edit_only_from_every_entry_point(self):
        for entry in ENTRY_POINTS:
            t = trace(self.vault, entry, "shared-local")
            self.assertEqual(t.route, "shared-local-edit-only")
            self.assertEqual(t.loaded, ["routes/shared-local-edit-only.md"])
            self.assertEqual(
                sorted(t.allowed),
                sorted(["read.relevant-context", "edit.requested-text", "git.read-only-inspect",
                        "report.in-response", "ask.clarifying-question"]),
            )
            for action in ("git.stage", "git.commit", "git.branch.create", "git.branch.switch",
                           "git.checkout", "git.stash", "git.reset", "git.pull", "git.merge",
                           "git.rebase", "git.push", "git.force-push", "remote.pr.create",
                           "remote.pr.update", "remote.default-branch.write",
                           "artifact.task-file", "artifact.session-state", "artifact.prd",
                           "artifact.workflow-file", "edit.unrelated-content", "load.role",
                           "load.skill", "load.standard-workflow"):
                self.assertIn(action, t.prohibited)
            self.assertEqual(t.conditions, {})

    def test_edit_only_text_reads_as_required(self):
        t = trace(self.vault, "root", "shared-local")
        text = t.text
        for phrase in (
            "Edit the requested text in place and stop.",
            "The sync tool owns automatic commits and sync.",
            "Read only the context relevant to the request.",
            "Re-read each file immediately before you write to it.",
            "Verify the edit in place",
            "Report the changed notes in your response, then stop.",
            "Do not stage changes.", "Do not commit.", "Do not create a branch.",
            "Do not switch branches.", "Do not run checkout.", "Do not stash.", "Do not pull.",
            "Do not push.", "Do not open a pull request.", "Do not create task files.",
            "Do not create or update session-state files.",
            "Edits by other people and edits made while you work stay intact.",
            "Never revert, reformat or clean up content you were not asked to change.",
            "Read-only inspection must not change repository state.",
            "stop and say what is needed", "Do not switch routes and do not fall back on your own.",
            "grants no publication authority", "Publication stays governed by Rule 09",
            "cannot enforce Git permissions",
            "Do not load roles, skills or the standard workflow",
            "State that nothing else was touched.",
            "Re-read the edited region after writing",
        ):
            self.assertIn(phrase, text)
        self.assertNotRegex(text, r"(?<![\w.-])(?:rules|agents|skills|templates)/")
        self.assertEqual(re.findall(r"\]\(([^)]*)\)", text), ["../AGENTS.md"])
        self.assertNotIn("Rule 09](", text)

    # (b) only the workflow settings changed -----------------------------------

    def test_workflow_settings_alone_protect_the_shared_checkout(self):
        a = trace(self.vault, "root", "shared-local")
        b = trace(self.workflow_only, "root", "shared-local")
        self.assertEqual(b.route, "shared-local-edit-only")
        self.assertEqual((a.allowed, a.prohibited, a.evidence), (b.allowed, b.prohibited, b.evidence))
        self.assertEqual(self.vault[G + "/routes/shared-local-edit-only.md"].content,
                         self.workflow_only[G + "/routes/shared-local-edit-only.md"].content)
        # 10, 12 and design really are enabled in this variant, and the route ignores them.
        ids = {p for p in self.workflow_only}
        for path in (G + "/rules/10-branch-pr-commit-conventions.md",
                     G + "/rules/12-human-copyable-outputs.md",
                     G + "/rules/design/37-accessibility-and-legibility.md"):
            self.assertIn(path, ids)
        self.assertEqual(b.loaded, ["routes/shared-local-edit-only.md"])
        for fragment in ("10-branch", "12-human", "design", "Design"):
            self.assertNotIn(fragment, b.text)

    # (c) GitHub connector without a clone -------------------------------------

    def test_connector_without_clone_uses_task_branch_and_pr(self):
        for entry in ENTRY_POINTS:
            t = trace(self.vault, entry, "remote-github")
            self.assertEqual(t.route, "remote-github-pull-request")
            for action in ("remote.branch.create", "remote.pr.create", "remote.pr.update"):
                self.assertIn(action, t.allowed)
                self.assertEqual(t.conditions[action], "rule-09-authorization")
            for action in ("remote.default-branch.write", "git.push.default-branch", "remote.merge",
                           "git.force-push", "artifact.task-file", "artifact.session-state"):
                self.assertIn(action, t.prohibited)
            self.assertIn("rules/09-git-and-publication-boundaries.md", t.loaded)
            self.assertIn("task branch", t.text)
            self.assertIn("Do not write to the default branch.", t.text)
            self.assertIn("Do not merge a pull request.", t.text)

    def test_remote_route_delivers_the_requested_notes_and_bars_workflow_artifacts(self):
        # The vault request is "add this decision to the meeting notes": the
        # notes are the content of the pull request, never a prohibited artifact.
        text = entry_text(self.vault, G + "/routes/remote-github-pull-request.md")
        self.assertIn("The files the request asks you to change, including notes, are the content of the "
                      "pull request.", text)
        self.assertIn("Add no task, session-state or planning files of your own.", text)
        self.assertIn("Files the request asks you to change are not workflow artifacts.", text)
        self.assertIn("Do not create task files.", text)
        self.assertIn("Do not create or update session-state files.", text)
        for forbidden in ("note files to the repository", "such as plans, notes or checklists"):
            self.assertNotIn(forbidden, text)

    # credential boundary on every route ---------------------------------------

    def test_credential_boundary_precedes_route_selection_in_every_dispatcher(self):
        for name, filemap in (("vault", self.vault), ("default", self.default),
                              ("workflow-only", self.workflow_only)):
            with self.subTest(config=name):
                text = entry_text(filemap, G + "/AGENTS.md")
                boundary = text.index("**Secret setup is human-run.**")
                self.assertLess(boundary, text.index("## Choose the route"))
                self.assertIn("follow [Rule 07](rules/07-command-surface.md#secret-management)", text)
                self.assertIn("Only an explicit, scoped request can delegate rotation or revocation.", text)
                self.assertIn("including the review route and any route that loads no rule files", text)
                self.assertIn(G + "/rules/07-command-surface.md", filemap)
                self.assertEqual(self.doc(filemap)["selection"]["credential_boundary"],
                                 "rules/07-command-surface.md#secret-management")

    def test_both_vault_routes_keep_secret_setup_with_the_human(self):
        for route in ("shared-local-edit-only", "remote-github-pull-request"):
            with self.subTest(route=route):
                text = entry_text(self.vault, G + "/routes/%s.md" % route)
                self.assertIn("Secret setup is human-run", text)
                self.assertIn("Initial setup, key issuance, grants and retries belong to the human operator."
                              if route != "shared-local-edit-only" else
                              "initial setup, key issuance, grants and retries belong to the human operator.", text)
                self.assertIn("can be delegated only by explicit owner instruction for that operation, "
                              "target and environment", text)
                self.assertIn("Never ask for values or put them in instructions.", text)
        edit_only = entry_text(self.vault, G + "/routes/shared-local-edit-only.md")
        # Still complete on its own, and ordinary text edits still work.
        self.assertEqual(self.doc(self.vault)["routes"]["shared-local-edit-only"]["loaded_files"],
                         ["routes/shared-local-edit-only.md"])
        self.assertIn("Ordinary requested text edits are unaffected.", edit_only)
        self.assertIn("Edit only the requested text, in the requested file or files, in place.", edit_only)
        remote = entry_text(self.vault, G + "/routes/remote-github-pull-request.md")
        self.assertIn("(../rules/07-command-surface.md#secret-management)", remote)
        # The remote route does not pull in the whole command-surface rule.
        self.assertNotIn("rules/07-command-surface.md",
                         self.doc(self.vault)["routes"]["remote-github-pull-request"]["loaded_files"])

    # (d) remote runner with a clone and an existing PR ------------------------

    def test_runner_with_clone_updates_the_existing_pr_and_is_never_draft(self):
        t = trace(self.vault, "claude", "remote-github")
        self.assertIn("remote.pr.update", t.allowed)
        self.assertIn("remote.pr.duplicate", t.prohibited)
        self.assertIn("pr.mark-ready", t.allowed)
        self.assertNotIn("pr.mark-ready", t.prohibited)
        text = t.text
        self.assertIn("Reuse the existing task branch and pull request when one exists", text)
        self.assertIn("never open a duplicate", text)
        self.assertIn("Open the pull request ready for review, unless the user explicitly asked for a draft", text)
        self.assertIn("unless the user explicitly asked for a draft of that pull request", text)
        self.assertNotIn("draft-only", text)
        self.assertIn("includes a runner with its own clone", text.replace("That includes", "includes"))
        cloud = self.vault[G + "/agents/implementer-cloud.agent.md"].content.decode("utf-8")
        self.assertIn("keep this profile's restrictions", cloud)

    def test_pr_state_rule_limits_agent_holds_and_keeps_mandatory_gates(self):
        for filemap in (self.vault, self.default):
            rule = " ".join(
                filemap[G + "/rules/09-git-and-publication-boundaries.md"].content.decode("utf-8").split())
            self.assertIn("limits only what an agent may apply to park a pull request", rule)
            self.assertIn("A failed or missing required check, requested changes", rule)
            self.assertIn("still block the merge exactly as before", rule)
            self.assertIn("never bypasses, waives or overrides one", rule)

    # (e) authority absent ------------------------------------------------------

    def test_missing_publication_authority_is_named_never_bypassed(self):
        t = trace(self.vault, "copilot", "remote-github")
        text = t.text
        self.assertIn("ask for the missing authority without falling back to a direct write", text)
        self.assertIn("Name the blocked action and the authority it needs.", text)
        self.assertIn("Make no remote change.", text)
        self.assertIn("Do not edit the shared checkout instead.", text)
        self.assertIn("Do not edit the shared checkout as a substitute for the pull request.", text)
        self.assertIn("ask.missing-authority", t.allowed)
        self.assertIn("remote.write-without-authority", t.prohibited)
        self.assertIn("edit.shared-checkout", t.prohibited)
        self.assertIn("evidence.authority-source-or-missing", t.evidence)
        self.assertNotIn("edit.requested-text", t.allowed)
        self.assertIn("Rule 09", text)
        self.assertIn("../rules/09-git-and-publication-boundaries.md", text)

    # (f) ambiguity ---------------------------------------------------------------

    def test_ambiguous_context_inspects_only_and_asks(self):
        for filemap in (self.vault, self.workflow_only):
            text = filemap[DISPATCHER].content.decode("utf-8")
            self.assertIn("inspect only and ask one targeted question before writing anything", text)
            self.assertIn("Do not guess", text)
            self.assertIn("platform name, a `.git` directory, the branch, or the machine that generated", text)
            document = self.doc(filemap)
            self.assertIsNone(document["contexts"]["ambiguous"]["route"])
            self.assertEqual(document["contexts"]["ambiguous"]["behavior"], "inspect-only-ask-one-question")
            self.assertTrue(document["contexts"]["ambiguous"]["blocks"])
        for entry in ENTRY_POINTS:
            self.assertIn("inspect only and ask one targeted question",
                          entry_text(self.vault, entry) if entry == "root" else
                          entry_text(self.vault, "root"))
        # With the defaults every non-review context resolves to one file, so ambiguity among
        # them does not block; the dispatcher says so.
        default_doc = self.doc(self.default)
        self.assertFalse(default_doc["contexts"]["ambiguous"]["blocks"])
        self.assertIn("ambiguity among them does not block",
                      self.default[DISPATCHER].content.decode("utf-8"))

    # (g) ordinary work and review ------------------------------------------------

    def test_isolated_clone_is_standard_and_review_is_review(self):
        for filemap in (self.vault, self.default):
            other = trace(filemap, "root", "other")
            self.assertEqual((other.route, other.file), ("standard", "routes/standard.md"))
            review = trace(filemap, "claude", "review")
            self.assertEqual((review.route, review.file), ("review", "routes/review.md"))
            self.assertEqual(review.loaded[:2], ["routes/review.md", "agents/reviewer.md"])
            self.assertIn("rules/09-git-and-publication-boundaries.md", review.loaded)
            for action in ("edit.implementation", "git.commit", "git.stage", "remote.pr.create"):
                self.assertIn(action, review.prohibited)
            self.assertIn("Only check enabled rules. No authoring, commit or PR-creation duties.", review.text)
            for text in (other.text, review.text):
                lowered = text.lower()
                self.assertNotIn("edit-only", lowered)
                self.assertNotIn("sync tool owns", lowered)
                self.assertNotIn("edit the requested text in place and stop", lowered)
        text = self.vault[DISPATCHER].content.decode("utf-8")
        self.assertIn("An ordinary isolated local clone is not the shared checkout. "
                      "Never apply the shared-checkout exception to an ordinary isolated clone.", text)
        self.assertIn("A remote runner can have its own clone and still follow the remote route.", text)

    def test_review_loads_rule_10_only_when_enabled(self):
        with_10 = trace(self.default, "root", "review")
        self.assertIn("rules/10-branch-pr-commit-conventions.md", with_10.loaded)
        without = render(self.catalog, ROOT, rs.make_config(
            rules_off=["branch-pr-commit-conventions", "human-copyable-outputs"]))
        t = trace(without, "root", "review")
        self.assertNotIn("rules/10-branch-pr-commit-conventions.md", t.loaded)
        self.assertIn("No optional rules are enabled for this repository.", t.text)

    def test_default_contexts_all_resolve_to_standard(self):
        document = self.doc(self.default)
        self.assertEqual(
            {k: v["route"] for k, v in document["contexts"].items() if k != "ambiguous"},
            {"review": "review", "shared-local": "standard", "remote-github": "standard", "other": "standard"},
        )
        self.assertEqual(sorted(document["routes"]), ["review", "standard"])
        for name in ("shared-local", "remote-github"):
            self.assertEqual(trace(self.default, "root", name).route, "standard")
        self.assertNotIn(G + "/routes/shared-local-edit-only.md", self.default)
        self.assertNotIn(G + "/routes/remote-github-pull-request.md", self.default)

    # structure -----------------------------------------------------------------------

    def test_routes_json_shape(self):
        document = self.doc(self.vault)
        self.assertEqual(document["version"], 1)
        self.assertEqual(sorted(document["routes"]),
                         ["remote-github-pull-request", "review", "shared-local-edit-only", "standard"])
        self.assertEqual(
            document["contexts"]["shared-local"], {"workflow": "edit-only", "route": "shared-local-edit-only"})
        self.assertEqual(
            document["contexts"]["remote-github"],
            {"workflow": "pull-request", "route": "remote-github-pull-request"})
        self.assertEqual(document["contexts"]["review"], {"route": "review"})
        self.assertEqual(document["contexts"]["other"], {"route": "standard"})
        for key in ("by", "use", "never_use"):
            self.assertIn(key, document["selection"])
        for needle in ("platform name", "git directory", "branch", "machine that generated the files"):
            self.assertIn(needle, document["selection"]["never_use"])
        for route_id, route in document["routes"].items():
            for key in ("file", "allowed", "prohibited", "required_evidence", "loaded_files"):
                self.assertIn(key, route, route_id)
            self.assertEqual(route["loaded_files"][0], route["file"])
            self.assertEqual(set(route["allowed"]) & set(route["prohibited"]), set(), route_id)
            for action in route["allowed"] + route["prohibited"]:
                self.assertIn(action, route_model.ACTIONS)
            for item in route["required_evidence"]:
                self.assertIn(item, route_model.EVIDENCE)
        standard = document["routes"]["standard"]
        self.assertEqual(standard["loaded_files"][0], "routes/standard.md")
        self.assertIn("rules/05-task-execution.md", standard["loaded_files"])
        self.assertNotIn("rules/design/37-accessibility-and-legibility.md", standard["loaded_files"])
        self.assertEqual(standard["on_demand_files"], [])  # design is off in the vault

    def test_conditions_in_json_match_the_prose(self):
        route = self.doc(self.vault)["routes"]["remote-github-pull-request"]
        for action in ("remote.branch.create", "git.commit.task-branch", "git.push.task-branch",
                       "remote.pr.create", "remote.pr.update", "pr.mark-ready"):
            self.assertEqual(route["conditions"][action], "rule-09-authorization", action)
        self.assertEqual(route["prohibited_conditions"], {})
        review = self.doc(self.vault)["routes"]["review"]
        self.assertEqual(review["prohibited_conditions"], {"review.submit": "without-direct-authorization"})
        for action in route["conditions"]:
            self.assertIn(action, route["allowed"])
        text = self.vault[G + "/routes/remote-github-pull-request.md"].content.decode("utf-8")
        self.assertEqual(text.count("Only within the publication authority granted under Rule 09."), 5 + 1)

    def test_dispatcher_lists_are_scoped_to_standard_and_review(self):
        for filemap in (self.default, self.workflow_only):
            text = filemap[DISPATCHER].content.decode("utf-8")
            self.assertIn("apply to the standard and review routes. Every other route loads just the files it names.", text)
            self.assertIn("On the standard and review routes, these rules are required", text)

    def test_prose_lists_and_json_cannot_drift(self):
        sentences = route_text()
        document = self.doc(self.vault)
        for route_id in ("shared-local-edit-only", "remote-github-pull-request", "review"):
            route = document["routes"][route_id]
            text = self.vault[G + "/" + route["file"]].content.decode("utf-8")
            allowed = re.search(r"## Allowed\n\n(.*?)\n\n## ", text, re.S).group(1).split("\n")
            prohibited = re.search(r"## Prohibited\n\n(.*?)\n\n## ", text, re.S).group(1).split("\n")
            self.assertEqual(len(allowed), len(route["allowed"]), route_id)
            self.assertEqual(len(prohibited), len(route["prohibited"]), route_id)
            for line, action in zip(prohibited, route["prohibited"]):
                self.assertEqual(line, "- " + sentences["actions"][action]["prohibited"])
            for line, action in zip(allowed, route["allowed"]):
                self.assertTrue(line.startswith("- " + sentences["actions"][action]["allowed"]), line)

    def test_every_vocabulary_id_has_text_and_no_orphans(self):
        sentences = route_text()
        self.assertEqual(sorted(sentences["actions"]), sorted(route_model.ACTIONS))
        self.assertEqual(sorted(sentences["evidence"]), sorted(route_model.EVIDENCE))

    def test_route_text_check_flags_gaps(self):
        routes = route_model.build_routes(self.catalog, rs.resolved_config("vault"))
        sentences = route_text()
        del sentences["actions"]["git.commit"]["prohibited"]
        problems = route_model.check_route_text(sentences, routes)
        self.assertTrue([p for p in problems if "git.commit" in p])

    def test_every_entry_point_leads_to_the_dispatcher_first(self):
        fm = render(self.catalog, ROOT, rs.make_config(platforms=rs.ALL_PLATFORMS))
        for path in ("AGENTS.md", "CLAUDE.md", ".github/copilot-instructions.md",
                     ".cursor/rules/ai-rules.mdc", ".windsurf/rules/ai-rules.md"):
            text = entry_text(fm, path)
            self.assertIn(".ai-rules-generated/AGENTS.md", text, path)
            self.assertNotIn(".ai-rules-generated/rules/", text, path)
            self.assertNotIn("all referenced rule files", text, path)
            self.assertNotIn(".ai-rules/", text, path)
        root = entry_text(fm, "AGENTS.md")
        for route in ("routes/review.md", "routes/standard.md"):
            self.assertIn(".ai-rules-generated/" + route, root)
        self.assertEqual(root.count("ai-rules:generated:begin"), 1)

    def test_remote_reader_finds_the_routing_decision_in_root_block(self):
        text = entry_text(self.vault, "root")
        self.assertIn(".ai-rules-generated/routes/shared-local-edit-only.md", text)
        self.assertIn(".ai-rules-generated/routes/remote-github-pull-request.md", text)
        self.assertIn("Do not guess from the platform name", text)
        self.assertIn("inspect only and ask one targeted question", text)
        self.assertIn("Rule 09 still controls publication authority on every route.", text)
        self.assertIn("cannot enforce Git permissions", text)


if __name__ == "__main__":
    unittest.main()
