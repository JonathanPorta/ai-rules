"""The one catalog: load, query and validate ``generator/catalog.json``.

Every other module derives its option lists from this one. Prose stays in the
canonical Markdown files; the catalog holds identifiers, defaults, metadata and
short help strings only.

Public API (kept small and stable; later modules depend on it)::

    load_catalog(package_root: Path) -> Catalog
    Catalog.from_dict(raw: dict) -> Catalog
    Catalog.raw                     -- the parsed JSON object
    Catalog.rules                   -- ordered list of Rule (loading order)
    Catalog.settings                -- ordered list of Setting
    Catalog.assets                  -- dict of asset category -> list of dict
    Catalog.rule_by_id(rule_id)     -> Rule (KeyError when unknown)
    Catalog.selectable_rules()      -> list[Rule]
    Catalog.config_keys()           -> list[str] settings, then rules.<id>
    Catalog.key_info(key)           -> KeyInfo for any config key
    Catalog.default_config()        -> dict with derived defaults evaluated
    validate_catalog(catalog, package_root) -> list[str] of problems

``validate_catalog`` returns an empty list for a valid catalog. Ordinary
Markdown cross-references between rule files are not dependencies; only
entries in ``requires`` are.
"""

from __future__ import annotations

import json
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .errors import GeneratorError

CATALOG_RELPATH = "generator/catalog.json"
ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
SCAN_ROOTS = ("rules", "agents", "skills", "templates", ".github/agents")
RULE_SECTIONS = ("required", "optional", "domain")
RULE_GROUPS = ("core", "optional", "design")
SETTING_TYPES = ("integer", "enum", "boolean", "list")
SKILL_MODES = ("symlink-dir", "reference")
_IGNORED_NAMES = {".DS_Store", "__pycache__"}


class CatalogError(GeneratorError):
    """The catalog file cannot be read or has an unusable top-level shape."""


class _Missing:
    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "MISSING"


MISSING: Any = _Missing()


@dataclass(frozen=True)
class Rule:
    id: str
    number: str
    source: str
    section: str
    group: str
    selectable: bool
    default: Any
    invariant_reason: str
    applicability: str
    requires: Tuple[str, ...]
    conflicts: Tuple[str, ...]
    outputs: Tuple[str, ...]
    help: str
    example: str
    cli: str
    deprecated: Optional[Dict[str, Any]]
    id_pinned: bool = False


@dataclass(frozen=True)
class Setting:
    key: str
    type: str
    values: Tuple[Any, ...]
    default: Any
    required_in_file: bool
    applicability: str
    effect: Dict[str, str]
    help: str
    example: str
    cli: str
    requires: Tuple[Dict[str, Any], ...]
    conflicts: Tuple[Dict[str, Any], ...]
    deprecated: Optional[Dict[str, Any]]


@dataclass(frozen=True)
class KeyInfo:
    """Uniform description of any selectable config key."""

    key: str
    kind: str  # "setting" or "rule"
    type: str
    values: Tuple[Any, ...]
    default: Any  # default spec: literal, {"inherit": key} or {"contains": ...}
    help: str
    example: str
    cli: str
    applicability: str
    effect: Dict[str, str]
    requires: Tuple[Any, ...]
    conflicts: Tuple[Any, ...]
    deprecated: Optional[Dict[str, Any]]


def _s(d: Dict[str, Any], key: str) -> str:
    v = d.get(key)
    return v if isinstance(v, str) else ""


def _tuple(d: Dict[str, Any], key: str) -> Tuple[Any, ...]:
    v = d.get(key)
    return tuple(v) if isinstance(v, list) else ()


def _dict_list(d: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    v = d.get(key)
    if not isinstance(v, list):
        return []
    return [x for x in v if isinstance(x, dict)]


def _rule_from(d: Dict[str, Any]) -> Rule:
    return Rule(
        id=_s(d, "id"),
        number=_s(d, "number"),
        source=_s(d, "source"),
        section=_s(d, "section"),
        group=_s(d, "group"),
        selectable=d.get("selectable") is True,
        default=d.get("default", MISSING),
        invariant_reason=_s(d, "invariant_reason"),
        applicability=_s(d, "applicability"),
        requires=_tuple(d, "requires"),
        conflicts=_tuple(d, "conflicts"),
        outputs=_tuple(d, "outputs"),
        help=_s(d, "help"),
        example=_s(d, "example"),
        cli=_s(d, "cli"),
        deprecated=d.get("deprecated") if isinstance(d.get("deprecated"), dict) else None,
        id_pinned=d.get("id_pinned") is True,
    )


def _setting_from(d: Dict[str, Any]) -> Setting:
    effect = d.get("effect")
    return Setting(
        key=_s(d, "key"),
        type=_s(d, "type"),
        values=_tuple(d, "values"),
        default=d.get("default", MISSING),
        required_in_file=d.get("required_in_file") is True,
        applicability=_s(d, "applicability"),
        effect=dict(effect) if isinstance(effect, dict) else {},
        help=_s(d, "help"),
        example=_s(d, "example"),
        cli=_s(d, "cli"),
        requires=tuple(_dict_list(d, "requires")),
        conflicts=tuple(_dict_list(d, "conflicts")),
        deprecated=d.get("deprecated") if isinstance(d.get("deprecated"), dict) else None,
    )


@dataclass
class Catalog:
    raw: Dict[str, Any]
    rules: List[Rule] = field(default_factory=list)
    settings: List[Setting] = field(default_factory=list)
    assets: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "Catalog":
        if not isinstance(raw, dict):
            raise CatalogError("catalog: the top-level value must be an object")
        for name in ("rules", "settings"):
            if not isinstance(raw.get(name), list) or not all(isinstance(x, dict) for x in raw[name]):
                raise CatalogError("catalog: '%s' must be a list of objects" % name)
        assets = raw.get("assets", {})
        if not isinstance(assets, dict) or not all(
            isinstance(v, list) and all(isinstance(x, dict) for x in v) for v in assets.values()
        ):
            raise CatalogError("catalog: 'assets' must map category names to lists of objects")
        return cls(
            raw=raw,
            rules=[_rule_from(d) for d in raw["rules"]],
            settings=[_setting_from(d) for d in raw["settings"]],
            assets={k: list(v) for k, v in assets.items()},
        )

    # -- queries ---------------------------------------------------------

    def rule_by_id(self, rule_id: str) -> Rule:
        for r in self.rules:
            if r.id == rule_id:
                return r
        raise KeyError(rule_id)

    def selectable_rules(self) -> List[Rule]:
        return [r for r in self.rules if r.selectable]

    def setting_by_key(self, key: str) -> Setting:
        for s in self.settings:
            if s.key == key:
                return s
        raise KeyError(key)

    def config_keys(self) -> List[str]:
        return [s.key for s in self.settings] + ["rules." + r.id for r in self.selectable_rules()]

    def key_info(self, key: str) -> KeyInfo:
        if key.startswith("rules."):
            rule = self.rule_by_id(key[len("rules."):])
            if not rule.selectable:
                raise KeyError(key)
            return KeyInfo(
                key=key, kind="rule", type="boolean", values=(True, False), default=rule.default,
                help=rule.help, example=rule.example, cli=rule.cli, applicability=rule.applicability,
                effect={
                    "true": "Select %s." % rule.id,
                    "false": "Omit %s from the generated instructions." % rule.id,
                },
                requires=tuple(rule.requires), conflicts=tuple(rule.conflicts), deprecated=rule.deprecated,
            )
        s = self.setting_by_key(key)
        return KeyInfo(
            key=s.key, kind="setting", type=s.type, values=s.values, default=s.default, help=s.help,
            example=s.example, cli=s.cli, applicability=s.applicability, effect=dict(s.effect),
            requires=tuple(s.requires), conflicts=tuple(s.conflicts), deprecated=s.deprecated,
        )

    def top_level_order(self) -> List[str]:
        declared = self.raw.get("config_order")
        if isinstance(declared, list) and all(isinstance(x, str) for x in declared):
            return list(declared)
        seen: List[str] = []
        for key in self.config_keys():
            top = key.split(".")[0]
            if top not in seen:
                seen.append(top)
        return seen

    def effective_default(self, key: str, _stack: Tuple[str, ...] = ()) -> Any:
        """Evaluate the default spec of ``key`` to a concrete value."""
        if key in _stack:
            raise CatalogError("catalog: circular default for %s" % key)
        spec = self.key_info(key).default
        if isinstance(spec, dict) and set(spec) == {"inherit"}:
            return self.effective_default(spec["inherit"], _stack + (key,))
        if isinstance(spec, dict) and set(spec) == {"contains"}:
            cond = spec["contains"]
            other = self.effective_default(cond["key"], _stack + (key,))
            return cond["value"] in other
        if isinstance(spec, list):
            return list(spec)
        return spec

    def default_config(self) -> Dict[str, Any]:
        tree: Dict[str, Any] = {}
        for key in self.config_keys():
            node = tree
            parts = key.split(".")
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = self.effective_default(key)
        order = self.top_level_order()
        ordered = {k: tree[k] for k in order if k in tree}
        for k in tree:
            ordered.setdefault(k, tree[k])
        for key, value in list(ordered.items()):
            if key == "platforms":
                ordered[key] = _canonical_list(self, "platforms", value)
        return ordered


def _canonical_list(catalog: Catalog, key: str, value: List[Any]) -> List[Any]:
    allowed = list(catalog.key_info(key).values)
    return sorted(value, key=lambda v: allowed.index(v) if v in allowed else len(allowed))


def _reject_duplicates(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise CatalogError("catalog: duplicate JSON key %r" % k)
        out[k] = v
    return out


def load_catalog(package_root: Path) -> Catalog:
    path = Path(package_root) / CATALOG_RELPATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CatalogError("catalog: cannot read %s: %s" % (CATALOG_RELPATH, exc))
    try:
        raw = json.loads(text, object_pairs_hook=_reject_duplicates)
    except ValueError as exc:
        raise CatalogError("catalog: %s is not valid JSON: %s" % (CATALOG_RELPATH, exc))
    return Catalog.from_dict(raw)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _safe_relpath(p: Any) -> bool:
    if not isinstance(p, str) or not p or p.startswith("/") or "\\" in p:
        return False
    return ".." not in p.split("/")


def _value_ok(setting_type: str, values: Tuple[Any, ...], value: Any) -> bool:
    if setting_type == "boolean":
        return isinstance(value, bool)
    if setting_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool) and (not values or value in values)
    if setting_type == "enum":
        return isinstance(value, str) and value in values
    return False


def _parse_cli(cli: str, key: str, setting_type: str, values: Tuple[Any, ...]) -> Optional[str]:
    """Return None when ``cli`` is ``--set <key>=<allowed value>``, else a reason."""
    try:
        tokens = shlex.split(cli)
    except ValueError as exc:
        return "does not parse (%s)" % exc
    if len(tokens) != 2 or tokens[0] != "--set" or "=" not in tokens[1]:
        return "must have the form --set %s=<value>" % key
    k, _, v = tokens[1].partition("=")
    if k != key:
        return "names %r instead of %r" % (k, key)
    if setting_type == "boolean":
        return None if v in ("true", "false") else "value %r is not true or false" % v
    if setting_type == "integer":
        try:
            n = int(v)
        except ValueError:
            return "value %r is not an integer" % v
        return None if (not values or n in values) else "value %r is not allowed" % v
    if setting_type == "enum":
        return None if v in values else "value %r is not one of the allowed values" % v
    if setting_type == "list":
        try:
            parsed = json.loads(v)
        except ValueError:
            return "value %r is not a JSON array" % v
        if not isinstance(parsed, list) or any(i not in values for i in parsed) or len(set(map(str, parsed))) != len(parsed):
            return "value %r is not a unique list of allowed values" % v
        return None
    return "key has unknown type %r" % setting_type


def _cond_problems(cond: Any, keys: Dict[str, Setting], where: str) -> List[str]:
    out: List[str] = []
    if not isinstance(cond, dict) or "key" not in cond or not ("equals" in cond) ^ ("contains" in cond):
        return ["%s: condition must be an object with 'key' and exactly one of 'equals' or 'contains'" % where]
    key = cond["key"]
    if key not in keys:
        return ["%s: condition names unknown key %r" % (where, key)]
    s = keys[key]
    if "contains" in cond:
        if s.type != "list":
            out.append("%s: 'contains' needs a list key, %r is %s" % (where, key, s.type))
        elif cond["contains"] not in s.values:
            out.append("%s: %r is not an allowed value of %r" % (where, cond["contains"], key))
    else:
        if s.type != "list" and not _value_ok(s.type, s.values, cond["equals"]):
            out.append("%s: %r is not an allowed value of %r" % (where, cond["equals"], key))
    return out


def _default_problems(cat: Catalog, s: Setting, keys: Dict[str, Setting]) -> List[str]:
    where = "setting %s" % s.key
    d = s.default
    if d is MISSING:
        return ["%s: missing default" % where]
    if isinstance(d, dict):
        if set(d) == {"inherit"}:
            t = d["inherit"]
            if t not in keys or keys[t].type != s.type:
                return ["%s: invalid default, inherit target %r is not a known key of the same type" % (where, t)]
            # Follow the chain to a literal: a matching type is not enough, the
            # value this setting ends up with must be one it allows.
            chain = [s.key]
            current = t
            while True:
                if current in chain:
                    return ["%s: invalid default, inheritance cycle %s" % (where, " -> ".join(chain + [current]))]
                chain.append(current)
                target = keys.get(current)
                if target is None:
                    return ["%s: invalid default, inherit target %r is not a known key" % (where, current)]
                spec = target.default
                if isinstance(spec, dict) and set(spec) == {"inherit"}:
                    current = spec["inherit"]
                    continue
                break
            if spec is MISSING or isinstance(spec, dict):
                # A missing or derived target default is reported on the target itself.
                return []
            resolved = spec if isinstance(spec, list) else [spec]
            bad = [v for v in resolved if v not in s.values] if s.type in ("enum", "list") else (
                [] if _value_ok(s.type, s.values, spec) else [spec])
            if bad:
                return ["%s: invalid default, inherited value %r from %r is not allowed here (allowed: %s)"
                        % (where, bad[0], chain[-1], list(s.values))]
            return []
        if set(d) == {"contains"} and isinstance(d["contains"], dict):
            c = d["contains"]
            probs = _cond_problems({"key": c.get("key"), "contains": c.get("value")}, keys, "%s default" % where)
            if s.type != "boolean":
                probs.append("%s: invalid default, a derived 'contains' default must be boolean" % where)
            return probs
        return ["%s: invalid default, unknown derived form %r" % (where, d)]
    if s.type == "list":
        if not isinstance(d, list):
            return ["%s: invalid default, expected a list" % where]
        out = []
        for item in d:
            if item not in s.values:
                out.append("%s: invalid default, item %r is not an allowed value" % (where, item))
        if len(set(map(str, d))) != len(d):
            out.append("%s: invalid default, list has duplicate items" % where)
        return out
    if not _value_ok(s.type, s.values, d):
        return ["%s: invalid default %r for type %s (allowed: %s)" % (where, d, s.type, list(s.values))]
    return []


def _walk_disk(package_root: Path) -> List[str]:
    found: List[str] = []
    for root in SCAN_ROOTS:
        base = package_root / root
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(str(base)):
            dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_NAMES)
            # Symlinked directories count as entries too, but are not followed.
            for d in list(dirnames):
                full = os.path.join(dirpath, d)
                if os.path.islink(full):
                    dirnames.remove(d)
                    filenames.append(d)
            for name in sorted(filenames):
                if name in _IGNORED_NAMES:
                    continue
                rel = os.path.relpath(os.path.join(dirpath, name), str(package_root))
                found.append(rel.replace(os.sep, "/"))
    return sorted(set(found))


def _entry_exists(package_root: Path, rel: str) -> bool:
    p = package_root / rel.rstrip("/")
    if rel.endswith("/"):
        return p.is_dir()
    return p.exists() or p.is_symlink()


def _covers(source: str, path: str) -> bool:
    return path.startswith(source) if source.endswith("/") else path == source


def asset_sources(catalog: Catalog) -> List[Tuple[str, str]]:
    """(owner, source) pairs for every registered source path."""
    pairs: List[Tuple[str, str]] = []
    for r in catalog.rules:
        if r.source:
            pairs.append(("rule %s" % r.id, r.source))
    for category, entries in catalog.assets.items():
        for e in entries:
            owner = "asset %s" % e.get("id", "?")
            for src in e.get("sources", []) if isinstance(e.get("sources"), list) else []:
                if isinstance(src, str):
                    pairs.append((owner, src))
            if category == "platforms" and isinstance(e.get("legacy_template"), str):
                pairs.append((owner, e["legacy_template"]))
    return pairs


def _closure(start: str, edges: Dict[str, List[str]]) -> Set[str]:
    seen: Set[str] = set()
    stack = list(edges.get(start, []))
    while stack:
        n = stack.pop()
        if n not in seen:
            seen.add(n)
            stack.extend(edges.get(n, []))
    return seen


def validate_catalog(catalog: Catalog, package_root: Path) -> List[str]:
    package_root = Path(package_root)
    problems: List[str] = []
    add = problems.append
    rule_ids = [r.id for r in catalog.rules]
    known_rules = set(rule_ids)
    keys: Dict[str, Setting] = {}
    for s in catalog.settings:
        keys.setdefault(s.key, s)

    # (b) duplicates ------------------------------------------------------
    def dups(items: List[str], label: str) -> None:
        seen: Set[str] = set()
        for it in items:
            if it in seen:
                add("duplicate %s %r" % (label, it))
            seen.add(it)

    dups(rule_ids, "rule id")
    dups([r.number for r in catalog.rules], "rule number")
    dups([r.source for r in catalog.rules], "rule source")
    dups([o for r in catalog.rules for o in r.outputs], "rule output")
    dups([s.key for s in catalog.settings], "setting key")
    asset_ids = [str(e.get("id")) for entries in catalog.assets.values() for e in entries]
    dups(asset_ids, "asset id")

    # (c) id pattern ------------------------------------------------------
    for r in catalog.rules:
        if not ID_PATTERN.match(r.id):
            add("rule %r: invalid id, must match %s" % (r.id, ID_PATTERN.pattern))
    for s in catalog.settings:
        for part in s.key.split("."):
            if not ID_PATTERN.match(part):
                add("setting %r: invalid key segment %r, must match %s" % (s.key, part, ID_PATTERN.pattern))
        if s.key.split(".")[0] == "rules":
            add("setting %r: the 'rules' namespace is reserved for rule switches" % s.key)
    for aid in asset_ids:
        if not ID_PATTERN.match(aid):
            add("asset %r: invalid id, must match %s" % (aid, ID_PATTERN.pattern))
    for k in keys:
        if any(o != k and o.startswith(k + ".") for o in keys):
            add("setting %r is both a value and a namespace of other keys" % k)

    # Rule entries --------------------------------------------------------
    for r in catalog.rules:
        where = "rule %s" % r.id
        if r.section not in RULE_SECTIONS:
            add("%s: section %r is not one of %s" % (where, r.section, ", ".join(RULE_SECTIONS)))
        if r.group not in RULE_GROUPS:
            add("%s: group %r is not one of %s" % (where, r.group, ", ".join(RULE_GROUPS)))
        if not r.help.strip():
            add("%s: undocumented, help is empty" % where)
        if not r.applicability.strip():
            add("%s: undocumented, applicability is empty" % where)
        if r.selectable:
            if r.default is MISSING:
                add("%s: missing default on a selectable rule" % where)
            elif isinstance(r.default, bool):
                pass
            elif isinstance(r.default, dict) and set(r.default) == {"inherit"}:
                t = r.default["inherit"]
                if t not in keys or keys[t].type != "boolean":
                    add("%s: invalid default, inherit target %r is not a known boolean key" % (where, t))
            else:
                add("%s: invalid default %r, expected true, false or an inherit reference" % (where, r.default))
            if not r.example.strip():
                add("%s: undocumented, example is empty" % where)
            if not r.cli.strip():
                add("%s: undocumented, cli is empty" % where)
            else:
                why = _parse_cli(r.cli, "rules." + r.id, "boolean", (True, False))
                if why:
                    add("%s: invalid cli %r: %s" % (where, r.cli, why))
        elif not r.invariant_reason.strip():
            add("%s: missing invariant_reason on a non-selectable rule" % where)
        for name, targets in (("requires", r.requires), ("conflicts", r.conflicts)):
            for t in targets:
                if t not in known_rules:
                    add("%s: %s names unknown rule %r" % (where, name, t))
                elif t == r.id:
                    add("%s: %s itself" % (where, name))
        if r.deprecated is not None and not (
            isinstance(r.deprecated, dict) and {"since", "replacement", "note"} <= set(r.deprecated)
        ):
            add("%s: deprecated must be null or have since, replacement and note" % where)
        if not _safe_relpath(r.source):
            add("%s: source %r is not a safe relative path" % (where, r.source))
        elif not _entry_exists(package_root, r.source):
            add("%s: missing asset, source %s does not exist" % (where, r.source))
        for o in r.outputs:
            if not _safe_relpath(o):
                add("%s: output %r is not a safe relative path" % (where, o))
        if not r.outputs:
            add("%s: no output targets" % where)
        # (l) numbering sanity
        base = r.source.rsplit("/", 1)[-1]
        m = re.match(r"^(\d+)-(.+)\.md$", base)
        if not m:
            add("%s: source filename %r does not look like NN-slug.md" % (where, base))
        else:
            if m.group(1) != r.number:
                add("%s: number %r does not match source prefix %r" % (where, r.number, m.group(1)))
            if m.group(2) != r.id and not r.id_pinned:
                add(
                    "%s: id does not match source slug %r; set \"id_pinned\": true to keep a public key "
                    "after a rename or renumbering" % (where, m.group(2))
                )

    # (g)/(h) dependency graph over hard requirements ---------------------
    edges = {r.id: [t for t in r.requires if t in known_rules and t != r.id] for r in catalog.rules}
    conflicts = {r.id: set(t for t in r.conflicts if t in known_rules) for r in catalog.rules}
    reported_cycles: Set[Tuple[str, ...]] = set()
    reported_conflicts: Set[Tuple[str, str]] = set()
    state: Dict[str, int] = {}

    def dfs(node: str, path: List[str]) -> None:
        state[node] = 1
        for nxt in edges.get(node, []):
            if state.get(nxt) == 1:
                cyc = path[path.index(nxt):] + [nxt]
                key = tuple(sorted(set(cyc)))
                if key not in reported_cycles:
                    reported_cycles.add(key)
                    add("circular hard dependency: %s" % " -> ".join(cyc))
            elif state.get(nxt) is None:
                dfs(nxt, path + [nxt])
        state[node] = 2

    for rid in rule_ids:
        if state.get(rid) is None:
            dfs(rid, [rid])
    for r in catalog.rules:
        reach = _closure(r.id, edges)
        group = reach | {r.id}
        for member in sorted(group):
            for c in sorted(conflicts.get(member, set()) & group):
                pair = tuple(sorted((member, c)))
                if pair in reported_conflicts:
                    continue
                reported_conflicts.add(pair)
                add("conflicting hard dependencies: %s requires %s and %s, but %s conflicts with %s"
                    % (r.id, pair[0], pair[1], member, c))
        if not r.selectable:
            for dep in sorted(reach):
                d = next(x for x in catalog.rules if x.id == dep)
                if d.selectable:
                    off = d.default is False or (
                        isinstance(d.default, dict) and catalog_safe_default(catalog, "rules." + d.id) is False
                    )
                    if off:
                        add(
                            "invariant rule %s requires selectable rule %s, which defaults off" % (r.id, d.id)
                        )

    # Settings ------------------------------------------------------------
    for s in catalog.settings:
        where = "setting %s" % s.key
        if s.type not in SETTING_TYPES:
            add("%s: type %r is not one of %s" % (where, s.type, ", ".join(SETTING_TYPES)))
            continue
        if s.type in ("enum", "list", "integer") and not s.values:
            add("%s: type %s needs a non-empty 'values' list" % (where, s.type))
        if s.type == "boolean" and s.values and set(s.values) != {True, False}:
            add("%s: boolean values must be [true, false]" % where)
        problems.extend(_default_problems(catalog, s, keys))
        for field_name in ("help", "example", "applicability", "cli"):
            if not getattr(s, field_name).strip():
                add("%s: undocumented, %s is empty" % (where, field_name))
        if s.cli.strip():
            why = _parse_cli(s.cli, s.key, s.type, s.values)
            if why:
                add("%s: invalid cli %r: %s" % (where, s.cli, why))
        for v in s.values:
            label = str(v).lower() if isinstance(v, bool) else str(v)
            if not str(s.effect.get(label, "")).strip():
                add("%s: undocumented, no effect described for value %s" % (where, label))
        for name, conds in (("requires", s.requires), ("conflicts", s.conflicts)):
            for i, c in enumerate(conds):
                here = "%s %s[%d]" % (where, name, i)
                other = "then" if name == "requires" else "with"
                problems.extend(_cond_problems(c.get("when"), keys, here + " when"))
                problems.extend(_cond_problems(c.get(other), keys, here + " " + other))
                if not str(c.get("message", "")).strip():
                    add("%s: undocumented, message is empty" % here)
        if s.deprecated is not None and not {"since", "replacement", "note"} <= set(s.deprecated):
            add("%s: deprecated must be null or have since, replacement and note" % where)

    # config_order -------------------------------------------------------
    tops = []
    for k in catalog.config_keys():
        t = k.split(".")[0]
        if t not in tops:
            tops.append(t)
    order = catalog.raw.get("config_order")
    if order is not None and (not isinstance(order, list) or sorted(order) != sorted(tops)):
        add("config_order must list exactly the top-level keys: %s" % ", ".join(sorted(tops)))

    # Assets --------------------------------------------------------------
    platform_names = []
    for category, entries in catalog.assets.items():
        for e in entries:
            aid = e.get("id", "?")
            where = "asset %s" % aid
            if not str(e.get("help", "")).strip():
                add("%s: undocumented, help is empty" % where)
            srcs = e.get("sources", [])
            if category == "platforms":
                srcs = []
                tmpl = e.get("legacy_template")
                if not _safe_relpath(tmpl):
                    add("%s: legacy_template %r is not a safe relative path" % (where, tmpl))
                elif not _entry_exists(package_root, tmpl):
                    add("%s: missing asset, legacy_template %s does not exist" % (where, tmpl))
                if not _safe_relpath(e.get("destination")):
                    add("%s: destination %r is not a safe relative path" % (where, e.get("destination")))
                name = e.get("name")
                platform_names.append(name)
                sk = e.get("skills")
                if not isinstance(sk, dict) or sk.get("mode") not in SKILL_MODES:
                    add("%s: skills.mode must be one of %s" % (where, ", ".join(SKILL_MODES)))
                elif sk["mode"] == "symlink-dir" and not _safe_relpath(sk.get("target_dir")):
                    add("%s: skills.target_dir is required for symlink-dir wiring" % where)
                for na in e.get("native_agents", []) if isinstance(e.get("native_agents"), list) else []:
                    if na.get("asset") not in asset_ids:
                        add("%s: native agent names unknown asset %r" % (where, na.get("asset")))
                    rs = na.get("requires_setting")
                    if rs is not None and rs not in keys:
                        add("%s: native agent names unknown setting %r" % (where, rs))
            else:
                if not isinstance(srcs, list) or not srcs:
                    add("%s: has no sources" % where)
                    srcs = []
            for src in srcs:
                if not _safe_relpath(src):
                    add("%s: source %r is not a safe relative path" % (where, src))
                elif not _entry_exists(package_root, src):
                    add("%s: missing asset, source %s does not exist" % (where, src))
            if "group" in e and e["group"] not in RULE_GROUPS:
                add("%s: group %r is not one of %s" % (where, e["group"], ", ".join(RULE_GROUPS)))
            dep = e.get("depends_on", {})
            if not isinstance(dep, dict):
                add("%s: depends_on must be an object" % where)
                continue
            for rid in dep.get("rules", []):
                if rid not in known_rules:
                    add("%s: depends_on names unknown rule %r" % (where, rid))
            for k, v in (dep.get("settings", {}) or {}).items():
                if k not in keys:
                    add("%s: depends_on names unknown setting %r" % (where, k))
                else:
                    sset = keys[k]
                    if sset.type != "list" and not _value_ok(sset.type, sset.values, v):
                        add("%s: depends_on value %r is not allowed for %r" % (where, v, k))
    if "platforms" in keys and platform_names and set(platform_names) != set(keys["platforms"].values):
        add("platform assets %s do not match the allowed 'platforms' values %s"
            % (sorted(map(str, platform_names)), sorted(map(str, keys["platforms"].values))))

    # (a) unregistered sources and double registration ---------------------
    pairs = asset_sources(catalog)
    on_disk = _walk_disk(package_root)
    for path in on_disk:
        owners = sorted({o for o, src in pairs if isinstance(src, str) and _covers(src, path)})
        if not owners:
            add("unregistered source %s: register it in %s" % (path, CATALOG_RELPATH))
        elif len(owners) > 1:
            add("source %s is registered more than once: %s" % (path, ", ".join(owners)))
    return problems


def catalog_safe_default(catalog: Catalog, key: str) -> Any:
    """effective_default that never raises, for use inside validation."""
    try:
        return catalog.effective_default(key)
    except (GeneratorError, KeyError, TypeError):
        return None
