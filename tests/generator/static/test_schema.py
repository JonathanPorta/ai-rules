"""Schema contract: derived from the catalog, closed, and enforced on example configs."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

import jsonschema
from ruamel.yaml import YAML

from ai_rules_generator.catalog import Catalog, load_catalog
from ai_rules_generator.schema import (
    SCHEMA_RELPATH,
    build_schema,
    example_problems,
    render_schema,
    schema_problems,
)

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "examples" / "generator"


def walk_objects(node, path="$"):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield path, node
        for k, v in node.items():
            yield from walk_objects(v, "%s.%s" % (path, k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk_objects(v, "%s[%d]" % (path, i))


class SchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog(ROOT)
        cls.schema = build_schema(cls.catalog)
        cls.validator = jsonschema.Draft202012Validator(cls.schema)

    def errors(self, doc):
        return list(self.validator.iter_errors(doc))

    def test_committed_schema_is_current_byte_for_byte(self):
        committed = (ROOT / SCHEMA_RELPATH).read_bytes()
        self.assertEqual(committed, render_schema(self.catalog).encode("utf-8"))
        self.assertTrue(committed.endswith(b"\n"))
        self.assertEqual(schema_problems(self.catalog, ROOT), [])

    def test_catalog_mutation_makes_the_schema_stale(self):
        raw = copy.deepcopy(self.catalog.raw)
        raw["settings"][1]["help"] += " Changed."
        mutated = Catalog.from_dict(raw)
        self.assertNotEqual((ROOT / SCHEMA_RELPATH).read_text(encoding="utf-8"), render_schema(mutated))
        self.assertTrue(any("stale schema" in p for p in schema_problems(mutated, ROOT)))

    def test_render_is_deterministic(self):
        self.assertEqual(render_schema(self.catalog), render_schema(load_catalog(ROOT)))

    def test_schema_is_a_valid_2020_12_schema(self):
        jsonschema.Draft202012Validator.check_schema(self.schema)
        self.assertEqual(self.schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertTrue(self.schema["$id"])
        self.assertEqual(self.schema["required"], ["version"])

    def test_every_object_is_closed_at_every_depth(self):
        found = list(walk_objects(self.schema))
        self.assertGreaterEqual(len(found), 4)  # root, workflows, domains, rules, agents
        for path, node in found:
            self.assertIs(node.get("additionalProperties"), False, path)

    def test_every_config_key_has_description_default_and_cli(self):
        for key in self.catalog.config_keys():
            node = self.schema
            for part in key.split("."):
                node = node["properties"][part]
            self.assertTrue(node.get("description", "").strip(), key)
            self.assertIn("default", node, key)
            self.assertEqual(node["default"], self.catalog.effective_default(key), key)
            info = self.catalog.key_info(key)
            self.assertTrue(info.help.strip() and info.example.strip() and info.cli.strip(), key)
        self.assertIs(self.schema["properties"]["platforms"]["uniqueItems"], True)
        self.assertIn("$schema", self.schema["properties"])

    def test_defaults_validate_against_their_own_schema(self):
        self.assertEqual(self.errors(self.catalog.default_config()), [])

    def test_examples_validate(self):
        self.assertEqual(example_problems(self.catalog, ROOT), [])
        files = sorted(p.relative_to(EXAMPLES).as_posix() for p in EXAMPLES.rglob("*") if p.suffix in (".yaml", ".json"))
        self.assertEqual(files, ["minimal/ai-rules.yaml", "vault/ai-rules.json", "vault/ai-rules.yaml"])

    def test_vault_yaml_and_json_are_equal(self):
        yaml_doc = YAML(typ="safe").load((EXAMPLES / "vault" / "ai-rules.yaml").read_text(encoding="utf-8"))
        json_doc = json.loads((EXAMPLES / "vault" / "ai-rules.json").read_text(encoding="utf-8"))
        self.assertEqual(yaml_doc, json_doc)
        self.assertEqual(
            yaml_doc,
            {
                "version": 1,
                "workflows": {"shared-local": "edit-only", "remote-github": "pull-request"},
                "domains": {"design": False},
                "rules": {"human-copyable-outputs": False},
            },
        )

    def test_minimal_example_is_version_only(self):
        doc = YAML(typ="safe").load((EXAMPLES / "minimal" / "ai-rules.yaml").read_text(encoding="utf-8"))
        self.assertEqual(doc, {"version": 1})

    def test_accepts_editor_metadata_and_every_enum_value(self):
        self.assertEqual(self.errors({"$schema": "./x.json", "version": 1}), [])
        for v in ("standard", "edit-only"):
            self.assertEqual(self.errors({"version": 1, "workflows": {"shared-local": v}}), [])
        for v in ("standard", "pull-request"):
            self.assertEqual(self.errors({"version": 1, "workflows": {"remote-github": v}}), [])
        self.assertEqual(self.errors({"version": 1, "platforms": []}), [])
        self.assertEqual(self.errors({"version": 1, "platforms": ["cursor", "windsurf", "amp"]}), [])

    def test_negative_cases_are_rejected(self):
        cases = {
            "unknown top-level key": {"version": 1, "extra": True},
            "unknown nested key": {"version": 1, "workflows": {"foo": "standard"}},
            "unknown rule": {"version": 1, "rules": {"prd": False}},
            "wrong type": {"version": 1, "skills": "yes"},
            "bad enum": {"version": 1, "workflows": {"shared-local": "pull-request"}},
            "duplicate platform": {"version": 1, "platforms": ["claude", "claude"]},
            "unknown platform": {"version": 1, "platforms": ["emacs"]},
            "version 2": {"version": 2},
            "string version": {"version": "1"},
            "missing version": {"skills": True},
            "non-object": [],
        }
        for name, doc in cases.items():
            self.assertTrue(self.errors(doc), name)


if __name__ == "__main__":
    unittest.main()
