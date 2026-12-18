"""Typed inputs, validation and resolution of the effective configuration.

Public API::

    Resolved(config, sources)
    parse_set_args(catalog, sets) -> dict          flat ``{"dotted.key": value}``
    validate_object(catalog, obj, source_label, require_version=True) -> list[Diagnostic]
    validate_flat(catalog, flat, source_label) -> list[Diagnostic]
    resolve(catalog, *, file_config, file_label, interactive=None, cli_sets=None) -> Resolved
    flatten(obj) -> dict                           nested config -> dotted keys
    nest(catalog, flat) -> dict                    dotted keys -> catalog-ordered nested config
    minimal_config(catalog, resolved, keep_explicit) -> dict
    dump_config(obj, fmt) -> str

Layers apply in this order: versioned defaults, file, interactive edits, CLI.
``interactive`` and ``cli_sets`` are flat dicts keyed by dotted path. Source
labels in ``Resolved.sources``: ``default``, ``inherited:<key>``,
``derived:<key>``, ``file:<path>``, ``interactive`` and ``cli``. ``file_label``
is the file's path relative to the consumer root. Nothing here touches the
filesystem.
"""

from __future__ import annotations

import copy
import difflib
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .catalog import Catalog
from .errors import Diagnostic, UsageError
from .schema import build_schema

_BOOLISH = {"yes", "no", "on", "off", "y", "n", "true", "false", "True", "False", "YES", "NO", "ON", "OFF"}


@dataclass(frozen=True)
class Resolved:
    config: Dict[str, Any]
    sources: Dict[str, str]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _show(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _path_str(parts: Iterable[Any]) -> str:
    out = ""
    for p in parts:
        if isinstance(p, int):
            out += "[%d]" % p
        else:
            out += ("." if out else "") + str(p)
    return out


def _allowed_labels(info_values: Iterable[Any]) -> List[str]:
    return [_show(v) if not isinstance(v, str) else v for v in info_values]


def _close(word: str, options: List[str]) -> List[str]:
    return difflib.get_close_matches(word, options, n=3, cutoff=0.6)


def flatten(obj: Dict[str, Any]) -> Dict[str, Any]:
    """Nested validated config -> flat dotted keys. ``$schema`` is dropped."""
    out: Dict[str, Any] = {}

    def walk(node: Any, prefix: str) -> None:
        for k, v in node.items():
            if prefix == "" and k == "$schema":
                continue
            key = prefix + k
            if isinstance(v, dict):
                walk(v, key + ".")
            else:
                out[key] = v

    walk(obj, "")
    return out


def _nest_plain(flat: Dict[str, Any]) -> Dict[str, Any]:
    tree: Dict[str, Any] = {}
    for key, value in flat.items():
        node = tree
        parts = key.split(".")
        for part in parts[:-1]:
            nxt = node.setdefault(part, {})
            if not isinstance(nxt, dict):  # pragma: no cover - guarded by key validation
                nxt = node[part] = {}
            node = nxt
        node[parts[-1]] = copy.deepcopy(value)
    return tree


def nest(catalog: Catalog, flat: Dict[str, Any]) -> Dict[str, Any]:
    tree = _nest_plain({k: flat[k] for k in catalog.config_keys() if k in flat})
    order = catalog.top_level_order()
    ordered = {k: tree[k] for k in order if k in tree}
    for k in tree:
        ordered.setdefault(k, tree[k])
    return ordered


def _canonical_list(catalog: Catalog, key: str, value: List[Any]) -> List[Any]:
    allowed = list(catalog.key_info(key).values)
    return sorted(value, key=lambda v: allowed.index(v) if v in allowed else len(allowed))


# ---------------------------------------------------------------------------
# --set parsing
# ---------------------------------------------------------------------------


def parse_set_args(catalog: Catalog, sets: List[str]) -> Dict[str, Any]:
    keys = catalog.config_keys()
    out: Dict[str, Any] = {}
    diags: List[Diagnostic] = []
    for raw in sets:
        arg = "--set " + raw
        if "=" not in raw:
            diags.append(Diagnostic("expected path=value", source=arg, value=raw,
                                    hint="write --set KEY=VALUE, for example --set skills=false"))
            continue
        key, _, text = raw.partition("=")
        if key not in keys:
            near = _close(key, keys)
            hint = "did you mean %s?" % " or ".join(near) if near else "run 'generate --help' to list every key"
            diags.append(Diagnostic("unknown key", source=arg, path=key, value=text, hint=hint))
            continue
        if key in out:
            diags.append(Diagnostic("duplicate --set key", source=arg, path=key, value=text,
                                    hint="pass --set %s only once" % key))
            continue
        info = catalog.key_info(key)
        allowed = _allowed_labels(info.values) if info.type != "list" else _allowed_labels(info.values)
        value: Any = None
        ok = True
        if info.type == "boolean":
            if text in ("true", "false"):
                value = text == "true"
            else:
                ok = False
                hint = "write exactly true or false (yes, no, on, off, 1 and 0 are not accepted)"
        elif info.type == "integer":
            if re.fullmatch(r"[0-9]+", text):
                value = int(text)
                if info.values and value not in info.values:
                    ok = False
                    if key == "version":
                        hint = "unsupported version %d; this generator supports version %s" % (
                            value, ", ".join(str(v) for v in info.values))
                    else:
                        hint = "use one of the allowed values"
            else:
                ok = False
                hint = "write digits only, for example %s" % (info.values[0] if info.values else 1)
        elif info.type == "enum":
            if text in info.values:
                value = text
            else:
                ok = False
                near = _close(text, [str(v) for v in info.values])
                hint = "did you mean %s?" % near[0] if near else "use one of the allowed values"
        else:  # list
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
                ok = False
                hint = "write a JSON array, for example --set 'platforms=[\"cursor\",\"amp\"]' or --set platforms=[]"
            if ok:
                if not isinstance(parsed, list) or any(not isinstance(i, str) for i in parsed):
                    ok = False
                    hint = "write a JSON array of strings, for example --set 'platforms=[\"cursor\"]'"
                elif len(set(parsed)) != len(parsed):
                    ok = False
                    hint = "remove the duplicate entries"
                else:
                    bad = [i for i in parsed if i not in info.values]
                    if bad:
                        ok = False
                        near = _close(bad[0], [str(v) for v in info.values])
                        hint = "%r is not allowed%s" % (bad[0], "; did you mean %s?" % near[0] if near else "")
                    else:
                        value = parsed
        if not ok:
            diags.append(Diagnostic("invalid value (expected %s)" % info.type, source=arg, path=key,
                                    value=text, allowed=allowed, hint=hint))
            continue
        out[key] = value
    if diags:
        raise UsageError("invalid --set arguments", diags)
    return out


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


def _validator(catalog: Catalog, require_version: bool):
    import jsonschema

    schema = build_schema(catalog)
    if not require_version:
        schema = dict(schema)
        schema.pop("required", None)
    return jsonschema.Draft202012Validator(schema)


def _all_keys_hint(catalog: Catalog, dotted: str, siblings: List[str], prefix: str) -> str:
    near = [prefix + s for s in _close(dotted.rsplit(".", 1)[-1], siblings)]
    if not near:
        near = _close(dotted, catalog.config_keys())
    if near:
        return "did you mean %s?" % " or ".join(near)
    return "run 'generate --help' to list every key"


def validate_object(catalog: Catalog, obj: Any, source_label: str, require_version: bool = True) -> List[Diagnostic]:
    validator = _validator(catalog, require_version)
    diags: List[Diagnostic] = []
    for err in validator.iter_errors(obj):
        parts = list(err.path)
        path = _path_str(parts)
        kind = err.validator
        schema = err.schema if isinstance(err.schema, dict) else {}
        if kind == "additionalProperties":
            props = list(schema.get("properties", {}))
            prefix = (path + ".") if path else ""
            for key in sorted(k for k in err.instance if k not in props):
                full = prefix + key
                diags.append(Diagnostic(
                    "unknown key", source=source_label, path=full, value=_show(err.instance[key]),
                    allowed=[p for p in props if p != "$schema"],
                    hint=_all_keys_hint(catalog, full, [p for p in props if p != "$schema"], prefix),
                ))
            continue
        value = _show(err.instance)
        if kind == "required":
            missing = [m for m in schema.get("required", []) if m not in err.instance]
            for m in missing:
                diags.append(Diagnostic(
                    "missing required key", source=source_label, path=m,
                    hint="add 'version: 1' (a file containing only version: 1 selects every default)"
                    if m == "version" else "add the key %s" % m))
            continue
        if path == "version" and kind in ("const", "enum"):
            supported = [schema["const"]] if "const" in schema else list(schema.get("enum", []))
            diags.append(Diagnostic(
                "unsupported version", source=source_label, path=path, value=value,
                allowed=[str(s) for s in supported],
                hint="set 'version: %s'; this generator supports only that schema version"
                % " or ".join(str(s) for s in supported)))
            continue
        if kind == "type":
            expected = schema.get("type")
            allowed: List[str] = []
            hint = "use a value of type %s" % expected
            if expected == "boolean":
                allowed = ["true", "false"]
                if isinstance(err.instance, str) and err.instance in _BOOLISH:
                    hint = "write true or false (YAML 1.2 reads yes, no, on and off as text)"
                else:
                    hint = "write true or false"
            elif expected == "object":
                hint = "write a mapping of settings under %s" % (path or "the top level")
            elif expected == "array":
                hint = "write a list, for example platforms: [cursor, amp]"
            elif expected == "string" and "enum" in schema:
                allowed = [str(v) for v in schema["enum"]]
                hint = "use one of the allowed values"
            elif expected == "integer":
                hint = "write an integer without quotes"
            diags.append(Diagnostic("wrong type: expected %s" % expected, source=source_label, path=path,
                                    value=value, allowed=allowed, hint=hint))
            continue
        if kind == "enum":
            options = [str(v) for v in schema.get("enum", [])]
            near = _close(str(err.instance), options) if isinstance(err.instance, str) else []
            diags.append(Diagnostic(
                "value is not allowed", source=source_label, path=path, value=value, allowed=options,
                hint=("did you mean %s?" % near[0]) if near else "use one of the allowed values"))
            continue
        if kind == "uniqueItems":
            diags.append(Diagnostic("duplicate entries in a list", source=source_label, path=path, value=value,
                                    hint="list each entry once"))
            continue
        if kind == "const":
            diags.append(Diagnostic("value is not allowed", source=source_label, path=path, value=value,
                                    allowed=[str(schema.get("const"))], hint="use the allowed value"))
            continue
        diags.append(Diagnostic(err.message, source=source_label, path=path or None, value=value))
    diags.sort(key=lambda d: (d.path or "", d.message))
    return diags


def validate_flat(catalog: Catalog, flat: Dict[str, Any], source_label: str) -> List[Diagnostic]:
    return validate_object(catalog, _nest_plain(flat), source_label, require_version=False)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def _holds(cond: Dict[str, Any], final: Dict[str, Any]) -> bool:
    actual = final.get(cond["key"])
    if "contains" in cond:
        return isinstance(actual, list) and cond["contains"] in actual
    expected = cond["equals"]
    return type(actual) is type(expected) and actual == expected


def _omitted_value(catalog: Catalog, key: str, final: Dict[str, Any]) -> Any:
    """What ``key`` would resolve to if omitted, given the other final values."""
    spec = catalog.key_info(key).default
    if isinstance(spec, dict) and set(spec) == {"inherit"}:
        return final[spec["inherit"]]
    if isinstance(spec, dict) and set(spec) == {"contains"}:
        c = spec["contains"]
        return c["value"] in final[c["key"]]
    return copy.deepcopy(spec)


def evaluate_layers(catalog: Catalog, layers: List[Tuple[Dict[str, Any], str]]) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Flat final values and source labels; no semantic (dependency) checks."""
    explicit: Dict[str, Tuple[Any, str]] = {}
    for flat, label in layers:
        for k, v in flat.items():
            explicit[k] = (copy.deepcopy(v), label)
    final: Dict[str, Any] = {}
    sources: Dict[str, str] = {}

    def get(key: str, stack: Tuple[str, ...] = ()) -> None:
        if key in final:
            return
        if key in stack:  # pragma: no cover - the catalog validator forbids cycles
            raise UsageError("circular default for %s" % key)
        if key in explicit:
            final[key], sources[key] = explicit[key]
            return
        spec = catalog.key_info(key).default
        if isinstance(spec, dict) and set(spec) == {"inherit"}:
            get(spec["inherit"], stack + (key,))
            final[key] = copy.deepcopy(final[spec["inherit"]])
            sources[key] = "inherited:" + spec["inherit"]
        elif isinstance(spec, dict) and set(spec) == {"contains"}:
            c = spec["contains"]
            get(c["key"], stack + (key,))
            final[key] = c["value"] in final[c["key"]]
            sources[key] = "derived:" + c["key"]
        else:
            final[key] = copy.deepcopy(spec)
            sources[key] = "default"

    for key in catalog.config_keys():
        get(key)
    for key in catalog.config_keys():
        if catalog.key_info(key).type == "list":
            final[key] = _canonical_list(catalog, key, final[key])
    return final, sources


def _describe(key: str, final: Dict[str, Any], sources: Dict[str, str]) -> str:
    return "%s=%s (from %s)" % (key, _show(final.get(key)), sources.get(key, "default"))


def _cond_text(cond: Dict[str, Any]) -> str:
    if "contains" in cond:
        return "%s to contain %s" % (cond["key"], cond["contains"])
    return "%s to be %s" % (cond["key"], _show(cond["equals"]))


def _cond_fix(cond: Dict[str, Any]) -> str:
    if "contains" in cond:
        return "add %s to %s" % (cond["contains"], cond["key"])
    return "set %s to %s" % (cond["key"], _show(cond["equals"]))


def dependency_diagnostics(catalog: Catalog, final: Dict[str, Any], sources: Dict[str, str]) -> List[Diagnostic]:
    diags: List[Diagnostic] = []
    for key in catalog.config_keys():
        info = catalog.key_info(key)
        for req in info.requires:
            if isinstance(req, dict):
                when, then = req["when"], req["then"]
                if _holds(when, final) and not _holds(then, final):
                    diags.append(Diagnostic(
                        "conflicting choices: %s requires %s, but %s. %s" % (
                            _describe(when["key"], final, sources), _cond_text(then),
                            _describe(then["key"], final, sources), req.get("message", "")),
                        path="%s, %s" % (when["key"], then["key"]), value=_show(final.get(when["key"])),
                        hint="%s, or set %s to %s" % (_cond_fix(then), when["key"],
                                                      _show(not when["equals"]) if isinstance(when.get("equals"), bool) else "another value")))
            else:
                dep = "rules." + str(req)
                if dep in final and final.get(key) is True and final[dep] is False:
                    diags.append(Diagnostic(
                        "conflicting choices: %s requires %s, but %s" % (
                            _describe(key, final, sources), dep, _describe(dep, final, sources)),
                        path="%s, %s" % (key, dep), value="true",
                        hint="set %s to true, or set %s to false" % (dep, key)))
        for con in info.conflicts:
            if isinstance(con, dict):
                when, other = con["when"], con["with"]
                if _holds(when, final) and _holds(other, final):
                    diags.append(Diagnostic(
                        "conflicting choices: %s cannot be combined with %s. %s" % (
                            _describe(when["key"], final, sources), _describe(other["key"], final, sources),
                            con.get("message", "")),
                        path="%s, %s" % (when["key"], other["key"]), value=_show(final.get(when["key"])),
                        hint="change one of the two settings"))
            else:
                other = "rules." + str(con)
                if other in final and final.get(key) is True and final[other] is True:
                    diags.append(Diagnostic(
                        "conflicting choices: %s cannot be combined with %s" % (
                            _describe(key, final, sources), _describe(other, final, sources)),
                        path="%s, %s" % (key, other), value="true",
                        hint="set %s or %s to false" % (key, other)))
    return diags


def resolve(catalog: Catalog, *, file_config: Optional[Dict[str, Any]], file_label: Optional[str],
            interactive: Optional[Dict[str, Any]] = None,
            cli_sets: Optional[Dict[str, Any]] = None, check: bool = True) -> Resolved:
    diags: List[Diagnostic] = []
    file_flat: Dict[str, Any] = {}
    if file_config is not None:
        found = validate_object(catalog, file_config, file_label or "config")
        diags += found
        if not found:
            file_flat = flatten(file_config)
    if interactive:
        diags += validate_flat(catalog, interactive, "interactive input")
    if cli_sets:
        diags += validate_flat(catalog, cli_sets, "--set")
    if diags:
        raise UsageError("invalid configuration", diags)
    layers = [
        (file_flat, "file:" + (file_label or "config")),
        (dict(interactive or {}), "interactive"),
        (dict(cli_sets or {}), "cli"),
    ]
    final, sources = evaluate_layers(catalog, layers)
    if check:
        problems = dependency_diagnostics(catalog, final, sources)
        if problems:
            raise UsageError("conflicting choices in the final selection", problems)
    return Resolved(config=nest(catalog, final), sources={k: sources[k] for k in catalog.config_keys()})


# ---------------------------------------------------------------------------
# Saved form
# ---------------------------------------------------------------------------


def minimal_config(catalog: Catalog, resolved: Resolved, keep_explicit: Set[str],
                   schema_url: Optional[str] = None) -> Dict[str, Any]:
    """Keys that differ from what defaults and inheritance would give, plus
    ``version`` and every key in ``keep_explicit`` (explicit overrides)."""
    final = flatten(resolved.config)
    chosen: Dict[str, Any] = {}
    for key in catalog.config_keys():
        if key == "version" or key in keep_explicit or final[key] != _omitted_value(catalog, key, final):
            chosen[key] = copy.deepcopy(final[key])
    tree = nest(catalog, chosen)
    if schema_url:
        tree = dict([("$schema", schema_url)] + list(tree.items()))
    return tree


_PLAIN_KEY = re.compile(r"^[A-Za-z$][A-Za-z0-9_.$-]*$")
_PLAIN_VALUE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_RESERVED = {"true", "false", "null", "yes", "no", "on", "off", "y", "n", "~"}


def _yaml_scalar(value: Any, is_key: bool = False) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    pattern = _PLAIN_KEY if is_key else _PLAIN_VALUE
    if pattern.match(text) and text.lower() not in _RESERVED:
        return text
    return json.dumps(text, ensure_ascii=False)


def _yaml_lines(obj: Dict[str, Any], indent: int) -> List[str]:
    pad = "  " * indent
    lines: List[str] = []
    for key, value in obj.items():
        k = _yaml_scalar(key, is_key=True)
        if isinstance(value, dict):
            if value:
                lines.append("%s%s:" % (pad, k))
                lines.extend(_yaml_lines(value, indent + 1))
            else:
                lines.append("%s%s: {}" % (pad, k))
        elif isinstance(value, list):
            if value:
                lines.append("%s%s:" % (pad, k))
                lines.extend("%s  - %s" % (pad, _yaml_scalar(v)) for v in value)
            else:
                lines.append("%s%s: []" % (pad, k))
        else:
            lines.append("%s%s: %s" % (pad, k, _yaml_scalar(value)))
    return lines


def _json_text(value: Any, indent: int) -> str:
    pad = "  " * indent
    if isinstance(value, dict):
        if not value:
            return "{}"
        if len(value) == 1 and indent > 0:
            (k, v), = value.items()
            if not isinstance(v, (dict, list)):
                return "{ %s: %s }" % (json.dumps(k), json.dumps(v))
        items = ["%s  %s: %s" % (pad, json.dumps(k), _json_text(v, indent + 1)) for k, v in value.items()]
        return "{\n" + ",\n".join(items) + "\n" + pad + "}"
    if isinstance(value, list):
        return "[" + ", ".join(json.dumps(v) for v in value) + "]"
    return json.dumps(value)


def dump_config(obj: Dict[str, Any], fmt: str) -> str:
    """Deterministic text. YAML: block style, 2-space indent. JSON: 2-space
    indent, objects with one scalar entry and lists of scalars stay on one line."""
    if fmt == "json":
        return _json_text(obj, 0) + "\n"
    if fmt != "yaml":
        raise ValueError("unknown format %r" % fmt)
    return "\n".join(_yaml_lines(obj, 0)) + "\n"
