"""Derive the published JSON Schema (draft 2020-12) from the catalog.

Public API::

    build_schema(catalog) -> dict
    render_schema(catalog) -> str          exact bytes of schemas/ai-rules.v1.schema.json
    schema_problems(catalog, root) -> list[str]     staleness of the committed file
    example_problems(catalog, root) -> list[str]    example configs validate
    SCHEMA_RELPATH

Objects are closed at every depth. Key order follows the catalog, so output is
deterministic. Cross-key dependencies are semantic checks made by the
resolver, not by this schema.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from .catalog import Catalog

SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_RELPATH = "schemas/ai-rules.v1.schema.json"
EXAMPLES_RELDIR = "examples/generator"


class _Leaf:
    def __init__(self, schema: Dict[str, Any]) -> None:
        self.schema = schema


def _property(catalog: Catalog, key: str) -> Dict[str, Any]:
    info = catalog.key_info(key)
    default = catalog.effective_default(key)
    prop: Dict[str, Any] = {}
    if info.type == "boolean":
        prop["type"] = "boolean"
    elif info.type == "integer":
        prop["type"] = "integer"
        if len(info.values) == 1:
            prop["const"] = info.values[0]
        elif info.values:
            prop["enum"] = list(info.values)
    elif info.type == "enum":
        prop["type"] = "string"
        prop["enum"] = list(info.values)
    else:
        prop["type"] = "array"
        prop["items"] = {"type": "string", "enum": list(info.values)}
        prop["uniqueItems"] = True
    prop["description"] = info.help
    prop["default"] = default
    if info.deprecated:
        prop["deprecated"] = True
    return prop


def build_schema(catalog: Catalog) -> Dict[str, Any]:
    tree: Dict[str, Any] = {}
    for key in catalog.config_keys():
        node = tree
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = _Leaf(_property(catalog, key))

    def to_schema(name: str, node: Any) -> Dict[str, Any]:
        if isinstance(node, _Leaf):
            return node.schema
        props = {k: to_schema(k, v) for k, v in node.items()}
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": props,
            "description": "Settings under %s." % name,
        }

    properties: Dict[str, Any] = {
        "$schema": {
            "type": "string",
            "description": "Optional editor metadata. It is accepted and never fetched.",
        }
    }
    for name in catalog.top_level_order():
        if name in tree:
            properties[name] = to_schema(name, tree[name])
    raw = catalog.raw.get("schema", {})
    return {
        "$schema": SCHEMA_DRAFT,
        "$id": raw.get("id", ""),
        "title": raw.get("title", ""),
        "description": raw.get("description", ""),
        "type": "object",
        "additionalProperties": False,
        "required": ["version"],
        "properties": properties,
    }


def render_schema(catalog: Catalog) -> str:
    return json.dumps(build_schema(catalog), indent=2, ensure_ascii=True) + "\n"


def schema_problems(catalog: Catalog, package_root: Path) -> List[str]:
    path = Path(package_root) / SCHEMA_RELPATH
    fix = "run: python -m ai_rules_generator.dev schema --write"
    if not path.is_file():
        return ["schema %s is missing; %s" % (SCHEMA_RELPATH, fix)]
    if path.read_text(encoding="utf-8") != render_schema(catalog):
        return ["stale schema: %s does not match generator/catalog.json; %s" % (SCHEMA_RELPATH, fix)]
    return []


def load_example(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return json.loads(text)
    from ruamel.yaml import YAML  # imported lazily: only the dev tools need it

    return YAML(typ="safe").load(text)


def example_problems(catalog: Catalog, package_root: Path) -> List[str]:
    import jsonschema

    root = Path(package_root)
    schema = build_schema(catalog)
    validator = jsonschema.Draft202012Validator(schema)
    out: List[str] = []
    base = root / EXAMPLES_RELDIR
    if not base.is_dir():
        return ["examples directory %s is missing" % EXAMPLES_RELDIR]
    files = sorted(p for p in base.rglob("*") if p.suffix in (".yaml", ".yml", ".json"))
    if not files:
        out.append("no example configs found under %s" % EXAMPLES_RELDIR)
    for f in files:
        rel = f.relative_to(root).as_posix()
        try:
            data = load_example(f)
        except Exception as exc:  # noqa: BLE001 - report any parse failure
            out.append("example %s does not parse: %s" % (rel, exc))
            continue
        for err in sorted(validator.iter_errors(data), key=lambda e: list(map(str, e.path))):
            loc = ".".join(map(str, err.path)) or "(root)"
            out.append("example %s: %s: %s" % (rel, loc, err.message))
    return out
