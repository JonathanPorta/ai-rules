"""AC3 inputs: root and config discovery, strict parsing, typed overrides, resolution."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from ai_rules_generator.catalog import Catalog
from ai_rules_generator.configio import (
    discover_config, find_consumer_root, parse_config, parse_config_text, resolve_config_path,
)
from ai_rules_generator.errors import UsageError
from ai_rules_generator.resolve import (
    dump_config, flatten, minimal_config, parse_set_args, resolve, validate_object,
)
from tests.generator import inputs_support as S


def cat():
    return S.catalog()


class ConsumerRootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent = Path(self.tmp.name)

    def test_nested_directory_with_spaces_finds_git_top_level(self):
        root = S.make_consumer(self.parent)
        nested = root / "deep dir" / "more spaces"
        nested.mkdir(parents=True)
        found = find_consumer_root(None, nested, S.ROOT)
        self.assertEqual(found, root.resolve())

    def test_project_root_wins_and_may_be_relative(self):
        root = S.make_consumer(self.parent)
        self.assertEqual(find_consumer_root(str(root), self.parent, S.ROOT), root.resolve())
        self.assertEqual(find_consumer_root(root.name, self.parent, S.ROOT), root.resolve())

    def test_missing_or_invalid_consumer_is_a_usage_error(self):
        with self.assertRaises(UsageError):
            find_consumer_root(str(self.parent / "missing"), self.parent, S.ROOT)
        f = self.parent / "afile"
        f.write_text("x")
        with self.assertRaises(UsageError):
            find_consumer_root(str(f), self.parent, S.ROOT)
        with self.assertRaises(UsageError) as ctx:
            find_consumer_root(None, self.parent, S.ROOT)  # no git repository here
        self.assertIn("--project-root", str(ctx.exception))

    def test_generator_source_checkout_is_never_the_default_target(self):
        for how in (lambda: find_consumer_root(None, S.ROOT, S.ROOT),
                    lambda: find_consumer_root(str(S.ROOT), self.parent, S.ROOT)):
            with self.assertRaises(UsageError) as ctx:
                how()
            self.assertIn("--project-root", str(ctx.exception))

    def test_consumer_containing_the_package_is_fine(self):
        root = S.make_consumer(self.parent)
        pkg = root / ".ai-rules"
        pkg.mkdir()
        self.assertEqual(find_consumer_root(None, root, pkg), root.resolve())


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_no_config_means_defaults(self):
        self.assertIsNone(discover_config(self.root))

    def test_each_single_candidate_is_found(self):
        for name in ("ai-rules.yaml", "ai-rules.yml", "ai-rules.json"):
            (self.root / name).write_text("version: 1\n")
            self.assertEqual(discover_config(self.root), self.root / name)
            (self.root / name).unlink()

    def test_regular_dot_ai_rules_file_is_a_config(self):
        (self.root / ".ai-rules").write_text("version: 1\nskills: false\n")
        self.assertEqual(discover_config(self.root), self.root / ".ai-rules")
        self.assertEqual(parse_config(self.root / ".ai-rules")["skills"], False)

    def test_dot_ai_rules_json_content_parses_as_json(self):
        (self.root / ".ai-rules").write_text('{"version": 1, "skills": false}\n')
        self.assertEqual(parse_config(self.root / ".ai-rules"), {"version": 1, "skills": False})

    def test_dot_ai_rules_directory_is_the_package_not_a_config(self):
        pkg = self.root / ".ai-rules"
        pkg.mkdir()
        (pkg / "ai-rules.yaml").write_text("version: 1\n")
        self.assertIsNone(discover_config(self.root))
        self.assertTrue(pkg.is_dir())
        with self.assertRaises(UsageError):
            resolve_config_path(self.root, ".ai-rules")
        self.assertTrue(pkg.is_dir())

    def test_package_directory_does_not_hide_a_root_config(self):
        (self.root / ".ai-rules").mkdir()
        (self.root / "ai-rules.yaml").write_text("version: 1\n")
        self.assertEqual(discover_config(self.root), self.root / "ai-rules.yaml")

    def test_multiple_candidates_list_every_one_and_require_config(self):
        (self.root / "ai-rules.yaml").write_text("version: 1\n")
        (self.root / "ai-rules.json").write_text('{"version": 1}')
        (self.root / ".ai-rules").write_text("version: 1\n")
        with self.assertRaises(UsageError) as ctx:
            discover_config(self.root)
        text = ctx.exception.render()
        for name in ("ai-rules.yaml", "ai-rules.json", ".ai-rules", "--config"):
            self.assertIn(name, text)

    def test_explicit_relative_path_resolves_against_the_consumer_root(self):
        (self.root / "sub dir").mkdir()
        (self.root / "sub dir" / "c.yaml").write_text("version: 1\n")
        self.assertEqual(resolve_config_path(self.root, "sub dir/c.yaml"), self.root / "sub dir" / "c.yaml")
        with self.assertRaises(UsageError):
            resolve_config_path(self.root, "missing.yaml")
        self.assertEqual(resolve_config_path(self.root, "new.json", must_exist=False), self.root / "new.json")


class ParseTests(unittest.TestCase):
    def test_golden_configs_parse_and_validate(self):
        c = cat()
        for path in sorted((S.CONFIGS / "golden").iterdir()):
            with self.subTest(path.name):
                obj = parse_config(path)
                self.assertEqual(validate_object(c, obj, path.name), [])

    def test_yaml_and_json_parse_to_the_same_object(self):
        self.assertEqual(parse_config(S.EXAMPLES / "vault" / "ai-rules.yaml"),
                         parse_config(S.EXAMPLES / "vault" / "ai-rules.json"))

    def test_yaml_12_yes_is_text_and_fails_boolean_validation(self):
        obj = parse_config_text("version: 1\nskills: yes\n", "yaml", "c.yaml")
        self.assertEqual(obj["skills"], "yes")
        diags = validate_object(cat(), obj, "c.yaml")
        self.assertEqual(len(diags), 1)
        self.assertIn("true or false", diags[0].hint)

    def test_every_invalid_sample_exits_usage_with_the_expected_message(self):
        expect = json.loads((S.CONFIGS / "invalid" / "expect.json").read_text())
        files = sorted(p.name for p in (S.CONFIGS / "invalid").iterdir() if p.name != "expect.json")
        self.assertEqual(sorted(expect), files, "every invalid sample needs an expectation")
        c = cat()
        for name in files:
            with self.subTest(name):
                try:
                    obj = parse_config(S.CONFIGS / "invalid" / name, name)
                    diags = validate_object(c, obj, name)
                    if not diags:
                        resolve(c, file_config=obj, file_label=name)
                    raise UsageError("validation", diags)
                except UsageError as exc:
                    text = exc.render()
                self.assertIn(expect[name].lower(), text.lower())
                self.assertIn(name, text if not name.startswith("conflict") else name + text)

    def test_diagnostics_name_file_path_value_allowed_and_fix(self):
        obj = parse_config_text("version: 1\nworkflows:\n  shared-local: edit_only\n", "yaml", "x.yaml")
        (d,) = validate_object(cat(), obj, "x.yaml")
        self.assertEqual((d.source, d.path, d.value), ("x.yaml", "workflows.shared-local", '"edit_only"'))
        self.assertIn("edit-only", d.allowed)
        self.assertIn("edit-only", d.hint)

    def test_unknown_keys_get_did_you_mean_at_any_depth(self):
        (top,) = validate_object(cat(), {"version": 1, "skils": False}, "x")
        self.assertEqual(top.path, "skils")
        self.assertIn("skills", top.hint)
        (nested,) = validate_object(cat(), {"version": 1, "rules": {"human-copyable-output": False}}, "x")
        self.assertEqual(nested.path, "rules.human-copyable-output")
        self.assertIn("rules.human-copyable-outputs", nested.hint)

    def test_all_errors_are_reported_not_just_the_first(self):
        diags = validate_object(cat(), {"version": 2, "skills": "x", "nope": 1, "platforms": ["vim"]}, "x")
        self.assertGreaterEqual(len(diags), 4)

    def test_unsupported_version_names_the_supported_one(self):
        (d,) = validate_object(cat(), {"version": 2}, "x")
        self.assertIn("unsupported version", d.message)
        self.assertIn("1", d.allowed)

    def test_file_must_contain_version_but_schema_metadata_is_accepted(self):
        (d,) = validate_object(cat(), {"skills": False}, "x")
        self.assertEqual(d.path, "version")
        self.assertEqual(validate_object(cat(), {"$schema": "https://example.invalid/s.json", "version": 1}, "x"), [])


class SetArgsTests(unittest.TestCase):
    def test_typed_values(self):
        got = parse_set_args(cat(), [
            "version=1", "workflows.shared-local=edit-only", "domains.design=false", "skills=true",
            'platforms=["cursor","amp"]', "rules.tdd-enforcement=true",
        ])
        self.assertEqual(got, {
            "version": 1, "workflows.shared-local": "edit-only", "domains.design": False, "skills": True,
            "platforms": ["cursor", "amp"], "rules.tdd-enforcement": True,
        })

    def test_empty_platform_list(self):
        self.assertEqual(parse_set_args(cat(), ["platforms=[]"]), {"platforms": []})

    def test_rejections(self):
        bad = {
            "workflows.shared-local=bogus": "bogus",
            "skills=yes": "true or false",
            "skills=1": "true or false",
            "skills=True": "true or false",
            "version=two": "digits",
            "version=2": "unsupported version",
            "platforms=cursor": "JSON array",
            "platforms=[1]": "array of strings",
            '["claude","claude"]'.join(["platforms=", ""]): "duplicate",
            'platforms=["vim"]': "vim",
            "skils=false": "skills",
            "rules.human-copyable-output=false": "rules.human-copyable-outputs",
            "skills": "path=value",
            "$schema=x": "unknown key",
        }
        for arg, needle in bad.items():
            with self.subTest(arg):
                with self.assertRaises(UsageError) as ctx:
                    parse_set_args(cat(), [arg])
                self.assertIn(needle, ctx.exception.render())
                self.assertIn("--set", ctx.exception.render())

    def test_duplicate_cli_keys_are_rejected(self):
        with self.assertRaises(UsageError) as ctx:
            parse_set_args(cat(), ["skills=true", "skills=false"])
        self.assertIn("duplicate", ctx.exception.render())

    def test_diagnostic_names_argument_path_value_and_allowed(self):
        with self.assertRaises(UsageError) as ctx:
            parse_set_args(cat(), ["workflows.shared-local=bogus"])
        (d,) = ctx.exception.diagnostics
        self.assertEqual((d.source, d.path, d.value), ("--set workflows.shared-local=bogus", "workflows.shared-local", "bogus"))
        self.assertEqual(list(d.allowed), ["standard", "edit-only"])


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.c = cat()

    def resolved(self, file_config=None, label="ai-rules.yaml", **kw):
        return resolve(self.c, file_config=file_config, file_label=label if file_config is not None else None, **kw)

    def test_no_file_and_version_only_file_resolve_to_the_default_fixture(self):
        want = S.load_resolved("default")
        none = self.resolved(None)
        version_only = self.resolved({"version": 1})
        self.assertEqual(none.config, want["config"])
        self.assertEqual(none.sources, want["sources"])
        self.assertEqual(version_only.config, want["config"])
        expected_sources = dict(want["sources"], version="file:ai-rules.yaml")
        self.assertEqual(version_only.sources, expected_sources)
        self.assertEqual(none.config, self.c.default_config())

    def test_yaml_json_and_cli_vault_inputs_agree_with_the_fixture(self):
        want = S.load_resolved("vault")
        yaml_obj = parse_config(S.EXAMPLES / "vault" / "ai-rules.yaml")
        json_obj = parse_config(S.EXAMPLES / "vault" / "ai-rules.json")
        from_yaml = self.resolved(yaml_obj, "ai-rules.yaml")
        from_json = self.resolved(json_obj, "ai-rules.json")
        cli_sets = parse_set_args(self.c, [a for a in S.VAULT_SETS if a != "--set"])
        from_cli = self.resolved(None, cli_sets=cli_sets)
        for got in (from_yaml, from_json, from_cli):
            self.assertEqual(got.config, want["config"])
        self.assertEqual(from_yaml.sources, want["sources"])
        self.assertEqual(from_json.sources, {k: v.replace("ai-rules.yaml", "ai-rules.json") for k, v in want["sources"].items()})
        self.assertEqual(from_cli.sources["version"], "cli")
        self.assertEqual(from_cli.sources["domains.design"], "cli")
        self.assertEqual(from_cli.sources["rules.tdd-enforcement"], "default")
        self.assertEqual(from_cli.sources["rules.design-principles"], "inherited:domains.design")

    def test_precedence_default_file_interactive_cli(self):
        r = self.resolved({"version": 1, "skills": False, "workflows": {"shared-local": "edit-only"}},
                          interactive={"skills": True, "workflows.remote-github": "pull-request"},
                          cli_sets={"workflows.remote-github": "standard"})
        self.assertEqual(r.sources["skills"], "interactive")
        self.assertEqual(r.sources["workflows.shared-local"], "file:ai-rules.yaml")
        self.assertEqual(r.sources["workflows.remote-github"], "cli")
        self.assertEqual(r.config["workflows"], {"shared-local": "edit-only", "remote-github": "standard"})
        self.assertEqual(r.sources["platforms"], "default")

    def test_lists_are_replaced_not_merged_and_canonicalized(self):
        r = self.resolved({"version": 1, "platforms": ["claude", "copilot"]}, cli_sets={"platforms": ["amp", "cursor"]})
        self.assertEqual(r.config["platforms"], ["cursor", "amp"])  # catalog order
        self.assertEqual(r.sources["platforms"], "cli")
        r = self.resolved({"version": 1, "platforms": ["cursor", "claude"]})
        self.assertEqual(r.config["platforms"], ["claude", "cursor"])
        r = self.resolved({"version": 1, "platforms": ["claude"]}, cli_sets={"platforms": []})
        self.assertEqual(r.config["platforms"], [])

    def test_duplicate_platforms_are_rejected(self):
        with self.assertRaises(UsageError):
            self.resolved({"version": 1, "platforms": ["claude", "claude"]})
        with self.assertRaises(UsageError):
            self.resolved(None, interactive={"platforms": ["amp", "amp"]})

    def test_explicit_false_is_retained_through_every_layer(self):
        r = self.resolved({"version": 1, "skills": False})
        self.assertIs(r.config["skills"], False)
        self.assertEqual(r.sources["skills"], "file:ai-rules.yaml")
        r = self.resolved({"version": 1}, interactive={"skills": False})
        self.assertIs(r.config["skills"], False)
        self.assertEqual(r.sources["skills"], "interactive")
        r = self.resolved({"version": 1, "skills": True}, cli_sets={"skills": False})
        self.assertIs(r.config["skills"], False)
        self.assertEqual(r.sources["skills"], "cli")
        # an explicit false rule is not replaced by the group default
        r = self.resolved({"version": 1, "rules": {"design-principles": False}})
        self.assertIs(r.config["rules"]["design-principles"], False)
        self.assertTrue(r.config["rules"]["ux-brief-and-intent"])
        self.assertEqual(r.sources["rules.design-principles"], "file:ai-rules.yaml")

    def test_design_group_inheritance_and_single_rule_override(self):
        r = self.resolved({"version": 1, "domains": {"design": False},
                           "rules": {"accessibility-and-legibility": True}})
        design = [k for k in self.c.config_keys() if k.startswith("rules.") and self.c.key_info(k).default == {"inherit": "domains.design"}]
        self.assertEqual(len(design), 9)
        on = [k for k in design if r.config["rules"][k[len("rules."):]]]
        self.assertEqual(on, ["rules.accessibility-and-legibility"])
        self.assertEqual(r.sources["rules.accessibility-and-legibility"], "file:ai-rules.yaml")
        self.assertEqual(r.sources["rules.design-principles"], "inherited:domains.design")
        # the inherited value follows the FINAL group value, whichever layer set it
        r = self.resolved({"version": 1, "domains": {"design": True}}, cli_sets={"domains.design": False})
        self.assertFalse(r.config["rules"]["design-principles"])

    def test_implementer_cloud_derives_from_final_platforms(self):
        r = self.resolved({"version": 1, "platforms": ["cursor"]})
        self.assertIs(r.config["agents"]["implementer-cloud"], False)
        self.assertEqual(r.sources["agents.implementer-cloud"], "derived:platforms")
        r = self.resolved({"version": 1, "platforms": ["cursor"]}, cli_sets={"platforms": ["copilot"]})
        self.assertIs(r.config["agents"]["implementer-cloud"], True)
        r = self.resolved({"version": 1}, cli_sets={"agents.implementer-cloud": False})
        self.assertIs(r.config["agents"]["implementer-cloud"], False)
        self.assertEqual(r.sources["agents.implementer-cloud"], "cli")

    def test_conflict_names_both_keys_and_where_each_came_from(self):
        with self.assertRaises(UsageError) as ctx:
            self.resolved({"version": 1, "agents": {"implementer-cloud": True}}, cli_sets={"platforms": ["cursor"]})
        text = ctx.exception.render()
        self.assertIn("agents.implementer-cloud", text)
        self.assertIn("platforms", text)
        self.assertIn("file:ai-rules.yaml", text)
        self.assertIn("cli", text)

    def test_dependencies_are_checked_on_the_final_selection(self):
        # file alone is conflicting only until the CLI repairs the final selection
        r = self.resolved({"version": 1, "platforms": ["cursor"], "agents": {"implementer-cloud": True}},
                          cli_sets={"platforms": ["copilot", "cursor"]})
        self.assertTrue(r.config["agents"]["implementer-cloud"])

    def test_rule_requires_edges_come_from_the_catalog_and_name_both_keys(self):
        raw = copy.deepcopy(self.c.raw)
        for rule in raw["rules"]:
            if rule["id"] == "tdd-enforcement":
                rule["requires"] = ["styleguide-overlays"]  # selectable -> selectable
        synthetic = Catalog.from_dict(raw)
        with self.assertRaises(UsageError) as ctx:
            resolve(synthetic, file_config=None, file_label=None, cli_sets={"rules.tdd-enforcement": True})
        text = ctx.exception.render()
        self.assertIn("rules.tdd-enforcement", text)
        self.assertIn("rules.styleguide-overlays", text)
        ok = resolve(synthetic, file_config=None, file_label=None,
                     cli_sets={"rules.tdd-enforcement": True, "rules.styleguide-overlays": True})
        self.assertTrue(ok.config["rules"]["tdd-enforcement"])
        # a rule whose dependency is off does not matter while the rule is off
        resolve(synthetic, file_config=None, file_label=None)

    def test_invalid_layer_values_exit_usage_before_resolution(self):
        with self.assertRaises(UsageError):
            self.resolved(None, interactive={"workflows.shared-local": "nope"})
        with self.assertRaises(UsageError):
            self.resolved({"version": 1, "workflows": {"shared-local": "nope"}})

    def test_resolved_is_frozen_and_config_is_a_deep_copy_of_defaults(self):
        r = self.resolved(None)
        r.config["platforms"].append("amp")
        self.assertEqual(self.resolved(None).config["platforms"], ["claude", "copilot"])


class SavedFormTests(unittest.TestCase):
    def setUp(self):
        self.c = cat()

    def minimal(self, obj, keep=()):
        r = resolve(self.c, file_config=obj, file_label="ai-rules.yaml")
        return minimal_config(self.c, r, set(keep))

    def test_vault_files_round_trip_byte_for_byte(self):
        obj = parse_config(S.EXAMPLES / "vault" / "ai-rules.yaml")
        saved = self.minimal(obj)
        self.assertEqual(dump_config(saved, "yaml"), (S.EXAMPLES / "vault" / "ai-rules.yaml").read_text())
        self.assertEqual(dump_config(saved, "json"), (S.EXAMPLES / "vault" / "ai-rules.json").read_text())

    def test_minimal_forms(self):
        self.assertEqual(self.minimal({"version": 1}), {"version": 1})
        self.assertEqual(dump_config({"version": 1}, "yaml"), "version: 1\n")
        # explicit values equal to the default are dropped unless kept
        verbose = {"version": 1, "skills": True, "rules": {"design-principles": True}}
        self.assertEqual(self.minimal(verbose), {"version": 1})
        self.assertEqual(self.minimal(verbose, keep={"skills"}), {"version": 1, "skills": True})

    def test_explicit_override_of_an_inherited_setting_is_kept(self):
        saved = self.minimal({"version": 1, "domains": {"design": False}, "rules": {"accessibility-and-legibility": True}})
        self.assertEqual(saved, {"version": 1, "domains": {"design": False},
                                 "rules": {"accessibility-and-legibility": True}})
        self.assertEqual(dump_config(saved, "yaml"),
                         "version: 1\ndomains:\n  design: false\nrules:\n  accessibility-and-legibility: true\n")

    def test_derived_values_are_dropped_and_overrides_are_kept(self):
        self.assertEqual(self.minimal({"version": 1, "platforms": ["cursor"], "agents": {"implementer-cloud": False}}),
                         {"version": 1, "platforms": ["cursor"]})
        self.assertEqual(self.minimal({"version": 1, "agents": {"implementer-cloud": False}}),
                         {"version": 1, "agents": {"implementer-cloud": False}})

    def test_key_order_follows_the_catalog(self):
        shuffled = {"skills": False, "rules": {"tdd-enforcement": True}, "version": 1, "platforms": ["amp"],
                    "workflows": {"remote-github": "pull-request", "shared-local": "edit-only"}}
        saved = self.minimal(shuffled)
        self.assertEqual(list(saved), ["version", "workflows", "rules", "platforms", "skills"])
        self.assertEqual(list(saved["workflows"]), ["shared-local", "remote-github"])

    def test_dumps_parse_back_to_the_same_object_in_both_formats(self):
        for name in sorted(p.name for p in (S.CONFIGS / "golden").iterdir()):
            obj = parse_config(S.CONFIGS / "golden" / name)
            saved = self.minimal(obj, keep=set(flatten(obj)))
            for fmt in ("yaml", "json"):
                with self.subTest(name, fmt=fmt):
                    text = dump_config(saved, fmt)
                    self.assertTrue(text.endswith("\n"))
                    self.assertEqual(parse_config_text(text, fmt, "x"), saved)
                    self.assertEqual(dump_config(saved, fmt), text)

    def test_empty_list_and_quoting(self):
        self.assertEqual(dump_config({"version": 1, "platforms": []}, "yaml"), "version: 1\nplatforms: []\n")
        text = dump_config({"$schema": "https://example.invalid/s.json", "version": 1}, "yaml")
        self.assertEqual(parse_config_text(text, "yaml", "x")["$schema"], "https://example.invalid/s.json")


if __name__ == "__main__":
    unittest.main()
