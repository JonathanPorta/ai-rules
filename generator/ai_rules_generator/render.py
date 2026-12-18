"""Render a normalized config into the complete expected file map.

Pure: reads only the package root (never ``.ai-local/``, never the consumer)
and writes nothing. Identical inputs give identical bytes in any directory:
no absolute path, timestamp, host name or provenance reaches the output.

Public API::

    render(catalog, package_root, config) -> FileMap
    render_block_text(entry)              -> str
    scan_markers(package_root, catalog)   -> list of problems
    FileEntry, BlockEntry, LinkEntry, FileMap

The portable tree lives under ``.ai-rules-generated/``. Outside it the only
outputs are managed blocks in user-owned files, skill links and the native
agent link. ``render`` runs ``check_references`` and ``check_route_boundaries``
over the finished map and raises when either reports a problem, so a stale
reference or a mandated step can never be emitted.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import GENERATED_DIR
from . import routes as route_model
from .catalog import Catalog, Rule, load_catalog
from .errors import GeneratorError
from .filemap import (
    BEGIN_TEMPLATE,
    END_TEMPLATE,
    BlockEntry,
    Entry,
    FileEntry,
    FileMap,
    LinkEntry,
    begin_marker,
    end_marker,
    render_block_text,
)
from .markers import MarkerError, apply_markers
from .refcheck import check_references, check_route_boundaries, load_mandate_patterns

__all__ = [
    "BEGIN_TEMPLATE",
    "END_TEMPLATE",
    "BlockEntry",
    "FileEntry",
    "FileMap",
    "LinkEntry",
    "RenderError",
    "begin_marker",
    "end_marker",
    "render",
    "render_block_text",
    "scan_markers",
]

TEMPLATES_RELPATH = "generator/templates"
SLOT_RE = re.compile(r"\{\{([a-z_]+)\}\}")
ANY_SLOT_LIKE = re.compile(r"\{\{[^}]*\}\}")
IGNORED_NAMES = {".DS_Store", "__pycache__"}
LEGACY_ROOT_RE = re.compile(r"(?<![\w.-])\.ai-rules/(?!install\.sh|setup\.sh)")
MD_LINK_RE = re.compile(r"(\]\()([^)\s#][^)\s]*)")
ITEM_RE = re.compile(r"^\s*(?:\d+\.|-)\s+\[([^\]]+)\]\((rules/[^)\s]+)\)")
URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")

PREAMBLE_KINDS = ("standard", "review", "cloud", "skill")
REGION_IDS = (
    "numbering-comment",
    "domain-rules",
    "optional-rules",
    "reviewer-workflow-trigger",
    "cloud-root-lookup",
)


class RenderError(GeneratorError):
    """The expected file map cannot be produced, or fails its own checks."""


# ------------------------------------------------------------------ templates


class Templates:
    """Markdown/JSON templates under ``generator/templates`` with named slots."""

    def __init__(self, package_root: Path):
        self.root = Path(package_root) / TEMPLATES_RELPATH

    def text(self, name: str) -> str:
        path = self.root / name
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            raise RenderError("template %s is missing: %s" % (name, exc))

    def json(self, name: str) -> Dict[str, Any]:
        try:
            return json.loads(self.text(name))
        except ValueError as exc:
            raise RenderError("template %s is not valid JSON: %s" % (name, exc))

    def fill(self, name: str, values: Dict[str, str]) -> str:
        return fill_template(self.text(name), values, name)


def fill_template(template: str, values: Dict[str, str], name: str) -> str:
    """Substitute ``{{slot}}`` markers; an unknown or unfilled slot is an error."""
    for found in ANY_SLOT_LIKE.findall(template):
        if not SLOT_RE.fullmatch(found):
            raise RenderError("template %s: malformed slot %s" % (name, found))
    slots = SLOT_RE.findall(template)
    missing = sorted(set(slots) - set(values))
    if missing:
        raise RenderError("template %s: unfilled slot {{%s}}" % (name, missing[0]))
    unused = sorted(set(values) - set(slots))
    if unused:
        raise RenderError("template %s: no slot {{%s}} for the value supplied" % (name, unused[0]))
    return SLOT_RE.sub(lambda m: values[m.group(1)], template)


# -------------------------------------------------------------------- context


class Context:
    def __init__(self, catalog: Catalog, package_root: Path, config: Dict[str, Any]):
        self.catalog = catalog
        self.root = Path(package_root)
        self.config = config
        self.templates = Templates(self.root)
        self.texts = self.templates.json("route-text.json")
        self.selected = route_model.selected_rules(catalog, config)
        self.selected_ids = {rule.id for rule in self.selected}
        self.rule_by_source = {rule.source: rule for rule in catalog.rules}
        self.catalog_index = {rule.id: i for i, rule in enumerate(catalog.rules)}
        self.skills = bool(config.get("skills", True))
        self.platforms = list(config.get("platforms", []) or [])
        agents_cfg = config.get("agents", {}) or {}
        self.cloud = bool(agents_cfg.get("implementer-cloud", "copilot" in self.platforms))
        self.any_design = any(r.selectable and r.group == "design" for r in self.selected)
        self.routes = route_model.build_routes(catalog, config)
        self.regions = self._regions()

    # conditions -----------------------------------------------------------

    def condition(self, key: str) -> bool:
        if key.startswith("rules."):
            rule_id = key[len("rules."):]
            for rule in self.catalog.rules:
                if rule.id == rule_id:
                    return rule_id in self.selected_ids
            raise KeyError(key)
        if key == "skills":
            return self.skills
        if key == "agents.implementer-cloud":
            return self.cloud
        if key == "any-design":
            return self.any_design
        raise KeyError(key)

    # canonical AGENTS.md lists --------------------------------------------

    def agents_items(self) -> "OrderedDict[str, str]":
        """Canonical list items of AGENTS.md keyed by rule source path."""
        text = read_source_text(self.root, "AGENTS.md")
        items: "OrderedDict[str, str]" = OrderedDict()
        for line in text.split("\n"):
            match = ITEM_RE.match(line)
            if match:
                items.setdefault(match.group(2), strip_inline_markers(line))
        return items

    def selected_items(self, group: str) -> List[str]:
        items = self.agents_items()
        chosen: List[Tuple[int, str]] = []
        for source, line in items.items():
            rule = self.rule_by_source.get(source)
            if rule is None:
                raise RenderError("AGENTS.md lists %s, which the catalog does not register" % source)
            if rule.selectable and rule.group == group and rule.id in self.selected_ids:
                chosen.append((self.catalog_index[rule.id], line))
        return [line for _, line in sorted(chosen)]

    # regions ----------------------------------------------------------------

    def _regions(self) -> Dict[str, Callable[[str, bool], Optional[str]]]:
        regions = {
            "numbering-comment": lambda body, inline: "",
            "domain-rules": self._region_domain_rules,
            "optional-rules": self._region_optional_rules,
            "reviewer-workflow-trigger": self._region_reviewer_trigger,
            "cloud-root-lookup": self._region_cloud_lookup,
        }
        assert tuple(sorted(regions)) == tuple(sorted(REGION_IDS))
        return regions

    def _region_domain_rules(self, body: str, inline: bool) -> Optional[str]:
        kept: List[str] = []
        for line in body.split("\n"):
            match = ITEM_RE.match(line)
            if match:
                rule = self.rule_by_source.get(match.group(2))
                if rule is None:
                    raise RenderError("domain list names unregistered rule %s" % match.group(2))
                if rule.id not in self.selected_ids:
                    continue
            kept.append(line)
        return "\n".join(kept)

    def _region_optional_rules(self, body: str, inline: bool) -> Optional[str]:
        chosen: List[Tuple[int, str]] = []
        for line in body.split("\n"):
            match = ITEM_RE.match(line)
            if not match:
                continue
            rule = self.rule_by_source.get(match.group(2))
            if rule is None:
                raise RenderError("optional list names unregistered rule %s" % match.group(2))
            if rule.id in self.selected_ids:
                chosen.append((self.catalog_index[rule.id], line))
        items = "\n".join(line for _, line in sorted(chosen)) or self.templates.text(
            "partials/none-item.md").rstrip("\n")
        return self.templates.fill("regions/optional-rules.md", {"items": items})

    def _region_reviewer_trigger(self, body: str, inline: bool) -> Optional[str]:
        if "tdd-enforcement" in self.selected_ids:
            return None
        return self.templates.text("regions/reviewer-workflow-trigger.md").rstrip("\n")

    def _region_cloud_lookup(self, body: str, inline: bool) -> Optional[str]:
        pr = ""
        if "remote-github-pull-request" in self.routes:
            pr = self.templates.text("regions/cloud-pr-sentence.md").rstrip("\n")
        # The template ends in a single newline; the blank line that separates this region from the next heading
        # is added here so the template file itself has no blank line at its end.
        return self.templates.fill("regions/cloud-root-lookup.md", {"pr_sentence": pr}) + "\n"


# ----------------------------------------------------------------- source I/O


def read_source_bytes(root: Path, rel: str) -> bytes:
    path = root / rel
    try:
        return path.read_bytes()
    except OSError as exc:
        raise RenderError("canonical source %s cannot be read: %s" % (rel, exc))


def read_source_text(root: Path, rel: str) -> str:
    return read_source_bytes(root, rel).decode("utf-8")


def strip_inline_markers(line: str) -> str:
    from .markers import TOKEN_RE

    return TOKEN_RE.sub("", line)


def source_mode(root: Path, rel: str) -> int:
    return 0o755 if os.stat(str(root / rel)).st_mode & 0o111 else 0o644


# ---------------------------------------------------------- text transformation


def rebase_links(text: str) -> str:
    """Prefix relative Markdown link targets with ``../`` (file moved down one level)."""

    def sub(match: "re.Match[str]") -> str:
        target = match.group(2)
        if URL_RE.match(target) or target.startswith("/"):
            return match.group(0)
        return match.group(1) + "../" + target

    return MD_LINK_RE.sub(sub, text)


def retarget_root(text: str) -> str:
    """Token-level rewrite of the installed root to the generated tree."""
    return LEGACY_ROOT_RE.sub(GENERATED_DIR + "/", text)


def insert_preamble(ctx: Context, text: str, kind: str) -> str:
    texts = ctx.texts["preamble"]
    if kind == "cloud":
        key = "cloud-pr" if "remote-github-pull-request" in ctx.routes else "cloud"
    elif kind == "skill":
        key = "standard"
    else:
        key = kind
    label = "skill" if kind == "skill" else "profile"
    block = ctx.templates.fill(
        "preamble.md", {"kind": label, "scope": texts[key].replace("{kind}", label)}
    )
    if text.startswith("---\n"):
        close = text.find("\n---\n", 3)
        if close != -1:
            end = close + len("\n---\n")
            return text[:end] + "\n" + block + text[end:]
    return block + "\n" + text


def transform(ctx: Context, source: str, data: bytes, preamble: Optional[str] = None,
              rebase: bool = False) -> bytes:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    text = apply_markers(text, source, ctx.condition, ctx.regions)
    if text.endswith("\n\n") and not data.endswith(b"\n\n"):
        text = text.rstrip("\n") + "\n"  # dropping a trailing conditional item must not leave a blank line at the end
    if rebase:
        text = rebase_links(text)
    text = retarget_root(text)
    if preamble:
        text = insert_preamble(ctx, text, preamble)
    return text.encode("utf-8")


# ------------------------------------------------------------------ tree build


def _walk(root: Path, rel: str) -> List[str]:
    base = root / rel
    found: List[str] = []
    for dirpath, dirnames, filenames in os.walk(str(base)):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_NAMES)
        for name in sorted(filenames):
            if name in IGNORED_NAMES:
                continue
            full = os.path.join(dirpath, name)
            found.append(os.path.relpath(full, str(root)).replace(os.sep, "/"))
    return found


def _asset_selected(ctx: Context, asset: Dict[str, Any]) -> bool:
    depends = asset.get("depends_on", {}) or {}
    for rule_id in depends.get("rules", []) or []:
        if rule_id not in ctx.selected_ids:
            return False
    for key, wanted in (depends.get("settings", {}) or {}).items():
        if key == "skills":
            actual: Any = ctx.skills
        elif key == "agents.implementer-cloud":
            actual = ctx.cloud
        else:
            raise RenderError("asset %s depends on unsupported setting %s" % (asset.get("id"), key))
        if actual != wanted:
            return False
    if asset.get("group") == "design" and not ctx.any_design:
        return False
    return True


def _preamble_kind(dest: str) -> Optional[str]:
    if dest == "agents/reviewer.md":
        return "review"
    if dest == "agents/implementer-cloud.agent.md":
        return "cloud"
    if dest.startswith("agents/") and dest.endswith(".md"):
        return "standard"
    if re.fullmatch(r"skills/[^/]+/SKILL\.md", dest):
        return "skill"
    return None


def _asset_files(ctx: Context) -> "OrderedDict[str, str]":
    """generated-tree path -> canonical source path, for every selected asset."""
    mapping: "OrderedDict[str, str]" = OrderedDict()
    assets = ctx.catalog.assets
    for category in ("agents", "skills", "templates", "scripts"):
        for asset in assets.get(category, []):
            if not _asset_selected(ctx, asset):
                continue
            for source in asset["sources"]:
                if source.startswith("examples/"):
                    continue  # sample documents are not part of the generated tree
                if source.startswith(".github/agents/"):
                    if source != ".github/agents/implementer-cloud.agent.md":
                        continue  # native-discovery links to agents/*.md are not generated
                    dest = "agents/implementer-cloud.agent.md"
                    mapping[dest] = source
                    continue
                if source.endswith("/"):
                    for rel in _walk(ctx.root, source.rstrip("/")):
                        if os.path.islink(str(ctx.root / rel)):
                            continue
                        mapping[rel] = rel
                else:
                    mapping[source] = source
    return mapping


def build_tree(ctx: Context) -> "OrderedDict[str, FileEntry]":
    tree: "OrderedDict[str, FileEntry]" = OrderedDict()

    def put(dest: str, source: str, data: bytes, mode: int) -> None:
        tree[GENERATED_DIR + "/" + dest] = FileEntry(content=data, mode=mode)

    for rule in ctx.selected:
        data = transform(ctx, rule.source, read_source_bytes(ctx.root, rule.source))
        put(rule.source, rule.source, data, source_mode(ctx.root, rule.source))

    for dest, source in _asset_files(ctx).items():
        data = transform(ctx, source, read_source_bytes(ctx.root, source), preamble=_preamble_kind(dest))
        put(dest, source, data, source_mode(ctx.root, source))

    data = transform(ctx, "AGENTS.md", read_source_bytes(ctx.root, "AGENTS.md"), rebase=True)
    put("routes/standard.md", "AGENTS.md", data, 0o644)

    for route_id, route in ctx.routes.items():
        if route_id == "standard":
            continue
        put(route.file, route.file, route_file_text(ctx, route).encode("utf-8"), 0o644)

    put("AGENTS.md", "AGENTS.md", dispatcher_text(ctx).encode("utf-8"), 0o644)
    document = route_model.routes_document(ctx.catalog, ctx.config)
    put("routes.json", "routes.json", (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), 0o644)
    return tree


# ------------------------------------------------------------------ route prose


def _bullets(items: List[str]) -> str:
    return "\n".join("- " + item for item in items)


def _sentence_for(ctx: Context, route: route_model.Route, action: str, polarity: str) -> str:
    sentence = ctx.texts["actions"][action][polarity]
    condition = route.conditions.get(action)
    if condition and polarity == "allowed":
        text = ctx.texts["conditions"][condition]
        sentence += " " + text[0].upper() + text[1:] + "."
    return sentence


def route_lists(ctx: Context, route: route_model.Route) -> Dict[str, str]:
    allowed = [_sentence_for(ctx, route, a, "allowed") for a in route.allowed]
    prohibited = [_sentence_for(ctx, route, a, "prohibited") for a in route.prohibited]
    evidence = [ctx.texts["evidence"][e] for e in route.required_evidence]
    return {
        "allowed": _bullets(allowed),
        "prohibited": _bullets(prohibited),
        "evidence": _bullets(evidence),
    }


def _loaded_bullets(ctx: Context, route: route_model.Route) -> str:
    notes = ctx.texts.get("loaded", {})
    lines: List[str] = []
    for rel in route.loaded_files:
        if rel == route.file:
            continue
        note = notes.get(rel)
        line = "- [%s](../%s)" % (rel, rel)
        lines.append(line + (": " + note if note else ""))
    return "\n".join(lines)


def _enabled_optional_sentence(ctx: Context) -> str:
    items = ctx.selected_items("optional")
    if not items:
        return ctx.templates.text("partials/enabled-optional-none.md").rstrip("\n")
    links: List[str] = []
    for line in items:
        match = ITEM_RE.match(line)
        assert match is not None
        links.append("[%s](../%s)" % (match.group(1), match.group(2)))
    return ctx.templates.fill("partials/enabled-optional.md", {"links": ", ".join(links)}).rstrip("\n")


def route_file_text(ctx: Context, route: route_model.Route) -> str:
    values: Dict[str, str] = dict(route_lists(ctx, route))
    name = "routes/" + route.file.split("/", 1)[1]
    if route.id == "review":
        values["loaded_files"] = _loaded_bullets(ctx, route)
        values["enabled_rules"] = _enabled_optional_sentence(ctx)
    elif route.id == "remote-github-pull-request":
        values["loaded_files"] = _loaded_bullets(ctx, route)
        if "branch-pr-commit-conventions" in ctx.selected_ids:
            values["conventions_step"] = ctx.templates.text("partials/conventions-step.md")
        else:
            values["conventions_step"] = ""
    elif route.id == "shared-local-edit-only":
        pass
    else:
        raise RenderError("no template for route %s" % route.id)
    return ctx.templates.fill(name, values)


def route_table(ctx: Context) -> str:
    contexts = route_model.select_contexts(ctx.config)
    rows: List[str] = []
    for name in route_model.CONTEXT_ORDER:
        route_id = contexts[name]["route"]
        route = ctx.routes[route_id]
        rows.append(
            "| %s | `%s` | [%s](%s) |"
            % (ctx.texts["contexts"][name], route_id, route.file, route.file)
        )
    return ctx.templates.fill("partials/route-table.md", {"rows": "\n".join(rows)}).rstrip("\n")


def ambiguity_note(ctx: Context) -> str:
    name = "ambiguity-blocking" if route_model.ambiguity_blocks(ctx.config) else "ambiguity-nonblocking"
    return ctx.templates.text("partials/%s.md" % name).rstrip("\n")


def dispatcher_text(ctx: Context) -> str:
    selected = ""
    if ctx.any_design:
        selected += ctx.templates.fill(
            "dispatcher-domain.md", {"items": "\n".join(ctx.selected_items("design"))}
        )
    optional = "\n".join(ctx.selected_items("optional")) or ctx.templates.text(
        "partials/none-item.md").rstrip("\n")
    selected += ctx.templates.fill("dispatcher-optional.md", {"items": optional})
    return ctx.templates.fill(
        "dispatcher.md",
        {
            "route_table": route_table(ctx),
            "ambiguity_note": ambiguity_note(ctx),
            "selected_rules": selected.rstrip("\n") + "\n",
        },
    ).rstrip("\n") + "\n"


# ------------------------------------------------------------- outside the tree


def _read_stub(ctx: Context, relpath: str) -> str:
    return read_source_text(ctx.root, relpath)


def _skills_reference(ctx: Context, name: str) -> str:
    if not ctx.skills:
        return ""
    return ctx.templates.text("blocks/skills-reference-%s.md" % name)


def _root_block(ctx: Context) -> BlockEntry:
    contexts = route_model.select_contexts(ctx.config)
    lines: List[str] = []
    for name in route_model.CONTEXT_ORDER:
        route = ctx.routes[contexts[name]["route"]]
        lines.append(
            "- %s: `%s/%s`" % (ctx.texts["contexts"][name], GENERATED_DIR, route.file)
        )
    reference = _skills_reference(ctx, "amp") if "amp" in ctx.platforms else ""
    content = ctx.templates.fill(
        "blocks/root-agents.md",
        {"route_lines": "\n".join(lines), "skills_reference": reference},
    )
    amp = _platform(ctx, "amp")
    return BlockEntry(
        block_id="root-agents",
        content=_tidy_block(content),
        legacy_template=_read_stub(ctx, amp["legacy_template"]),
    )


def _tidy_block(text: str) -> str:
    return text.rstrip("\n") + "\n"


def _platform(ctx: Context, name: str) -> Dict[str, Any]:
    for entry in ctx.catalog.assets["platforms"]:
        if entry["name"] == name:
            return entry
    raise RenderError("platform %s is not registered in the catalog" % name)


def _platform_block(ctx: Context, name: str) -> Optional[Tuple[str, BlockEntry]]:
    platform = _platform(ctx, name)
    if name == "amp":
        return None
    legacy = _read_stub(ctx, platform["legacy_template"])
    prefix = ""
    values: Dict[str, str] = {}
    if name in ("cursor", "windsurf"):
        prefix = ctx.templates.text("blocks/%s.frontmatter.md" % name)
    if name == "cursor":
        values = {"skills_reference": _skills_reference(ctx, "cursor")}
    content = ctx.templates.fill("blocks/%s.md" % name, values)
    return platform["destination"], BlockEntry(
        block_id=name,
        content=_tidy_block(content),
        new_file_prefix=prefix,
        legacy_template=legacy,
    )


def _skill_names(ctx: Context) -> List[str]:
    names: List[str] = []
    for asset in ctx.catalog.assets.get("skills", []):
        if not _asset_selected(ctx, asset):
            continue
        for source in asset["sources"]:
            match = re.fullmatch(r"skills/([^/]+)/?", source)
            if match:
                names.append(match.group(1))
    return sorted(set(names))


def build_outside(ctx: Context, tree: "OrderedDict[str, FileEntry]") -> "OrderedDict[str, Entry]":
    outside: "OrderedDict[str, Entry]" = OrderedDict()
    amp = _platform(ctx, "amp")
    outside[amp["destination"]] = _root_block(ctx)
    for platform in ctx.catalog.assets["platforms"]:
        name = platform["name"]
        if name not in ctx.platforms:
            continue
        built = _platform_block(ctx, name)
        if built is not None:
            outside[built[0]] = built[1]
        skills = platform.get("skills", {})
        if ctx.skills and skills.get("mode") == "symlink-dir":
            target_dir = skills["target_dir"]
            for skill in _skill_names(ctx):
                link_path = target_dir + "/" + skill
                aim = posixpath.relpath(GENERATED_DIR + "/skills/" + skill, target_dir)
                outside[link_path] = LinkEntry(target=aim)
        for native in platform.get("native_agents", []):
            if not ctx.cloud:
                continue
            source = GENERATED_DIR + "/agents/implementer-cloud.agent.md"
            if source not in tree:
                raise RenderError("native agent selected but %s was not generated" % source)
            aim = posixpath.relpath(source, posixpath.dirname(native["target"]))
            outside[native["target"]] = LinkEntry(target=aim, fallback_copy_of=source)
    return outside


# ----------------------------------------------------------------------- render


def render(catalog: Catalog, package_root: Path, config: Dict[str, Any]) -> FileMap:
    """The complete expected file map for ``config``. Raises on any stale reference."""
    root = Path(package_root)
    ctx = Context(catalog, root, config)
    problems = route_model.check_route_text(
        ctx.texts, OrderedDict((k, v) for k, v in ctx.routes.items() if k != "standard")
    )
    if problems:
        raise RenderError("route text is incomplete:\n  " + "\n  ".join(problems))
    tree = build_tree(ctx)
    filemap: Dict[str, Entry] = {}
    filemap.update(tree)
    filemap.update(build_outside(ctx, tree))
    ordered: FileMap = OrderedDict(sorted(filemap.items()))

    found = check_references(ordered)
    patterns = load_mandate_patterns(ctx.templates.root)
    routes_json = {rid: route.to_json() for rid, route in ctx.routes.items()}
    found += check_route_boundaries(ordered, routes_json, patterns)
    if found:
        raise RenderError(
            "generated output failed its own checks:\n  " + "\n  ".join(found)
        )
    return ordered


# ------------------------------------------------------------------ marker scan


def _canonical_files(root: Path) -> List[str]:
    found: List[str] = ["AGENTS.md"]
    for base in ("rules", "agents", "skills", "templates", "examples", ".github/agents"):
        if not (root / base).is_dir():
            continue
        for rel in _walk(root, base):
            if rel.startswith("templates/platform-stubs/"):
                continue
            if os.path.islink(str(root / rel)):
                continue
            found.append(rel)
    return found


def scan_markers(package_root: Path, catalog: Optional[Catalog] = None) -> List[str]:
    """Problems with markers in the canonical files; empty when all are sound.

    Every marker key must exist, every region must have a handler, and markers
    must be balanced and nested only in supported ways.
    """
    root = Path(package_root)
    cat = catalog or load_catalog(root)
    rule_ids = {rule.id for rule in cat.rules}

    def condition(key: str) -> bool:
        if key.startswith("rules.") and key[len("rules."):] in rule_ids:
            return True
        if key in ("skills", "agents.implementer-cloud", "any-design"):
            return True
        raise KeyError(key)

    regions = {rid: (lambda body, inline: None) for rid in REGION_IDS}
    problems: List[str] = []
    for rel in _canonical_files(root):
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        try:
            apply_markers(text, rel, condition, regions)
        except MarkerError as exc:
            problems.append(str(exc))
    return problems
