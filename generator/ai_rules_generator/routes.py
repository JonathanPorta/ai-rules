"""The route model as data.

A route is the instruction set an agent follows for one kind of access to the
repository. This module holds, as plain data, the fixed action vocabulary, the
per-workflow route definitions, the context-to-route selection and the files
each route loads. ``render`` turns it into ``routes.json``, the dispatcher
table and the Allowed and Prohibited lists of each route file, so the prose
and the machine-readable mapping cannot drift apart. Human sentences for each
action id live in ``generator/templates/route-text.json``.

Public API::

    ACTIONS, EVIDENCE                 -- the fixed vocabularies
    selected_rule_ids(catalog, config) -> set of selected rule ids
    build_routes(catalog, config)      -> OrderedDict[route id -> Route]
    select_contexts(config)            -> OrderedDict[context -> dict]
    routes_document(catalog, config)   -> the routes.json object
    check_route_text(text, routes)     -> problems (vocabulary coverage)
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .catalog import Catalog, Rule

ROUTES_VERSION = 1

# Fixed action vocabulary. Ids are stable public identifiers.
ACTIONS: Tuple[str, ...] = (
    "read.relevant-context",
    "edit.requested-text",
    "edit.unrelated-content",
    "edit.scoped-diff",
    "edit.implementation",
    "edit.shared-checkout",
    "report.in-response",
    "report.in-pr",
    "ask.clarifying-question",
    "ask.missing-authority",
    "check.run-validation",
    "git.read-only-inspect",
    "git.stage",
    "git.commit",
    "git.commit.task-branch",
    "git.branch.create",
    "git.branch.switch",
    "git.checkout",
    "git.stash",
    "git.reset",
    "git.pull",
    "git.merge",
    "git.rebase",
    "git.push",
    "git.push.task-branch",
    "git.push.default-branch",
    "git.force-push",
    "remote.branch.create",
    "remote.pr.create",
    "remote.pr.update",
    "remote.pr.duplicate",
    "remote.default-branch.write",
    "remote.merge",
    "remote.write-without-authority",
    "pr.mark-ready",
    "review.report-findings",
    "review.submit",
    "artifact.task-file",
    "artifact.session-state",
    "artifact.prd",
    "artifact.workflow-file",
    "load.role",
    "load.skill",
    "load.standard-workflow",
)

EVIDENCE: Tuple[str, ...] = (
    "evidence.reread-edited-region",
    "evidence.report-file-and-change",
    "evidence.nothing-else-touched",
    "evidence.pr-scoped-diff",
    "evidence.pr-validation-output",
    "evidence.pr-progress-recorded",
    "evidence.authority-source-or-missing",
    "evidence.validation-output",
    "evidence.acceptance-mapping",
    "evidence.finding-cites-requirement",
    "evidence.independently-reproduced",
)

CONDITIONS: Tuple[str, ...] = ("rule-09-authorization",)
# Conditions under which an action is prohibited (it is otherwise not prohibited).
PROHIBITED_CONDITIONS: Tuple[str, ...] = ("draft-only-adapter", "without-direct-authorization")

ROUTE_ORDER: Tuple[str, ...] = (
    "review",
    "shared-local-edit-only",
    "remote-github-pull-request",
    "standard",
)

CONTEXT_ORDER: Tuple[str, ...] = ("review", "shared-local", "remote-github", "other")

REQUIRED_SECTION = "required"


@dataclass(frozen=True)
class Route:
    id: str
    file: str
    title: str
    workflow: Optional[str]
    allowed: Tuple[str, ...]
    prohibited: Tuple[str, ...]
    required_evidence: Tuple[str, ...]
    loaded_files: Tuple[str, ...]
    conditions: Dict[str, str] = field(default_factory=dict)
    prohibited_conditions: Dict[str, str] = field(default_factory=dict)
    on_demand_files: Tuple[str, ...] = ()

    def to_json(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "file": self.file,
            "title": self.title,
            "workflow": self.workflow,
            "allowed": list(self.allowed),
            "conditions": dict(sorted(self.conditions.items())),
            "prohibited": list(self.prohibited),
            "prohibited_conditions": dict(sorted(self.prohibited_conditions.items())),
            "required_evidence": list(self.required_evidence),
            "loaded_files": list(self.loaded_files),
        }
        if self.id == "standard":
            data["on_demand_files"] = list(self.on_demand_files)
        return data


def rule_selected(catalog: Catalog, config: Dict[str, Any], rule: Rule) -> bool:
    """Invariants are always selected; others follow the normalized config."""
    if not rule.selectable:
        return True
    rules_cfg = config.get("rules", {}) or {}
    if rule.id in rules_cfg:
        return bool(rules_cfg[rule.id])
    default = rule.default
    if isinstance(default, dict) and "inherit" in default:
        node: Any = config
        for part in str(default["inherit"]).split("."):
            node = node.get(part) if isinstance(node, dict) else None
        return True if node is None else bool(node)
    return bool(default)


def selected_rules(catalog: Catalog, config: Dict[str, Any]) -> List[Rule]:
    return [rule for rule in catalog.rules if rule_selected(catalog, config, rule)]


def selected_rule_ids(catalog: Catalog, config: Dict[str, Any]) -> set:
    return {rule.id for rule in selected_rules(catalog, config)}


def _rule_path(catalog: Catalog, rule_id: str) -> str:
    return catalog.rule_by_id(rule_id).source


def _convention_files(catalog: Catalog, config: Dict[str, Any]) -> List[str]:
    files = [_rule_path(catalog, "git-and-publication-boundaries")]
    if "branch-pr-commit-conventions" in selected_rule_ids(catalog, config):
        files.append(_rule_path(catalog, "branch-pr-commit-conventions"))
    return files


def build_routes(catalog: Catalog, config: Dict[str, Any]) -> "OrderedDict[str, Route]":
    """Every route available for ``config``, in dispatcher order.

    The edit-only and pull-request routes exist only when configured.
    """
    workflows = config.get("workflows", {}) or {}
    selected = selected_rules(catalog, config)
    routes: "OrderedDict[str, Route]" = OrderedDict()

    routes["review"] = Route(
        id="review",
        file="routes/review.md",
        title="Review",
        workflow=None,
        allowed=(
            "read.relevant-context",
            "git.read-only-inspect",
            "check.run-validation",
            "review.report-findings",
            "ask.clarifying-question",
        ),
        prohibited=(
            "edit.implementation",
            "git.stage",
            "git.commit",
            "git.push",
            "remote.pr.create",
            "remote.merge",
            "review.submit",
            "artifact.task-file",
            "artifact.session-state",
            "artifact.prd",
        ),
        required_evidence=(
            "evidence.finding-cites-requirement",
            "evidence.independently-reproduced",
        ),
        loaded_files=tuple(
            ["routes/review.md", "agents/reviewer.md"] + _convention_files(catalog, config)
        ),
        prohibited_conditions={"review.submit": "without-direct-authorization"},
    )

    if workflows.get("shared-local") == "edit-only":
        routes["shared-local-edit-only"] = Route(
            id="shared-local-edit-only",
            file="routes/shared-local-edit-only.md",
            title="Shared checkout, edit only",
            workflow="edit-only",
            allowed=(
                "read.relevant-context",
                "edit.requested-text",
                "git.read-only-inspect",
                "report.in-response",
                "ask.clarifying-question",
            ),
            prohibited=(
                "edit.unrelated-content",
                "artifact.task-file",
                "artifact.session-state",
                "artifact.prd",
                "artifact.workflow-file",
                "git.stage",
                "git.commit",
                "git.branch.create",
                "git.branch.switch",
                "git.checkout",
                "git.stash",
                "git.reset",
                "git.pull",
                "git.merge",
                "git.rebase",
                "git.push",
                "git.force-push",
                "remote.pr.create",
                "remote.pr.update",
                "remote.default-branch.write",
                "remote.merge",
                "load.role",
                "load.skill",
                "load.standard-workflow",
            ),
            required_evidence=(
                "evidence.reread-edited-region",
                "evidence.report-file-and-change",
                "evidence.nothing-else-touched",
            ),
            loaded_files=("routes/shared-local-edit-only.md",),
        )

    if workflows.get("remote-github") == "pull-request":
        routes["remote-github-pull-request"] = Route(
            id="remote-github-pull-request",
            file="routes/remote-github-pull-request.md",
            title="Remote GitHub, pull request",
            workflow="pull-request",
            allowed=(
                "read.relevant-context",
                "git.read-only-inspect",
                "edit.scoped-diff",
                "check.run-validation",
                "remote.branch.create",
                "git.commit.task-branch",
                "git.push.task-branch",
                "remote.pr.create",
                "remote.pr.update",
                "report.in-pr",
                "ask.missing-authority",
                "ask.clarifying-question",
            ),
            prohibited=(
                "remote.default-branch.write",
                "git.push.default-branch",
                "remote.merge",
                "git.force-push",
                "remote.pr.duplicate",
                "pr.mark-ready",
                "edit.shared-checkout",
                "remote.write-without-authority",
                "artifact.task-file",
                "artifact.session-state",
                "artifact.prd",
                "artifact.workflow-file",
            ),
            required_evidence=(
                "evidence.pr-scoped-diff",
                "evidence.pr-validation-output",
                "evidence.pr-progress-recorded",
                "evidence.authority-source-or-missing",
            ),
            loaded_files=tuple(
                ["routes/remote-github-pull-request.md"] + _convention_files(catalog, config)
            ),
            conditions={
                "remote.branch.create": "rule-09-authorization",
                "git.commit.task-branch": "rule-09-authorization",
                "git.push.task-branch": "rule-09-authorization",
                "remote.pr.create": "rule-09-authorization",
                "remote.pr.update": "rule-09-authorization",
            },
            prohibited_conditions={"pr.mark-ready": "draft-only-adapter"},
        )

    required = [r.source for r in selected if not r.selectable]
    optional = [r.source for r in selected if r.selectable and r.group == "optional"]
    design = [r.source for r in selected if r.selectable and r.group == "design"]
    routes["standard"] = Route(
        id="standard",
        file="routes/standard.md",
        title="Standard authoring",
        workflow="standard",
        allowed=(
            "read.relevant-context",
            "git.read-only-inspect",
            "edit.implementation",
            "check.run-validation",
            "artifact.task-file",
            "artifact.session-state",
            "artifact.prd",
            "git.stage",
            "git.commit",
            "git.branch.create",
            "git.push",
            "remote.pr.create",
            "remote.merge",
            "report.in-response",
            "ask.clarifying-question",
        ),
        prohibited=(),
        required_evidence=(
            "evidence.validation-output",
            "evidence.acceptance-mapping",
        ),
        loaded_files=tuple(["routes/standard.md"] + required + optional),
        conditions={
            "git.push": "rule-09-authorization",
            "remote.pr.create": "rule-09-authorization",
            "remote.merge": "rule-09-authorization",
        },
        on_demand_files=tuple(design),
    )
    return routes


def select_contexts(config: Dict[str, Any]) -> "OrderedDict[str, Dict[str, Any]]":
    """Access context -> route, from the workflow settings."""
    workflows = config.get("workflows", {}) or {}
    shared = workflows.get("shared-local", "standard")
    remote = workflows.get("remote-github", "standard")
    contexts: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    contexts["review"] = {"route": "review"}
    contexts["shared-local"] = {
        "workflow": shared,
        "route": "shared-local-edit-only" if shared == "edit-only" else "standard",
    }
    contexts["remote-github"] = {
        "workflow": remote,
        "route": "remote-github-pull-request" if remote == "pull-request" else "standard",
    }
    contexts["other"] = {"route": "standard"}
    return contexts


def distinct_routes(config: Dict[str, Any]) -> List[str]:
    seen: List[str] = []
    for context in select_contexts(config).values():
        if context["route"] not in seen:
            seen.append(context["route"])
    return seen


def ambiguity_blocks(config: Dict[str, Any]) -> bool:
    """Whether ambiguity among the non-review contexts can change the route."""
    routes = {
        context["route"]
        for name, context in select_contexts(config).items()
        if name != "review"
    }
    return len(routes) > 1


def routes_document(catalog: Catalog, config: Dict[str, Any]) -> Dict[str, Any]:
    routes = build_routes(catalog, config)
    contexts = select_contexts(config)
    document: Dict[str, Any] = {
        "version": ROUTES_VERSION,
        "entry": "AGENTS.md",
        "selection": {
            "by": "how the agent accesses the repository at task time",
            "use": ["explicit runner context", "clear user instruction"],
            "never_use": [
                "platform name",
                "git directory",
                "branch",
                "machine that generated the files",
            ],
            "apply_before": ["role", "adapter", "skill"],
            "git_permissions_enforced_by_instructions": False,
            "publication_authority": "rules/09-git-and-publication-boundaries.md",
            "credential_boundary": "rules/07-command-surface.md#secret-management",
        },
        "contexts": dict(contexts),
        "routes": {route_id: route.to_json() for route_id, route in routes.items()},
    }
    document["contexts"]["ambiguous"] = {
        "route": None,
        "behavior": "inspect-only-ask-one-question",
        "applies_when": "possible routes differ",
        "proceeds_when_routes_identical": True,
        "blocks": ambiguity_blocks(config),
    }
    return document


def check_route_text(texts: Dict[str, Any], routes: "OrderedDict[str, Route]") -> List[str]:
    """Every action and evidence id used by a route has a sentence of the right kind."""
    problems: List[str] = []
    actions = texts.get("actions", {})
    evidence = texts.get("evidence", {})
    for route in routes.values():
        for action in route.allowed:
            if action not in ACTIONS:
                problems.append("route %s: unknown action id %s" % (route.id, action))
            elif not actions.get(action, {}).get("allowed"):
                problems.append("route %s: no allowed sentence for %s" % (route.id, action))
        for action in route.prohibited:
            if action not in ACTIONS:
                problems.append("route %s: unknown action id %s" % (route.id, action))
            elif not actions.get(action, {}).get("prohibited"):
                problems.append("route %s: no prohibited sentence for %s" % (route.id, action))
        for item in route.required_evidence:
            if item not in EVIDENCE:
                problems.append("route %s: unknown evidence id %s" % (route.id, item))
            elif item not in evidence:
                problems.append("route %s: no sentence for %s" % (route.id, item))
        for action, condition in route.prohibited_conditions.items():
            if condition not in PROHIBITED_CONDITIONS:
                problems.append("route %s: unknown prohibited condition %s" % (route.id, condition))
            if action not in route.prohibited:
                problems.append("route %s: prohibited condition on allowed action %s" % (route.id, action))
        for action, condition in route.conditions.items():
            if condition not in CONDITIONS:
                problems.append("route %s: unknown condition %s" % (route.id, condition))
            if action not in route.allowed:
                problems.append("route %s: condition on non-allowed action %s" % (route.id, action))
    return problems
