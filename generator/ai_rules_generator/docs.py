"""Build and check the static settings reference published on GitHub Pages.

Public API::

    site_files(catalog, package_root) -> dict[str, bytes]    the whole site, in memory
    build_site(catalog, package_root, out_dir) -> list[str]  write it; returns relative paths
    check_site(files, package_root=None, catalog=None, run_commands=True) -> list[str]
    outbound_links(files) -> list[str]                       ordinary https links, for review

Everything on the site comes from the catalog, the committed schema and the real
renderer. Prose lives in ``generator/templates/docs/``. No timestamps, absolute
paths or network access are involved, so identical inputs give identical bytes.
Every internal reference is relative, so the site works under the project
subpath and from the local filesystem.
"""

from __future__ import annotations

import difflib
import html
import io
import json
import re
import shlex
import tempfile
from collections import OrderedDict
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from .catalog import Catalog, load_catalog
from .configio import parse_config_text
from .errors import GeneratorError
from .filemap import BlockEntry, Entry, FileEntry, FileMap, LinkEntry, begin_marker, end_marker, render_block_text
from .render import fill_template, render
from .resolve import dump_config, flatten, nest, parse_set_args, resolve
from .routes import routes_document
from .schema import SCHEMA_RELPATH, build_schema, render_schema

TEMPLATE_RELDIR = "generator/templates/docs"
SCHEMA_KEY = "$schema"
SITE_PREFIX = "/ai-rules/"  # the project subpath, simulated by the link check
OWN_HOST = "jonathanporta.github.io"
GENERATED_DIR = ".ai-rules-generated/"
SCHEMA_SITE_PATH = "schemas/ai-rules.v1.schema.json"
ASSETS = ("assets/site.css", "assets/search.js")
DATA_PATH = "data/settings.json"
REQUIRED_PARTS = ("key", "values", "default", "applicability", "effect", "cli", "examples")
OTHER_PARTS = ("type", "dependencies", "limits", "before-after")
CONFIG_KINDS = ("config-yaml", "config-json")
LIST_CAP = 25
DIFF_CAP = 40
EXCERPT_LINES = 30
CLI_PREFIX = ".ai-rules/install.sh generate --print-config --no-config "

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


# --------------------------------------------------------------------- helpers


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def code(text: Any) -> str:
    return "<code>%s</code>" % esc(text)


def anchor_for(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")


def lit(value: Any) -> str:
    """A value as the user would type it in a config or on the command line."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return str(value)


def pre(text: str, kind: Optional[str] = None, setting: Optional[str] = None, copy: bool = True,
        **attrs: str) -> str:
    parts = ['class="code"', 'tabindex="0"']
    if copy:
        parts.append("data-copy")
    if kind:
        parts.append('data-kind="%s"' % esc(kind))
    if setting:
        parts.append('data-setting="%s"' % esc(setting))
    for name in sorted(attrs):
        parts.append('%s="%s"' % (name.replace("_", "-"), esc(attrs[name])))
    return "<pre %s><code>%s</code></pre>" % (" ".join(parts), esc(text))


def _ul(items: Iterable[str]) -> str:
    rows = list(items)
    return "<ul>" + "".join("<li>%s</li>" % r for r in rows) + "</ul>" if rows else ""


def _sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def entry_text(entry: Entry) -> str:
    if isinstance(entry, FileEntry):
        return entry.content.decode("utf-8", errors="replace")
    if isinstance(entry, BlockEntry):
        return render_block_text(entry)
    if isinstance(entry, LinkEntry):
        return "symlink -> %s\n" % entry.target
    return ""


def compare_maps(before: FileMap, after: FileMap) -> Dict[str, List[str]]:
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(p for p in set(before) & set(after) if before[p] != after[p])
    return {"added": added, "removed": removed, "changed": changed}


def _relevance(path: str) -> Tuple[int, str]:
    if path == GENERATED_DIR + "AGENTS.md":
        return (0, path)
    if path.startswith(GENERATED_DIR + "routes/") and path.endswith(".md"):
        return (1, path)
    if not path.startswith(GENERATED_DIR) and not path.endswith(".json"):
        return (2, path)
    if path.endswith("routes.json"):
        return (4, path)
    return (3, path)


def unified_excerpt(before: FileMap, after: FileMap, diff: Dict[str, List[str]], cap: int = DIFF_CAP) -> Tuple[str, str]:
    """(path, capped unified diff) for the most relevant changed file; ("", "") when none."""
    path = ""
    old = ""
    new = ""
    if diff["changed"]:
        path = min(diff["changed"], key=_relevance)
        old, new = entry_text(before[path]), entry_text(after[path])
    elif diff["added"]:
        path = min(diff["added"], key=_relevance)
        new = entry_text(after[path])
    elif diff["removed"]:
        path = min(diff["removed"], key=_relevance)
        old = entry_text(before[path])
    if not path:
        return "", ""
    lines = list(difflib.unified_diff(
        old.splitlines(), new.splitlines(),
        fromfile=("a/" + path) if old else "/dev/null", tofile=("b/" + path) if new else "/dev/null",
        lineterm="", n=1))
    if len(lines) > cap:
        rest = len(lines) - cap
        lines = lines[:cap] + ["... %d more diff line%s not shown" % (rest, "" if rest == 1 else "s")]
    return path, "\n".join(lines) + "\n"


def path_lists_html(diff: Dict[str, List[str]], cap: int = LIST_CAP) -> str:
    out: List[str] = []
    for label, name in (("Added", "added"), ("Removed", "removed"), ("Changed", "changed")):
        paths = diff[name]
        if not paths:
            continue
        shown = [code(p) for p in paths[:cap]]
        if len(paths) > cap:
            shown.append("and %d more" % (len(paths) - cap))
        out.append('<p class="label">%s (%d)</p>%s' % (label, len(paths), _ul(shown)))
    if not out:
        return "<p>No generated path changes.</p>"
    return "\n".join(out)


def count_sentence(diff: Dict[str, List[str]]) -> str:
    return "Added %d, removed %d, changed %d generated path%s." % (
        len(diff["added"]), len(diff["removed"]), len(diff["changed"]),
        "" if sum(len(v) for v in diff.values()) == 1 else "s")


def table(caption: str, head: List[str], rows: List[List[str]], first_is_header: bool = True) -> str:
    out = ["<table>", "<caption>%s</caption>" % esc(caption), "<thead><tr>"]
    out += ['<th scope="col">%s</th>' % esc(h) for h in head]
    out.append("</tr></thead><tbody>")
    for row in rows:
        cells = []
        for i, cell in enumerate(row):
            tag = '<th scope="row">%s</th>' if (i == 0 and first_is_header) else "<td>%s</td>"
            cells.append(tag % cell)
        out.append("<tr>%s</tr>" % "".join(cells))
    out.append("</tbody></table>")
    return "\n".join(out)


def set_flags(flat: Dict[str, Any]) -> List[str]:
    return ["--set %s" % shlex_join_one("%s=%s" % (k, lit(v))) for k, v in flat.items()]


def shlex_join_one(text: str) -> str:
    return shlex.quote(text) if re.search(r"[^A-Za-z0-9_@%+=:,./-]", text) else text


def _default_flag(key: str, value: Any) -> str:
    return "--set " + shlex_join_one("%s=%s" % (key, lit(value)))


# ----------------------------------------------------------------- the builder


class _Builder:
    def __init__(self, catalog: Catalog, package_root: Path) -> None:
        self.catalog = catalog
        self.root = Path(package_root)
        self.tdir = self.root / TEMPLATE_RELDIR
        self.default_config = catalog.default_config()
        self.default_map = render(catalog, self.root, self.default_config)
        self.default_routes = routes_document(catalog, self.default_config)
        self.schema_id = catalog.raw.get("schema", {}).get("id", "")
        self.pages = json.loads(self.template("pages.json"))["pages"]

    # templates ---------------------------------------------------------------

    def template(self, name: str) -> str:
        path = self.tdir / name
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            raise GeneratorError("documentation template %s is missing: %s" % (name, exc.strerror or exc))

    def fill(self, name: str, values: Dict[str, str]) -> str:
        return fill_template(self.template(name), values, name)

    # keys --------------------------------------------------------------------

    def doc_keys(self) -> List[str]:
        return [SCHEMA_KEY] + self.catalog.config_keys()

    def example_object(self, key: str) -> Dict[str, Any]:
        if key == SCHEMA_KEY:
            return OrderedDict([(SCHEMA_KEY, self.schema_id), ("version", 1)])
        obj = parse_config_text(self.catalog.key_info(key).example, "yaml", "example for " + key)
        if "version" not in obj:
            obj = OrderedDict([("version", 1)] + list(obj.items()))
        return obj

    def variation_object(self, key: str) -> Optional[Dict[str, Any]]:
        """A config that changes only ``key`` to a non-default value, or None."""
        if key == SCHEMA_KEY:
            return None
        info = self.catalog.key_info(key)
        default = self.catalog.effective_default(key)
        value = flatten(self.example_object(key))[key]
        if value == default:
            if info.type == "boolean":
                value = not default
            elif info.type == "enum":
                others = [v for v in info.values if v != default]
                if not others:
                    return None
                value = others[0]
            else:
                return None
        flat = OrderedDict([("version", 1)])
        flat[key] = value
        return nest(self.catalog, flat)

    def variation(self, key: str) -> Optional[Dict[str, Any]]:
        obj = self.variation_object(key)
        if obj is None:
            return None
        flat = flatten(obj)
        info: Dict[str, Any] = {"yaml": dump_config(obj, "yaml").rstrip("\n"),
                                "change": "%s = %s" % (key, lit(flat[key]))}
        try:
            config = resolve(self.catalog, file_config=obj, file_label="example", cli_sets=None).config
            after = render(self.catalog, self.root, config)
        except GeneratorError as exc:
            info["error"] = exc.render()
            return info
        diff = compare_maps(self.default_map, after)
        path, text = unified_excerpt(self.default_map, after, diff)
        info.update({"diff": diff, "diff_path": path, "diff_text": text})
        return info

    # per-setting -------------------------------------------------------------

    def default_html(self, key: str) -> str:
        if key == SCHEMA_KEY:
            return "Not set. Optional editor metadata."
        spec = self.catalog.key_info(key).default
        eff = self.catalog.effective_default(key)
        if isinstance(spec, dict) and set(spec) == {"inherit"}:
            return "Inherits %s, which is %s with the defaults." % (code(spec["inherit"]), code(lit(eff)))
        if isinstance(spec, dict) and set(spec) == {"contains"}:
            cond = spec["contains"]
            return "On when %s contains %s, otherwise off. With the defaults: %s." % (
                code(cond["key"]), code(cond["value"]), code(lit(eff)))
        return code(lit(eff))

    def default_rule(self, key: str) -> str:
        return html.unescape(re.sub(r"<[^>]+>", "", self.default_html(key)))

    def values_html(self, key: str) -> str:
        if key == SCHEMA_KEY:
            return "Any string. It is accepted and never fetched."
        info = self.catalog.key_info(key)
        vals = ", ".join(code(lit(v)) for v in info.values)
        if info.type == "list":
            return "A list with no duplicates. Each item is one of: %s. The empty list is allowed." % vals
        if info.type == "integer" and len(info.values) == 1:
            return "Only %s." % vals
        return vals

    def dependency_items(self, key: str) -> List[str]:
        if key == SCHEMA_KEY:
            return []
        info = self.catalog.key_info(key)
        items: List[str] = []
        for req in info.requires:
            if isinstance(req, dict):
                items.append(esc(req.get("message") or json.dumps(req, sort_keys=True)))
            else:
                try:
                    rule = self.catalog.rule_by_id(str(req))
                    tail = "an invariant that is always selected" if not rule.selectable else "a selectable rule"
                    items.append("Requires rule %s, %s." % (code(rule.id), tail))
                except KeyError:
                    items.append("Requires %s." % code(req))
        for con in info.conflicts:
            if isinstance(con, dict):
                items.append(esc(con.get("message") or json.dumps(con, sort_keys=True)))
            else:
                items.append("Conflicts with %s." % code(con))
        spec = info.default
        if isinstance(spec, dict) and set(spec) == {"inherit"}:
            items.append("An omitted value follows %s; an explicit value here wins." % code(spec["inherit"]))
        if isinstance(spec, dict) and set(spec) == {"contains"}:
            items.append("An omitted value follows %s." % code(spec["contains"]["key"]))
        return items

    def effect_html(self, key: str) -> str:
        if key == SCHEMA_KEY:
            return _ul(["Nothing. The generator accepts the key so editors can load the schema, and never fetches it."])
        info = self.catalog.key_info(key)
        return _ul("%s: %s" % (code(k), esc(v)) for k, v in info.effect.items())

    def limits_html(self, key: str) -> str:
        sentences: List[str] = []
        if key == SCHEMA_KEY:
            sentences = ["Accepted only at the top level. It does not select a schema version; use version."]
        else:
            info = self.catalog.key_info(key)
            sentences = _sentences(info.help)[1:]
            if info.deprecated:
                sentences.append("Deprecated: " + json.dumps(info.deprecated, sort_keys=True))
        extra = self.fill("setting.limits.html", {})
        return (_ul(esc(s) for s in sentences) if sentences else "") + extra

    def kind_label(self, key: str) -> str:
        if key in (SCHEMA_KEY, "version"):
            return "file key"
        if key.startswith("rules."):
            rule = self.catalog.rule_by_id(key[len("rules."):])
            return "rule switch for rule %s (%s)" % (esc(rule.number), code(rule.source))
        return "setting"

    def cli_line(self, key: str) -> Optional[str]:
        if key == SCHEMA_KEY:
            return None
        return CLI_PREFIX + self.catalog.key_info(key).cli

    def summary_text(self, key: str) -> str:
        if key == SCHEMA_KEY:
            return "Optional editor metadata that points an editor at the published schema."
        return self.catalog.key_info(key).help

    def type_text(self, key: str) -> str:
        if key == SCHEMA_KEY:
            return "string"
        return self.catalog.key_info(key).type

    def before_after_html(self, key: str) -> str:
        if key in ("version", SCHEMA_KEY):
            return "<p>There is no before and after output for %s. It does not change what is generated.</p>" % code(key)
        var = self.variation(key)
        if var is None:
            return "<p>There is no non-default value to compare for %s.</p>" % code(key)
        if "error" in var:
            return '<p data-error="1">The comparison failed.</p>' + pre(var["error"], copy=False, kind="error")
        change = code(var["change"])
        diff = var["diff"]
        diff_block = ""
        if var["diff_path"]:
            diff_block = '<p class="label">Most relevant change: %s</p>%s' % (
                code(var["diff_path"]), pre(var["diff_text"], kind="diff", copy=False))
        return self.fill("setting.before-after.html", {
            "key": esc(key), "change": change, "counts": esc(count_sentence(diff)),
            "path_lists": path_lists_html(diff), "diff_block": diff_block})

    def section(self, key: str) -> str:
        anchor = anchor_for(key)
        obj = self.example_object(key)
        info = None if key == SCHEMA_KEY else self.catalog.key_info(key)
        cli_line = self.cli_line(key)
        if cli_line:
            cli_text = ("%s Repeat %s for several settings; %s adds nothing to the file." %
                        (code(info.cli if info else ""), code("--set"), code("--no-config")))
            cli_block = '<p class="label">Command line</p>' + pre(cli_line + "\n", kind="cli", setting=key)
            cli_block += '<p class="muted">Remove %s to write the files, or use %s to preview the diff.</p>' % (
                code("--print-config"), code("--dry-run"))
        else:
            cli_text = "None. %s is editor metadata in the file." % code(key)
            cli_block = ""
        search = " ".join([key, self.summary_text(key), self.type_text(key), self.kind_label(key),
                           " ".join(lit(v) for v in (info.values if info else ())), anchor]).lower()
        search = re.sub(r"<[^>]+>", "", search)
        deps = self.dependency_items(key)
        values = {
            "anchor": anchor, "key": esc(key), "search": esc(search), "help": esc(self.summary_text(key)),
            "kind": self.kind_label(key), "type": esc(self.type_text(key)), "values": self.values_html(key),
            "default": self.default_html(key), "applicability": esc(
                "Every config file." if key == SCHEMA_KEY else info.applicability),
            "dependencies": _ul(deps) if deps else "None.", "effect": self.effect_html(key),
            "limits": self.limits_html(key), "cli_text": cli_text,
            "yaml_block": pre(dump_config(obj, "yaml"), kind="config-yaml", setting=key),
            "json_block": pre(dump_config(obj, "json"), kind="config-json", setting=key),
            "cli_block": cli_block, "before_after": self.before_after_html(key),
        }
        return self.fill("setting.section.html", values)

    def record(self, key: str) -> Dict[str, Any]:
        info = None if key == SCHEMA_KEY else self.catalog.key_info(key)
        obj = self.example_object(key)
        var = self.variation(key) if key not in ("version", SCHEMA_KEY) else None
        before_after: Optional[Dict[str, Any]] = None
        if var is not None:
            before_after = {"change": var["change"]}
            if "error" in var:
                before_after["error"] = var["error"]
            else:
                before_after.update(var["diff"])
                before_after["diff_path"] = var["diff_path"]
        return OrderedDict([
            ("key", key),
            ("anchor", anchor_for(key)),
            ("page", "settings/index.html#" + anchor_for(key)),
            ("kind", "file key" if key in (SCHEMA_KEY, "version") else "rule switch" if key.startswith("rules.") else "setting"),
            ("type", self.type_text(key)),
            ("values", list(info.values) if info else "any string"),
            ("default", None if key == SCHEMA_KEY else self.catalog.effective_default(key)),
            ("default_rule", self.default_rule(key)),
            ("applicability", "Every config file." if info is None else info.applicability),
            ("dependencies", [html.unescape(re.sub(r"<[^>]+>", "", d)) for d in self.dependency_items(key)]),
            ("effect", dict(info.effect) if info else {}),
            ("help", self.summary_text(key)),
            ("cli", self.cli_line(key) and info.cli),
            ("examples", OrderedDict([
                ("yaml", dump_config(obj, "yaml")), ("json", dump_config(obj, "json")),
                ("cli", None if key == SCHEMA_KEY else CLI_PREFIX + info.cli)])),
            ("before_after", before_after),
        ])

    # pages -------------------------------------------------------------------

    def settings_page(self) -> str:
        keys = self.doc_keys()
        groups = [
            ("File keys", [k for k in keys if k in (SCHEMA_KEY, "version")]),
            ("Behavior settings", [k for k in keys if k not in (SCHEMA_KEY, "version") and not k.startswith("rules.")]),
            ("Rule switches", [k for k in keys if k.startswith("rules.")]),
        ]
        toc_items = "".join('<li data-key="%s"><a href="#%s">%s</a></li>' % (anchor_for(k), anchor_for(k), code(k)) for k in keys)
        parts: List[str] = []
        for title, members in groups:
            parts.append('<h2 id="group-%s">%s</h2>' % (anchor_for(title), esc(title)))
            parts.extend(self.section(k) for k in members)
        return self.fill("settings.body.html", {
            "setting_count": str(len(keys)), "toc": '<ul class="toc" id="toc">%s</ul>' % toc_items,
            "groups": "\n".join(parts)})

    def contexts_table(self, doc: Dict[str, Any]) -> str:
        rows = []
        for name, ctx in doc["contexts"].items():
            route = ctx.get("route")
            if route:
                outcome = code(doc["routes"][route]["file"]) if route in doc["routes"] else code(route)
                workflow = esc(ctx.get("workflow", "review" if name == "review" else "standard"))
            else:
                outcome = esc(ctx.get("behavior", "")).replace("-", " ")
                workflow = "dispatcher only"
            rows.append([code(name), outcome, workflow])
        return table("Context to route", ["Context", "Route file", "Workflow"], rows)

    def routes_table(self, doc: Dict[str, Any]) -> str:
        rows = []
        for rid, route in doc["routes"].items():
            rows.append([code(rid), code(route["file"]), esc(route.get("workflow", "")),
                         str(len(route.get("allowed", []))), str(len(route.get("prohibited", []))),
                         ", ".join(code(e) for e in route.get("required_evidence", [])) or "none",
                         str(len(route.get("loaded_files", [])))])
        return table("Routes", ["Route", "File", "Workflow", "Allowed actions", "Prohibited actions",
                                "Required evidence", "Files loaded"], rows)

    def file_list(self, fm: FileMap) -> str:
        lines = []
        for path, entry in fm.items():
            if isinstance(entry, BlockEntry):
                lines.append("%s  (managed block)" % path)
            elif isinstance(entry, LinkEntry):
                lines.append("%s  (link to %s)" % (path, entry.target))
            else:
                lines.append(path)
        return pre("\n".join(lines) + "\n", kind="files", copy=False)

    def defaults_page(self) -> str:
        fm = self.default_map
        inside = [p for p in fm if p.startswith(GENERATED_DIR)]
        outside = [p for p in fm if not p.startswith(GENERATED_DIR)]
        summary = "%d paths: %d under %s and %d outside it (the root block, platform files and links)." % (
            len(fm), len(inside), GENERATED_DIR, len(outside))
        standard = entry_text(fm[GENERATED_DIR + "routes/standard.md"]).splitlines()
        excerpt = "\n".join(standard[:EXCERPT_LINES]) + "\n"
        if len(standard) > EXCERPT_LINES:
            excerpt += "... %d more lines in the generated file\n" % (len(standard) - EXCERPT_LINES)
        return self.fill("defaults.body.html", {
            "defaults_yaml": pre(dump_config(self.default_config, "yaml"), kind="config-yaml", setting="defaults"),
            "defaults_json": pre(dump_config(self.default_config, "json"), kind="config-json", setting="defaults"),
            "contexts_table": self.contexts_table(self.default_routes),
            "routes_table": self.routes_table(self.default_routes),
            "file_summary": esc(summary), "file_list": self.file_list(fm),
            "dispatcher": pre(entry_text(fm[GENERATED_DIR + "AGENTS.md"]), kind="generated-file",
                              copy=False, data_file=GENERATED_DIR + "AGENTS.md"),
            "standard_excerpt": pre(excerpt, kind="generated-file", copy=False,
                                    data_file=GENERATED_DIR + "routes/standard.md"),
            "root_block": pre(entry_text(fm["AGENTS.md"]), kind="generated-file", copy=False, data_file="AGENTS.md"),
        })

    def vault_inputs(self) -> Tuple[Dict[str, Any], str, str]:
        base = self.root / "examples" / "generator" / "vault"
        yaml_text = (base / "ai-rules.yaml").read_text(encoding="utf-8")
        json_text = (base / "ai-rules.json").read_text(encoding="utf-8")
        return parse_config_text(yaml_text, "yaml", "ai-rules.yaml"), yaml_text, json_text

    def vault_page(self) -> str:
        obj, yaml_text, json_text = self.vault_inputs()
        config = resolve(self.catalog, file_config=obj, file_label="ai-rules.yaml", cli_sets=None).config
        fm = render(self.catalog, self.root, config)
        doc = routes_document(self.catalog, config)
        diff = compare_maps(self.default_map, fm)
        flags = [_default_flag(k, v) for k, v in flatten(obj).items()]
        cli_text = ".ai-rules/install.sh generate --no-config " + " \\\n  ".join(flags)
        dispatcher_path = GENERATED_DIR + "AGENTS.md"
        diff_lines = list(difflib.unified_diff(
            entry_text(self.default_map[dispatcher_path]).splitlines(), entry_text(fm[dispatcher_path]).splitlines(),
            fromfile="a/" + dispatcher_path + " (defaults)", tofile="b/" + dispatcher_path + " (vault)", lineterm="", n=1))
        summary = "%s Both lists come from rendering the defaults and the vault config." % count_sentence(diff)
        return self.fill("vault.body.html", {
            "vault_yaml": pre(yaml_text, kind="config-yaml", setting="vault"),
            "vault_json": pre(json_text, kind="config-json", setting="vault"),
            "vault_cli": (
                pre(".ai-rules/install.sh generate --config ai-rules.yaml\n", kind="cli", setting="vault")
                + pre(cli_text + "\n", kind="cli", setting="vault")),
            "default_contexts": self.contexts_table(self.default_routes),
            "vault_contexts": self.contexts_table(doc),
            "diff_summary": esc(summary), "path_lists": path_lists_html(diff, cap=60),
            "vault_dispatcher": pre(entry_text(fm[dispatcher_path]), kind="generated-file", copy=False,
                                    data_file=dispatcher_path),
            "route_edit_only": pre(entry_text(fm[GENERATED_DIR + "routes/shared-local-edit-only.md"]),
                                   kind="generated-file", copy=False,
                                   data_file=GENERATED_DIR + "routes/shared-local-edit-only.md"),
            "route_pull_request": pre(entry_text(fm[GENERATED_DIR + "routes/remote-github-pull-request.md"]),
                                      kind="generated-file", copy=False,
                                      data_file=GENERATED_DIR + "routes/remote-github-pull-request.md"),
            "dispatcher_diff": pre("\n".join(diff_lines) + "\n", kind="diff", copy=False),
        })

    def invariants_page(self) -> str:
        rules = [r for r in self.catalog.rules if not r.selectable]
        rows = [[esc(r.number), code(r.id), code(r.source), esc(r.invariant_reason), esc(r.applicability)] for r in rules]
        return self.fill("invariants.body.html", {
            "invariant_count": str(len(rules)),
            "invariant_table": table("Invariant rules", ["Rule", "ID", "Source", "Why it stays", "When it loads"], rows),
        })

    def index_page(self) -> str:
        minimal = {"version": 1}
        base = self.root / "examples" / "generator" / "minimal" / "ai-rules.yaml"
        min_yaml = base.read_text(encoding="utf-8") if base.is_file() else dump_config(minimal, "yaml")
        return self.fill("index.body.html", {
            "init_block": pre(".ai-rules/install.sh init\n", kind="cli", setting="quickstart"),
            "generate_block": pre(
                ".ai-rules/install.sh generate --config ai-rules.yaml\n"
                ".ai-rules/install.sh generate --no-config --set version=1 \\\n"
                "  --set workflows.shared-local=edit-only \\\n"
                "  --set workflows.remote-github=pull-request \\\n"
                "  --set domains.design=false \\\n"
                "  --set rules.human-copyable-outputs=false\n",
                kind="cli", setting="quickstart", data_config_from="minimal"),
            "check_block": pre(
                ".ai-rules/install.sh generate --check\n.ai-rules/install.sh generate\n", kind="cli", setting="quickstart"),
            "minimal_yaml": pre(min_yaml, kind="config-yaml", setting="minimal"),
            "minimal_json": pre(dump_config(minimal, "json"), kind="config-json", setting="minimal"),
            "setting_count": str(len(self.doc_keys())), "schema_id": esc(self.schema_id),
        })

    def quickstart_page(self) -> str:
        # One argument per top-level entry: the deepest directory that holds every generated
        # path under it. A shared directory such as .claude/ also holds the user's own files,
        # so the command names .claude/skills and never the whole directory.
        parents: Dict[str, List[List[str]]] = {}
        for path in self.default_map:
            parts = path.split("/")
            parents.setdefault(parts[0], []).append(parts[:-1] or parts)
        tops: List[str] = []
        for top, groups in parents.items():
            common = groups[0]
            for group in groups[1:]:
                keep = 0
                while keep < min(len(common), len(group)) and common[keep] == group[keep]:
                    keep += 1
                common = common[:keep]
            tops.append("/".join(common))
        # Short lines: the Copy button sits over the right end of a block.
        add = "git add .gitignore ai-rules.yaml %s \\\n  %s" % (GENERATED_DIR.rstrip("/"), " ".join(
            sorted(t for t in tops if t != GENERATED_DIR.rstrip("/"))))
        design_off = {"version": 1, "domains": {"design": False}}
        return self.fill("quickstart.body.html", {
            "install_block": pre(
                "curl -fsSL \\\n  https://raw.githubusercontent.com/JonathanPorta/ai-rules/main/install.sh \\\n"
                "  | bash\n", kind="shell", setting="quickstart-path"),
            "setup_block": pre("make -C .ai-rules setup\n", kind="shell", setting="quickstart-path"),
            "init_block": pre(".ai-rules/install.sh init --yes\n", kind="cli", setting="quickstart-path"),
            "check_block": pre(".ai-rules/install.sh generate --check\n", kind="cli", setting="quickstart-path"),
            "commit_block": pre(add + '\ngit commit -m "Add AI rules"\n', kind="shell",
                                setting="quickstart-path"),
            "design_yaml": pre(dump_config(design_off, "yaml"), kind="config-yaml", setting="quickstart-design"),
            "generate_block": pre(".ai-rules/install.sh generate\n", kind="cli", setting="quickstart-path"),
            "generated_dir": esc(GENERATED_DIR),
        })

    def diagnostic(self, sets: List[str], ident: str) -> str:
        """A real diagnostic: run the resolver on bad ``--set`` input."""
        cmd = ".ai-rules/install.sh generate --print-config --no-config " + " ".join(
            "--set " + shlex_join_one(s) for s in sets) + "\n"
        try:
            resolve(self.catalog, file_config=None, file_label=None, cli_sets=parse_set_args(self.catalog, sets))
            raise GeneratorError("the sample input unexpectedly resolved: " + " ".join(sets))
        except GeneratorError as exc:
            if exc.exit_code != 2:
                raise
            text, code_ = exc.render() + "\n", exc.exit_code
        return (pre(cmd, kind="cli", id=ident, data_exit=str(code_), setting="troubleshooting")
                + '<p class="label">Output, exit %d</p>' % code_
                + pre(text, kind="output", copy=False, data_output_of=ident))

    def file_diagnostic(self, text: str, name: str) -> str:
        try:
            obj = parse_config_text(text, "yaml", name)
            resolve(self.catalog, file_config=obj, file_label=name, cli_sets=None)
            raise GeneratorError("the sample file unexpectedly resolved: " + name)
        except GeneratorError as exc:
            if exc.exit_code != 2:
                raise
            out = exc.render() + "\n"
        return ('<p class="label">%s</p>' % esc(name) + pre(text, kind="invalid-config", copy=False)
                + '<p class="label">Output, exit 2</p>' + pre(out, kind="output", copy=False))

    def troubleshooting_page(self) -> str:
        return self.fill("troubleshooting.body.html", {
            "diag_invalid": self.diagnostic(["workflows.shared-local=edit_only"], "diag-invalid"),
            "diag_unknown": self.diagnostic(["workflow.shared-local=edit-only"], "diag-unknown"),
            "diag_duplicate": self.diagnostic(["skills=false", "skills=true"], "diag-duplicate"),
            "diag_conflict": self.diagnostic(["agents.implementer-cloud=true", 'platforms=["cursor"]'],
                                             "diag-conflict"),
            "diag_file_duplicate": self.file_diagnostic("version: 1\nskills: true\nskills: false\n", "ai-rules.yaml"),
            "diag_file_unknown": self.file_diagnostic("version: 1\nworkflows:\n  shared-local: edit-only\n  remote: none\n",
                                                      "ai-rules.yaml"),
            "recover_block": pre(".ai-rules/install.sh generate --check\n.ai-rules/install.sh generate\n", kind="cli",
                                 setting="troubleshooting"),
            "markers_block": pre(
                begin_marker(self.default_map["AGENTS.md"].block_id) + "\nmanaged text, regenerated on every run\n"
                + end_marker(self.default_map["AGENTS.md"].block_id) + "\n", kind="sample", copy=False),
            "setup_block": pre("make -C .ai-rules setup\n", kind="shell", setting="troubleshooting"),
            "ignore_find_block": pre("git check-ignore -v .claude/skills\n", kind="shell", setting="troubleshooting"),
            "ignore_fix_block": pre(
                "printf '\\n!/.claude/\\n/.claude/*\\n!/.claude/skills\\n' >> .gitignore\n"
                "git add .gitignore .claude/skills\n"
                'git commit -m "Track the generated skills links"\n', kind="shell", setting="troubleshooting"),
            "help_block": pre(".ai-rules/install.sh generate --help\n.ai-rules/install.sh init --help\n", kind="cli",
                              setting="troubleshooting"),
        })

    def upgrade_page(self) -> str:
        return self.fill("upgrade.body.html", {
            "init_block": pre(".ai-rules/install.sh init --dry-run\n.ai-rules/install.sh init\n", kind="cli",
                              setting="upgrade"),
            "update_block": pre(".ai-rules/install.sh generate --check\n", kind="cli", setting="upgrade"),
            "regenerate_block": pre(
                ".ai-rules/install.sh generate --dry-run\n.ai-rules/install.sh generate\n",
                kind="cli", setting="upgrade"),
        })

    # assembly ----------------------------------------------------------------

    def nav(self, current: str, root: str) -> str:
        items = []
        for page in self.pages:
            cur = ' aria-current="page"' if page["path"] == current else ""
            items.append('<li><a href="%s%s"%s>%s</a></li>' % (root, esc(page["path"]), cur, esc(page["nav"])))
        return "\n".join(items)

    def wrap(self, page: Dict[str, str], body: str) -> str:
        depth = page["path"].count("/")
        root = "../" * depth
        return self.fill("layout.html", {
            "title": esc(page["title"] + " | ai-rules"), "description": esc(page["description"]), "root": root,
            "nav": self.nav(page["path"], root), "body": body,
            "catalog_version": esc(self.catalog.raw.get("catalog_version", "")),
            "config_version": esc(self.catalog.raw.get("config_version", "")),
        })

    def files(self) -> Dict[str, bytes]:
        bodies = {
            "index.html": self.index_page, "quickstart/index.html": self.quickstart_page,
            "settings/index.html": self.settings_page,
            "defaults/index.html": self.defaults_page, "vault/index.html": self.vault_page,
            "invariants/index.html": self.invariants_page, "troubleshooting/index.html": self.troubleshooting_page,
            "upgrade/index.html": self.upgrade_page,
        }
        out: Dict[str, bytes] = {}
        for page in self.pages:
            out[page["path"]] = self.wrap(page, bodies[page["path"]]()).encode("utf-8")
        for rel in ASSETS:
            out[rel] = self.template(rel.split("/", 1)[1]).encode("utf-8")
        out[SCHEMA_SITE_PATH] = render_schema(self.catalog).encode("utf-8")
        schema_file = self.root / SCHEMA_RELPATH
        if schema_file.is_file():
            out[SCHEMA_SITE_PATH] = schema_file.read_bytes()
        data = OrderedDict([
            ("catalog_version", self.catalog.raw.get("catalog_version")),
            ("config_version", self.catalog.raw.get("config_version")),
            ("schema", SCHEMA_SITE_PATH), ("schema_id", self.schema_id),
            ("settings", [self.record(k) for k in self.doc_keys()]),
        ])
        out[DATA_PATH] = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        out[".nojekyll"] = b""
        return OrderedDict(sorted(out.items()))


def site_files(catalog: Catalog, package_root: Path) -> Dict[str, bytes]:
    return _Builder(catalog, Path(package_root)).files()


def build_site(catalog: Catalog, package_root: Path, out_dir: Path) -> List[str]:
    files = site_files(catalog, package_root)
    base = Path(out_dir)
    for rel, data in files.items():
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return sorted(files)


def read_site(directory: Path) -> Dict[str, bytes]:
    base = Path(directory)
    return OrderedDict((p.relative_to(base).as_posix(), p.read_bytes())
                       for p in sorted(base.rglob("*")) if p.is_file())


# ----------------------------------------------------------------------- checks


class _Node:
    def __init__(self, tag: str, attrs: Dict[str, str]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.text: List[str] = []
        self.collect = tag in ("pre", "title") or "data-part" in attrs


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: List[_Node] = []
        self.ids: List[str] = []
        self.links: List[Tuple[str, str, str]] = []
        self.h1 = 0
        self.lang: Optional[str] = None
        self.title = ""
        self.pres: List[Tuple[Dict[str, str], str]] = []
        self.parts: List[Tuple[str, str, str]] = []  # (setting key, part, text)
        self.sections: List[Tuple[str, str]] = []  # (setting key, id)
        self.landmarks: set = set()
        self.has_skip = False

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        a = {k: (v if v is not None else "") for k, v in attrs}
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "html":
            self.lang = a.get("lang")
        if tag == "h1":
            self.h1 += 1
        if tag in ("header", "main", "footer", "nav"):
            self.landmarks.add(tag)
        if tag == "a" and "skip" in a.get("class", "").split() and a.get("href", "").startswith("#"):
            self.has_skip = True
        for attr in ("href", "src", "action", "srcset", "poster", "data"):
            if attr in a and tag in ("a", "link", "script", "img", "source", "iframe", "audio", "video", "form",
                                     "object", "embed", "track", "area"):
                self.links.append((tag, attr, a[attr]))
        if tag == "section" and "data-setting" in a:
            self.sections.append((a["data-setting"], a.get("id", "")))
        if tag not in _VOID:
            self.stack.append(_Node(tag, a))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and self.stack and self.stack[-1].tag == tag:
            self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        for node in self.stack:
            if node.collect:
                node.text.append(data)

    def _setting(self) -> str:
        for node in reversed(self.stack):
            if node.tag == "section" and "data-setting" in node.attrs:
                return node.attrs["data-setting"]
        return ""

    def handle_endtag(self, tag: str) -> None:
        idx = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i].tag == tag:
                idx = i
                break
        if idx is None:
            return
        while len(self.stack) > idx:
            node = self.stack.pop()
            text = "".join(node.text)
            if node.tag == "title":
                self.title = text.strip()
            if node.tag == "pre":
                self.pres.append((node.attrs, text))
            if "data-part" in node.attrs:
                self.parts.append((self._setting(), node.attrs["data-part"], text))


def _parse(files: Dict[str, bytes]) -> Dict[str, _Page]:
    pages: Dict[str, _Page] = {}
    for rel, data in files.items():
        if rel.endswith(".html"):
            parser = _Page()
            parser.feed(data.decode("utf-8", errors="replace"))
            parser.close()
            pages[rel] = parser
    return pages


def _first_line(exc: BaseException) -> str:
    text = exc.render() if isinstance(exc, GeneratorError) else str(exc)
    return " / ".join(line.strip() for line in text.splitlines() if line.strip())[:300]


def _normalise(catalog: Catalog, obj: Any, label: str) -> str:
    resolved = resolve(catalog, file_config=obj, file_label=label, cli_sets=None)
    return json.dumps(resolved.config, sort_keys=True)


def _command_lines(text: str) -> List[str]:
    joined = re.sub(r"\\\n\s*", " ", text)
    return [ln.strip() for ln in joined.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def _split_command(line: str) -> Optional[List[str]]:
    try:
        tokens = shlex.split(line)
    except ValueError:
        return None
    if len(tokens) >= 2 and tokens[0].endswith("install.sh") and tokens[1] in ("generate", "init"):
        return tokens[1:]
    return None


def check_site(files: Dict[str, bytes], package_root: Optional[Path] = None, catalog: Optional[Catalog] = None,
               run_commands: bool = True) -> List[str]:
    """Problems found in a built site; an empty list means it is consistent."""
    from .dev import package_root as default_root

    root = Path(package_root) if package_root is not None else default_root()
    cat = catalog if catalog is not None else load_catalog(root)
    problems: List[str] = []

    # required files ----------------------------------------------------------
    try:
        page_list = json.loads((root / TEMPLATE_RELDIR / "pages.json").read_text(encoding="utf-8"))["pages"]
    except (OSError, ValueError, KeyError) as exc:
        return ["cannot read the page list from %s/pages.json: %s" % (TEMPLATE_RELDIR, exc)]
    page_paths = [p["path"] for p in page_list]
    for rel in page_paths + list(ASSETS) + [DATA_PATH, SCHEMA_SITE_PATH, ".nojekyll"]:
        if rel not in files:
            problems.append("missing site file %s" % rel)
    pages = _parse(files)

    # page structure ----------------------------------------------------------
    for rel, page in pages.items():
        if not page.lang:
            problems.append("%s: <html> has no lang attribute" % rel)
        if not page.title:
            problems.append("%s: no <title>" % rel)
        if page.h1 != 1:
            problems.append("%s: expected exactly one <h1>, found %d" % (rel, page.h1))
        if not page.has_skip or "main" not in page.ids:
            problems.append("%s: no skip link to the main landmark" % rel)
        for lm in ("header", "nav", "main", "footer"):
            if lm not in page.landmarks:
                problems.append("%s: no <%s> landmark" % (rel, lm))
        seen = set()
        for ident in page.ids:
            if ident in seen:
                problems.append("%s: duplicate id %r" % (rel, ident))
            seen.add(ident)

    # (a) entries and (b) required parts --------------------------------------
    expected = [SCHEMA_KEY] + cat.config_keys()
    settings_page = pages.get("settings/index.html")
    sections: Dict[str, str] = {}
    parts: Dict[str, Dict[str, str]] = {}
    pres_by_key: Dict[str, List[Tuple[Dict[str, str], str]]] = {}
    if settings_page is not None:
        for key, ident in settings_page.sections:
            sections[key] = ident
        for key, part, text in settings_page.parts:
            parts.setdefault(key, {})[part] = text
        for attrs, text in settings_page.pres:
            pres_by_key.setdefault(attrs.get("data-setting", ""), []).append((attrs, text))
    try:
        records = {r["key"]: r for r in json.loads(files[DATA_PATH].decode("utf-8"))["settings"]}
    except (KeyError, ValueError, TypeError) as exc:
        records = {}
        problems.append("%s is not readable: %s" % (DATA_PATH, exc))
    for key in expected:
        anchor = anchor_for(key)
        if key not in sections:
            problems.append("missing settings section for %s" % key)
            continue
        if sections[key] != anchor:
            problems.append("settings section for %s has id %r, expected %r" % (key, sections[key], anchor))
        if key not in records:
            problems.append("missing %s record for %s" % (DATA_PATH, key))
        for part in REQUIRED_PARTS:
            text = parts.get(key, {}).get(part, "")
            if not text.strip():
                problems.append("settings section for %s is missing its %s" % (key, part))
        kinds = {a.get("data-kind") for a, _ in pres_by_key.get(key, [])}
        needed = ["config-yaml", "config-json"] + ([] if key == SCHEMA_KEY else ["cli"])
        for kind in needed:
            if kind not in kinds:
                problems.append("settings section for %s has no %s example" % (key, kind))
    for key in sections:
        if key not in expected:
            problems.append("settings section for %s does not match any catalog key (stale)" % key)
    for key in records:
        if key not in expected:
            problems.append("%s has a record for %s that is not a catalog key (stale)" % (DATA_PATH, key))
    for key, text_parts in parts.items():
        if "before-after" in text_parts and "The comparison failed" in text_parts["before-after"]:
            problems.append("before and after output for %s failed to render" % key)

    # (c) config examples, (d) parity -----------------------------------------
    validator = None
    try:
        import jsonschema

        validator = jsonschema.Draft202012Validator(build_schema(cat))
    except ImportError:
        problems.append("jsonschema is not available; cannot validate config examples")
    groups: Dict[Tuple[str, str], Dict[str, List[Tuple[str, str]]]] = {}
    for rel, page in pages.items():
        for attrs, text in page.pres:
            kind = attrs.get("data-kind", "")
            setting = attrs.get("data-setting", "")
            if kind in CONFIG_KINDS:
                fmt = "yaml" if kind == "config-yaml" else "json"
                label = "%s %s example for %s" % (rel, fmt, setting)
                try:
                    obj = parse_config_text(text, fmt, label)
                except GeneratorError as exc:
                    problems.append("%s does not parse: %s" % (label, _first_line(exc)))
                    continue
                if validator is not None:
                    for err in sorted(validator.iter_errors(obj), key=lambda e: list(map(str, e.path))):
                        problems.append("%s fails the schema at %s: %s" % (
                            label, ".".join(map(str, err.path)) or "(root)", err.message))
                try:
                    norm = _normalise(cat, obj, label)
                except GeneratorError as exc:
                    problems.append("%s does not resolve: %s" % (label, _first_line(exc)))
                    continue
                groups.setdefault((rel, setting), {}).setdefault(fmt, []).append((norm, label))
            elif kind == "cli":
                for line in _command_lines(text):
                    tokens = _split_command(line)
                    if not tokens or tokens[0] != "generate" or "--config" in tokens:
                        continue
                    sets = [tokens[i + 1] for i, t in enumerate(tokens[:-1]) if t == "--set"]
                    if not sets or setting in ("quickstart", "troubleshooting", "upgrade"):
                        continue
                    label = "%s command for %s" % (rel, setting)
                    try:
                        resolved = resolve(cat, file_config=None, file_label=None, cli_sets=parse_set_args(cat, sets))
                    except GeneratorError as exc:
                        problems.append("%s does not resolve: %s" % (label, _first_line(exc)))
                        continue
                    groups.setdefault((rel, setting), {}).setdefault("cli", []).append(
                        (json.dumps(resolved.config, sort_keys=True), label))
    for (rel, setting), forms in sorted(groups.items()):
        flat = [item for items in forms.values() for item in items]
        if len({norm for norm, _ in flat}) > 1:
            problems.append("%s: the YAML, JSON and command-line examples for %s resolve to different configs (%s)" % (
                rel, setting, ", ".join(sorted(forms))))

    # (e) commands ------------------------------------------------------------
    if run_commands:
        problems += _run_commands(files, pages, root)

    # (f) links and (h) external resources ------------------------------------
    for rel, page in pages.items():
        for tag, attr, value in page.links:
            problems += _link_problems(rel, tag, attr, value, pages, files)
    css = files.get("assets/site.css", b"").decode("utf-8", errors="replace")
    if re.search(r"@import|url\(\s*['\"]?(https?:)?//", css):
        problems.append("assets/site.css references an external resource")
    js = files.get("assets/search.js", b"").decode("utf-8", errors="replace")
    if re.search(r"https?://|XMLHttpRequest|fetch\(", js):
        problems.append("assets/search.js makes or names a network request")

    # (g) schema --------------------------------------------------------------
    committed = root / SCHEMA_RELPATH
    if not committed.is_file():
        problems.append("committed schema %s is missing" % SCHEMA_RELPATH)
    elif files.get(SCHEMA_SITE_PATH) != committed.read_bytes():
        problems.append("%s differs from the committed %s" % (SCHEMA_SITE_PATH, SCHEMA_RELPATH))

    return sorted(set(problems))


def _link_problems(rel: str, tag: str, attr: str, value: str, pages: Dict[str, _Page],
                   files: Dict[str, bytes]) -> List[str]:
    where = "%s: <%s %s=%r>" % (rel, tag, attr, value)
    if attr == "srcset":
        return []
    if not value.strip():
        return [where + " is empty"]
    parts = urlsplit(value)
    if parts.scheme in ("http", "https"):
        if tag != "a":
            return [where + " loads an external resource"]
        if (parts.hostname or "").lower() == OWN_HOST:
            return [where + " is an absolute link to this site; use a relative link"]
        return []
    if parts.scheme or value.startswith("//"):
        return [where + " uses an unsupported scheme"]
    if value.startswith("/"):
        return [where + " starts with '/'; links must be relative so the project subpath works"]
    if parts.path.endswith("/"):
        return [where + " ends with '/'; link to index.html so it opens from the local filesystem"]
    base = SITE_PREFIX + rel
    target = urljoin("https://site.invalid" + base, value)
    tparts = urlsplit(target)
    path = tparts.path
    if not path.startswith(SITE_PREFIX):
        return [where + " leaves the site under %s" % SITE_PREFIX]
    target_rel = path[len(SITE_PREFIX):] or "index.html"
    if target_rel not in files:
        return [where + " does not resolve to a file in the site"]
    if tparts.fragment:
        page = pages.get(target_rel)
        if page is None or tparts.fragment not in page.ids:
            return [where + " points to a missing anchor"]
    return []


def _run_commands(files: Dict[str, bytes], pages: Dict[str, _Page], root: Path) -> List[str]:
    from . import cli

    problems: List[str] = []
    outputs: Dict[str, str] = {}
    for rel, page in pages.items():
        for attrs, text in page.pres:
            if attrs.get("data-output-of"):
                outputs[rel + "#" + attrs["data-output-of"]] = text
    with tempfile.TemporaryDirectory(prefix="ai-rules-docs-") as tmp:
        consumer = Path(tmp)
        for rel, page in sorted(pages.items()):
            yaml_by_setting = {a.get("data-setting"): t for a, t in page.pres if a.get("data-kind") == "config-yaml"}
            json_by_setting = {a.get("data-setting"): t for a, t in page.pres if a.get("data-kind") == "config-json"}
            for attrs, text in page.pres:
                if attrs.get("data-kind") != "cli":
                    continue
                expected = int(attrs.get("data-exit", "0"))
                for line in _command_lines(text):
                    tokens = _split_command(line)
                    label = "%s: command %r" % (rel, line)
                    if tokens is None:
                        problems.append(label + " is not an install.sh generate or init command")
                        continue
                    if tokens[0] == "init" and not any(t in ("--help", "-h") for t in tokens):
                        continue  # interactive or writing; its flags are covered by the help text check
                    argv = list(tokens)
                    if tokens[0] == "generate" and not any(t in ("--help", "-h") for t in tokens):
                        # Only resolve: never run the engine, whatever mode the documented line shows.
                        argv = [t for t in argv if t not in ("--check", "--dry-run", "--print-config")]
                        argv.insert(1, "--print-config")
                    written: Optional[Path] = None
                    if "--config" in argv:
                        name = argv[argv.index("--config") + 1]
                        src = json_by_setting if name.endswith(".json") else yaml_by_setting
                        body = src.get(attrs.get("data-config-from") or attrs.get("data-setting"))
                        if body is None:
                            problems.append(label + " names a config file that the page does not show")
                            continue
                        written = consumer / name
                        written.write_text(body, encoding="utf-8")
                    out, err = io.StringIO(), io.StringIO()
                    try:
                        code_ = cli.main(argv + ["--project-root", str(consumer)], stdin=io.StringIO(), stdout=out,
                                         stderr=err, cwd=consumer, package_root=root, is_tty=False)
                    except Exception as exc:  # noqa: BLE001 - report, never crash the check
                        problems.append("%s raised %s: %s" % (label, type(exc).__name__, exc))
                        continue
                    finally:
                        if written is not None and written.exists():
                            written.unlink()
                    if code_ != expected:
                        problems.append("%s exited %d, documented %d" % (label, code_, expected))
                        continue
                    ident = attrs.get("id")
                    if ident and (rel + "#" + ident) in outputs:
                        real = (err.getvalue() if expected else out.getvalue()).replace(str(consumer), "<consumer>")
                        if real.strip() != outputs[rel + "#" + ident].strip():
                            problems.append("%s: the documented output is stale for %r" % (rel, ident))
    return problems


def outbound_links(files: Dict[str, bytes]) -> List[str]:
    out = set()
    for rel, page in _parse(files).items():
        for tag, attr, value in page.links:
            if tag == "a" and urlsplit(value).scheme in ("http", "https"):
                out.add("%s -> %s" % (rel, value))
    return sorted(out)
