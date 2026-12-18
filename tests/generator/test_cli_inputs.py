"""AC3 command line: usage, discovery, resolution output, init rules and the engine seam."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_rules_generator import cli
from ai_rules_generator.engine import ConfigSave
from ai_rules_generator.errors import BlockedError
from ai_rules_generator.resolve import dump_config, flatten
from tests.generator import inputs_support as S


def sets(*pairs):
    out = []
    for p in pairs:
        out += ["--set", p]
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = S.make_consumer(Path(self.tmp.name))
        self.catalog = S.catalog()

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_cli(self, argv, **kw):
        kw.setdefault("cwd", self.root)
        return S.run_cli(argv, **kw)

    def print_config(self, extra, **kw):
        code, out, err, engine = self.run_cli(["generate", "--print-config"] + extra, **kw)
        self.assertEqual(code, 0, err)
        self.assertEqual(engine.calls, [])
        return json.loads(out)

    def assert_rejected(self, argv, needle=None, code=2, **kw):
        """Exit code, tree unchanged and the engine seam not called."""
        before = S.snapshot(self.root)
        got, out, err, engine = self.run_cli(argv, **kw)
        self.assertEqual(got, code, "argv=%r\nstdout=%s\nstderr=%s" % (argv, out, err))
        self.assertEqual(engine.calls, [], "the engine must not be called for %r" % (argv,))
        self.assertEqual(S.snapshot(self.root), before)
        self.assertNotIn("Traceback", err)
        if needle:
            self.assertIn(needle.lower(), (err + out).lower())
        return out, err


class PrintConfigTests(Base):
    def test_defaults_print_the_default_fixture(self):
        got = self.print_config([])
        want = S.load_resolved("default")
        self.assertEqual(got, want)
        self.assertEqual(list(got["sources"]), sorted(got["sources"]))
        self.assertEqual(list(got["config"]), ["version", "workflows", "domains", "rules", "platforms", "skills", "agents"])

    def test_no_file_default_answers_and_version_only_file_agree(self):
        none = self.print_config([])
        self.put("ai-rules.yaml", "version: 1\n")
        version_only = self.print_config([])
        self.assertEqual(none["config"], version_only["config"])
        self.assertEqual(version_only["sources"]["version"], "file:ai-rules.yaml")
        again = self.print_config(["--no-config"])
        self.assertEqual(again, none)

    def test_vault_yaml_json_and_cli_forms_agree_with_the_fixture(self):
        want = S.load_resolved("vault")
        self.put("ai-rules.yaml", (S.EXAMPLES / "vault" / "ai-rules.yaml").read_text())
        from_yaml = self.print_config([])
        self.assertEqual(from_yaml, want)
        (self.root / "ai-rules.yaml").unlink()
        self.put("ai-rules.json", (S.EXAMPLES / "vault" / "ai-rules.json").read_text())
        from_json = self.print_config([])
        self.assertEqual(from_json["config"], want["config"])
        self.assertEqual(from_json["sources"]["domains.design"], "file:ai-rules.json")
        from_cli = self.print_config(["--no-config"] + S.VAULT_SETS)
        self.assertEqual(from_cli["config"], want["config"])
        self.assertEqual(from_cli["sources"]["version"], "cli")
        self.assertEqual(from_cli["sources"]["rules.human-copyable-outputs"], "cli")
        self.assertEqual(from_cli["sources"]["agents.implementer-cloud"], "derived:platforms")

    def test_no_config_skips_discovery_and_a_broken_file(self):
        self.put("ai-rules.yaml", "version: 1\nskills: [\n")
        self.assertEqual(self.print_config(["--no-config"])["config"], S.load_resolved("default")["config"])

    def test_nested_invocation_with_spaces_finds_root_and_config(self):
        self.put("ai-rules.yaml", (S.EXAMPLES / "vault" / "ai-rules.yaml").read_text())
        nested = self.root / "docs" / "deep dir with spaces"
        nested.mkdir(parents=True)
        got = self.print_config([], cwd=nested)
        self.assertEqual(got, S.load_resolved("vault"))

    def test_project_root_from_elsewhere_and_relative_config_resolves_against_it(self):
        self.put("configs/team.yaml", "version: 1\nskills: false\n")
        outside = Path(self.tmp.name)
        got = self.print_config(["--project-root", str(self.root), "--config", "configs/team.yaml"], cwd=outside)
        self.assertEqual(got["sources"]["skills"], "file:configs/team.yaml")
        self.assertFalse(got["config"]["skills"])

    def test_dot_ai_rules_regular_file_is_a_config_and_a_directory_is_not(self):
        self.put(".ai-rules", "version: 1\nskills: false\n")
        got = self.print_config([])
        self.assertEqual(got["sources"]["skills"], "file:.ai-rules")
        (self.root / ".ai-rules").unlink()
        pkg = self.root / ".ai-rules"
        pkg.mkdir()
        (pkg / "ai-rules.yaml").write_text("version: 1\nskills: false\n")
        before = S.snapshot(self.root)
        got = self.print_config([])
        self.assertTrue(got["config"]["skills"], "the package directory must never be read as a config")
        self.assertEqual(S.snapshot(self.root), before)
        self.assertTrue(pkg.is_dir())
        self.assert_rejected(["generate", "--config", ".ai-rules", "--print-config"], "directory")

    def test_dot_ai_rules_file_may_hold_json(self):
        self.put(".ai-rules", '{"version": 1, "skills": false}')
        self.assertFalse(self.print_config([])["config"]["skills"])

    def test_multiple_configs_exit_2_listing_candidates(self):
        self.put("ai-rules.yaml", "version: 1\n")
        self.put("ai-rules.json", '{"version": 1}')
        out, err = self.assert_rejected(["generate", "--print-config"], "--config")
        self.assertIn("ai-rules.yaml", err)
        self.assertIn("ai-rules.json", err)
        # naming one resolves the ambiguity
        got = self.print_config(["--config", "ai-rules.json"])
        self.assertEqual(got["sources"]["version"], "file:ai-rules.json")

    def test_list_replacement_and_explicit_false_provenance(self):
        self.put("ai-rules.yaml", "version: 1\nplatforms: [claude, copilot]\nskills: false\nrules:\n  design-principles: false\n")
        got = self.print_config(sets("platforms=[\"cursor\",\"amp\"]"))
        self.assertEqual(got["config"]["platforms"], ["cursor", "amp"])
        self.assertEqual(got["sources"]["platforms"], "cli")
        self.assertIs(got["config"]["skills"], False)
        self.assertEqual(got["sources"]["skills"], "file:ai-rules.yaml")
        self.assertIs(got["config"]["rules"]["design-principles"], False)
        self.assertEqual(got["sources"]["agents.implementer-cloud"], "derived:platforms")
        self.assertFalse(got["config"]["agents"]["implementer-cloud"])
        got = self.print_config(sets("skills=true", "platforms=[]"))
        self.assertIs(got["config"]["skills"], True)
        self.assertEqual(got["config"]["platforms"], [])

    def test_design_group_inheritance_with_single_rule_override(self):
        got = self.print_config(sets("domains.design=false", "rules.accessibility-and-legibility=true"))
        rules = got["config"]["rules"]
        self.assertTrue(rules["accessibility-and-legibility"])
        self.assertFalse(rules["design-principles"])
        self.assertEqual(got["sources"]["rules.design-principles"], "inherited:domains.design")
        self.assertEqual(got["sources"]["rules.accessibility-and-legibility"], "cli")

    def test_print_config_diagnostics_go_to_stderr_only(self):
        out, err = self.assert_rejected(["generate", "--print-config", "--set", "workflows.shared-local=bogus"], "bogus")
        self.assertEqual(out, "")
        self.assertIn("--set workflows.shared-local=bogus", err)
        self.assertIn("standard, edit-only", err)

    def test_every_selectable_key_through_cli_and_file_input(self):
        default = S.load_resolved("default")
        keys = self.catalog.config_keys()
        self.assertGreater(len(keys), 15)
        for key in keys:
            info = self.catalog.key_info(key)
            current = self.catalog.effective_default(key)
            if info.type == "boolean":
                value = not current
            elif info.type == "enum":
                value = [v for v in info.values if v != current][0]
            elif info.type == "list":
                value = [v for v in info.values if [v] != current][:1]
            else:  # integer: the only valid value may be the default itself
                alternatives = [v for v in info.values if v != current]
                value = alternatives[0] if alternatives else current
            with self.subTest(key=key, value=value):
                text = json.dumps(value) if isinstance(value, list) else (
                    str(value).lower() if isinstance(value, bool) else str(value))
                via_cli = self.print_config(["--no-config", "--set", "%s=%s" % (key, text)])
                self.assertEqual(flatten(via_cli["config"])[key], value)
                self.assertEqual(via_cli["sources"][key], "cli")
                tree = {"version": 1}
                node = tree
                parts = key.split(".")
                for part in parts[:-1]:
                    node = node.setdefault(part, {})
                node[parts[-1]] = value
                for name, fmt in (("ai-rules.yaml", "yaml"), ("ai-rules.json", "json")):
                    self.put(name, dump_config(tree, fmt))
                    via_file = self.print_config([])
                    (self.root / name).unlink()
                    self.assertEqual(flatten(via_file["config"])[key], value)
                    self.assertEqual(via_file["sources"][key], "file:" + name)
                # every other key keeps its default value
                if key != "version":
                    others = {k: v for k, v in flatten(via_cli["config"]).items()
                              if k != key and not self._derived_from(key, k)}
                    base = flatten(default["config"])
                    for other, got in others.items():
                        self.assertEqual(got, base[other], other)

    def _derived_from(self, changed, other):
        spec = self.catalog.key_info(other).default
        if isinstance(spec, dict):
            target = spec.get("inherit") or (spec.get("contains") or {}).get("key")
            return target == changed
        return False


class UsageTests(Base):
    def test_invalid_inputs_exit_2_before_any_write_and_never_reach_the_engine(self):
        for name in sorted(p.name for p in (S.CONFIGS / "invalid").iterdir() if p.name != "expect.json"):
            with self.subTest(name):
                target = "ai-rules.json" if name.endswith(".json") else "ai-rules.yaml"
                text = (S.CONFIGS / "invalid" / name).read_text()
                self.put(target, text)
                before = S.snapshot(self.root)
                for argv in (["generate", "--print-config"], ["generate"], ["generate", "--check"],
                             ["generate", "--dry-run"], ["init", "--yes"], ["init", "--yes", "--dry-run"]):
                    code, out, err, engine = self.run_cli(argv)
                    self.assertEqual(code, 2, "%s %r: %s" % (name, argv, err))
                    self.assertEqual(engine.calls, [])
                    self.assertNotIn("Traceback", err)
                self.assertEqual(S.snapshot(self.root), before)
                (self.root / target).unlink()

    def test_invalid_cli_values_exit_2(self):
        for arg in ("workflows.shared-local=bogus", "skills=yes", "version=2", "platforms=cursor",
                    "rules.nope=true", "agents.implementer-cloud", "skils=false"):
            with self.subTest(arg):
                for cmd in (["generate"], ["init", "--yes"]):
                    self.assert_rejected(cmd + ["--set", arg])

    def test_conflicting_choices_name_both_keys(self):
        for argv in (["generate", "--set", "agents.implementer-cloud=true", "--set", 'platforms=["cursor"]'],
                     ["init", "--yes", "--set", "agents.implementer-cloud=true", "--set", "platforms=[]"]):
            out, err = self.assert_rejected(argv, "agents.implementer-cloud")
            self.assertIn("platforms", err)

    def test_conflict_between_file_and_cli_says_which_source_set_each(self):
        self.put("ai-rules.yaml", "version: 1\nagents:\n  implementer-cloud: true\n")
        out, err = self.assert_rejected(["generate", "--set", 'platforms=["cursor"]'])
        self.assertIn("file:ai-rules.yaml", err)
        self.assertIn("(from cli)", err)

    def test_duplicate_cli_keys(self):
        self.assert_rejected(["generate", "--set", "skills=true", "--set", "skills=false"], "duplicate")

    def test_unknown_options_and_commands(self):
        for argv in (["generate", "--bogus"], ["init", "--check"], ["init", "--print-config"],
                     ["generate", "--yes"], ["frobnicate"], [], ["generate", "--proj", "x"],
                     ["generate", "extra-positional"]):
            with self.subTest(argv):
                out, err = self.assert_rejected(argv)
                self.assertTrue(err)

    def test_config_and_no_config_conflict(self):
        self.put("ai-rules.yaml", "version: 1\n")
        self.assert_rejected(["generate", "--config", "ai-rules.yaml", "--no-config"], "--no-config")
        self.assert_rejected(["init", "--config", "ai-rules.yaml", "--no-config"], "--config")

    def test_check_dry_run_and_print_config_are_mutually_exclusive(self):
        for pair in (("--check", "--dry-run"), ("--check", "--print-config"), ("--dry-run", "--print-config")):
            with self.subTest(pair):
                out, err = self.assert_rejected(["generate"] + list(pair), pair[0])
                self.assertIn(pair[1], err)
        self.assert_rejected(["generate", "--check", "--dry-run", "--print-config"], "mutually exclusive")

    def test_missing_explicit_config_or_consumer(self):
        self.assert_rejected(["generate", "--config", "nope.yaml"], "nope.yaml")
        out, err = self.assert_rejected(["generate", "--project-root", str(self.root / "missing")], "does not exist")
        outside = Path(self.tmp.name) / "not a repo"
        outside.mkdir()
        got, _, err, engine = self.run_cli(["generate"], cwd=outside)
        self.assertEqual(got, 2)
        self.assertIn("--project-root", err)
        self.assertEqual(engine.calls, [])

    def test_the_generator_checkout_is_never_the_default_consumer(self):
        got, out, err, engine = S.run_cli(["generate"], cwd=S.ROOT)
        self.assertEqual(got, 2)
        self.assertIn("--project-root", err)
        self.assertEqual(engine.calls, [])


class SourceCheckoutGuardTests(Base):
    """The generator never writes into its own sources, at the root or below it."""

    def test_package_root_and_its_descendants_are_refused(self):
        for target in (S.ROOT, S.ROOT / "rules", S.ROOT / "generator" / "templates"):
            with self.subTest(target=str(target)):
                before = sorted(p.name for p in target.iterdir())
                code, out, err, engine = self.run_cli(["generate", "--project-root", str(target)])
                self.assertEqual(code, 2, err)
                self.assertEqual(engine.calls, [])
                self.assertIn("refusing to write into the generator's own source checkout", err)
                self.assertEqual(sorted(p.name for p in target.iterdir()), before)

    def test_a_consumer_that_contains_the_installed_package_is_accepted(self):
        from ai_rules_generator.configio import find_consumer_root
        package = self.root / ".ai-rules"
        package.mkdir()
        self.assertEqual(find_consumer_root(str(self.root), self.root, package), self.root.resolve())
        self.assertEqual(find_consumer_root(None, self.root, package), self.root.resolve())


class ReadFailureTests(Base):
    """An unreadable config is an I/O failure (3); bad content stays invalid input (2)."""

    def test_unreadable_config_exits_3(self):
        self.put("ai-rules.yaml", "version: 1\n")
        before = S.snapshot(self.root)
        real_open = os.open

        def refuse(path, *args, **kwargs):  # the shared reader opens through os.open
            if str(path).endswith("ai-rules.yaml"):
                raise PermissionError(13, "Permission denied")
            return real_open(path, *args, **kwargs)

        with mock.patch("os.open", side_effect=refuse):
            code, out, err, engine = self.run_cli(["generate", "--print-config"])
        self.assertEqual(code, 3, err)
        self.assertEqual(engine.calls, [])
        self.assertEqual(S.snapshot(self.root), before)
        self.assertIn("cannot read ai-rules.yaml", err)
        self.assertIn("Permission denied", err)
        self.assertNotIn("Traceback", err)

    def test_malformed_readable_config_exits_2(self):
        self.put("ai-rules.yaml", "version: [1\n")
        self.assert_rejected(["generate", "--print-config"], "ai-rules.yaml", code=2)

    def test_missing_explicit_config_exits_2(self):
        self.assert_rejected(["generate", "--print-config", "--config", "nope.yaml"], "nope.yaml", code=2)

    def test_valid_config_proceeds(self):
        self.put("ai-rules.yaml", "version: 1\n")
        self.assertEqual(self.print_config([])["config"]["version"], 1)


class HelpTests(Base):
    def test_help_for_both_commands_lists_every_key_default_example_and_spelling(self):
        for command in ("generate", "init"):
            with self.subTest(command):
                code, out, err, engine = self.run_cli([command, "--help"])
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(engine.calls, [])
                for key in self.catalog.config_keys():
                    self.assertIn(key, out)
                    self.assertIn(self.catalog.key_info(key).cli, out)
                for needle in ("--project-root", "--config", "--no-config", "--set", "--dry-run",
                               "--set rules.human-copyable-outputs=false", "default:", "exit codes"):
                    self.assertIn(needle, out)
        _, out, _, _ = self.run_cli(["generate", "--help"])
        for needle in ("--check", "--print-config", "--no-config --set version=1"):
            self.assertIn(needle, out)
        _, out, _, _ = self.run_cli(["init", "--help"])
        self.assertIn("--yes", out)

    def test_top_level_help(self):
        code, out, err, _ = self.run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("init", out)
        self.assertIn("generate", out)


class SeamTests(Base):
    def test_generate_modes_call_the_seam_once_with_the_resolved_config(self):
        for argv, mode in ((["generate"], "apply"), (["generate", "--dry-run"], "dry-run"),
                           (["generate", "--check"], "check")):
            with self.subTest(mode):
                code, out, err, engine = self.run_cli(argv + sets("skills=false"))
                self.assertEqual(code, 0)
                self.assertEqual([c["mode"] for c in engine.calls], [mode])
                call = engine.calls[0]
                self.assertEqual(call["consumer_root"], self.root.resolve())
                self.assertEqual(call["package_root"], S.ROOT)
                self.assertIsNone(call.get("config_save"))
                self.assertFalse(call["resolved"].config["skills"])
                self.assertEqual(call["resolved"].sources["skills"], "cli")

    def test_seam_exit_codes_pass_through(self):
        for code in (0, 1, 3):
            got, _, _, _ = self.run_cli(["generate", "--check"], engine=S.EngineRecorder(code))
            self.assertEqual(got, code)

    def test_engine_blocked_error_is_exit_3_not_a_traceback(self):
        from unittest import mock

        from ai_rules_generator.errors import BlockedError

        def blocked(mode, **kwargs):
            raise BlockedError("cannot write somewhere")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "run_engine", blocked):
            code = cli.main(["generate"], stdin=io.StringIO(), stdout=out, stderr=err, cwd=self.root,
                            package_root=S.ROOT)
        self.assertEqual(code, 3)
        self.assertIn("cannot write somewhere", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


class InitTests(Base):
    def test_yes_in_a_fresh_consumer_proposes_a_new_yaml_config(self):
        before = S.snapshot(self.root)
        code, out, err, engine = self.run_cli(["init", "--yes"])
        self.assertEqual((code, err), (0, ""))
        (call,) = engine.calls
        self.assertEqual(call["mode"], "apply")
        self.assertEqual(call["config_save"], ConfigSave(path=self.root.resolve() / "ai-rules.yaml",
                                                         content="version: 1\n", existed=False))
        self.assertEqual(S.snapshot(self.root), before, "init must leave the writing to the engine")
        self.assertIn("+version: 1", out)

    def test_yes_with_json_config_proposes_json(self):
        code, out, err, engine = self.run_cli(["init", "--yes", "--config", "ai-rules.json"])
        self.assertEqual(code, 0, err)
        (call,) = engine.calls
        self.assertEqual(call["config_save"].path, self.root.resolve() / "ai-rules.json")
        self.assertEqual(call["config_save"].content, '{\n  "version": 1\n}\n')
        self.assertFalse(call["config_save"].existed)

    def test_yes_uses_explicit_flags_and_saves_the_minimal_form(self):
        argv = ["init", "--yes", "--no-config"] + S.VAULT_SETS
        code, out, err, engine = self.run_cli(argv)
        self.assertEqual(code, 0, err)
        (call,) = engine.calls
        self.assertEqual(call["config_save"].content, (S.EXAMPLES / "vault" / "ai-rules.yaml").read_text())
        self.assertEqual(call["resolved"].config, S.load_resolved("vault")["config"])

    def test_unsupported_new_config_suffix(self):
        self.assert_rejected(["init", "--yes", "--config", "rules.txt"], "rules.txt")

    def test_yes_reuses_an_unchanged_existing_config_even_if_formatted_differently(self):
        self.put("ai-rules.yaml", "# my notes\nversion: 1\nworkflows: {shared-local: edit-only}\n"
                                  "domains:\n  design: false\nrules: {human-copyable-outputs: false}\n")
        code, out, err, engine = self.run_cli(["init", "--yes"])
        self.assertEqual(code, 0, err)
        (call,) = engine.calls
        self.assertIsNone(call["config_save"])
        self.assertIn("unchanged", out)

    def test_yes_accepts_either_ordering_of_an_unchanged_list(self):
        # The order of list items is serialization, not selection.
        for platforms in ("[cursor, claude]", "[claude, cursor]"):
            with self.subTest(platforms=platforms):
                text = "version: 1\nplatforms: %s\n" % platforms
                path = self.put("ai-rules.yaml", text)
                code, out, err, engine = self.run_cli(["init", "--yes"])
                self.assertEqual(code, 0, err)
                (call,) = engine.calls
                self.assertIsNone(call["config_save"], "an unchanged selection must not rewrite the file")
                self.assertEqual(call["resolved"].config["platforms"], ["claude", "cursor"])
                self.assertEqual(path.read_text(encoding="utf-8"), text)
                self.assertIn("unchanged", out)

    def test_yes_still_blocks_a_real_change_to_a_list(self):
        self.put("ai-rules.yaml", "version: 1\nplatforms: [cursor, claude]\n")
        self.assert_rejected(["init", "--yes", "--set", 'platforms=["claude"]'], "rewrite", code=3)

    def test_yes_over_a_different_config_prints_the_diff_and_exits_3(self):
        self.put("ai-rules.yaml", "version: 1\nskills: false\n")
        before = S.snapshot(self.root)
        code, out, err, engine = self.run_cli(["init", "--yes", "--set", "workflows.shared-local=edit-only"])
        self.assertEqual(code, 3)
        self.assertEqual(engine.calls, [])
        self.assertIn("--- a/ai-rules.yaml", out)
        self.assertIn("+workflows:", out)
        self.assertIn("+  shared-local: edit-only", out)
        self.assertIn("without --yes from a terminal", err)
        self.assertIn("rewrite", err)
        self.assertEqual(S.snapshot(self.root), before)

    def test_without_yes_and_without_a_terminal_exits_3_with_the_hint(self):
        for argv in (["init"], ["init", "--dry-run"]):
            before = S.snapshot(self.root)
            code, out, err, engine = self.run_cli(argv, stdin_text="y\n" * 30, tty=False)
            self.assertEqual(code, 3)
            self.assertIn("--yes", err)
            self.assertEqual(engine.calls, [])
            self.assertEqual(S.snapshot(self.root), before)

    def test_dot_ai_rules_directory_is_left_alone_and_the_config_goes_beside_it(self):
        pkg = self.root / ".ai-rules"
        pkg.mkdir()
        (pkg / "install.sh").write_text("#!/bin/sh\n")
        before = S.snapshot(self.root)
        code, out, err, engine = self.run_cli(["init", "--yes"])
        self.assertEqual(code, 0, err)
        self.assertEqual(engine.calls[0]["config_save"].path, self.root.resolve() / "ai-rules.yaml")
        self.assertEqual(S.snapshot(self.root), before)
        self.assert_rejected(["init", "--yes", "--config", ".ai-rules"], "directory")

    # -- interactive ------------------------------------------------------

    def interactive(self, lines, argv=None, **kw):
        return self.run_cli(argv or ["init"], stdin_text="\n".join(lines) + "\n", tty=True, **kw)

    def test_interactive_vault_session_saves_the_vault_config_after_confirmation(self):
        lines = S.session_lines(S.WIZARD / "vault.session") + ["y"]
        before = S.snapshot(self.root)
        code, out, err, engine = self.interactive(lines)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([c["mode"] for c in engine.calls], ["dry-run", "apply"])
        saves = [c["config_save"] for c in engine.calls]
        self.assertEqual(saves[0], saves[1])
        self.assertEqual(saves[1].content, (S.WIZARD / "vault.expected.yaml").read_text())
        self.assertEqual(engine.calls[1]["resolved"].config, S.load_resolved("vault")["config"])
        self.assertEqual(engine.calls[1]["resolved"].sources["domains.design"], "interactive")
        self.assertIn("Write the config and the generated files?", out)
        self.assertIn("+  shared-local: edit-only", out)
        self.assertEqual(S.snapshot(self.root), before)

    def test_interactive_accept_defaults_shortcut(self):
        code, out, err, engine = self.interactive(["y", "y"])
        self.assertEqual(code, 0, err)
        self.assertEqual(engine.calls[-1]["config_save"].content, "version: 1\n")

    def test_declining_the_final_confirmation_applies_nothing(self):
        before = S.snapshot(self.root)
        code, out, err, engine = self.interactive(["y", "n"])
        self.assertEqual(code, 2)
        self.assertIn("nothing was written", err)
        self.assertNotIn("apply", [c["mode"] for c in engine.calls])
        self.assertEqual(S.snapshot(self.root), before)

    def test_cancel_eof_and_no_tty_leave_the_tree_unchanged(self):
        scenarios = {
            "q at the first question": (["q"], 2),
            "cancel mid-way": (["n", "edit-only", "cancel"], 2),
            "q at the gate": (["n", "", "", "", "q"], 2),
            "EOF immediately": ([], 2),
            "EOF mid-wizard": (["n", "edit-only", "pull-request"], 2),
            "EOF at the confirmation": (["y"], 2),
        }
        for name, (lines, want) in scenarios.items():
            with self.subTest(name):
                before = S.snapshot(self.root)
                code, out, err, engine = self.interactive(lines)
                self.assertEqual(code, want, err)
                self.assertIn("nothing was written", err)
                self.assertNotIn("apply", [c["mode"] for c in engine.calls])
                self.assertEqual(S.snapshot(self.root), before)
        before = S.snapshot(self.root)
        code, _, err, engine = self.run_cli(["init"], stdin_text="", tty=False)
        self.assertEqual((code, engine.calls), (3, []))
        self.assertEqual(S.snapshot(self.root), before)

    def test_back_navigation_through_the_cli(self):
        lines = ["n", "edit-only", "b", "standard", "", "", "", "", "", "", "y"]
        code, out, err, engine = self.interactive(lines)
        self.assertEqual(code, 0, err)
        self.assertEqual(engine.calls[-1]["config_save"].content, "version: 1\n")

    def test_help_key_in_the_cli_session(self):
        code, out, err, engine = self.interactive(["n", "?", "edit-only", "", "", "", "", "", "", "y"])
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("workflows.shared-local   (current"), 2)
        self.assertIn("shared-local: edit-only", engine.calls[-1]["config_save"].content)

    def test_interactive_rewrite_of_an_existing_config_shows_the_diff_and_preserves_choices(self):
        self.put("ai-rules.yaml", (S.EXAMPLES / "vault" / "ai-rules.yaml").read_text())
        lines = ["n", "", "", "", "n", "cursor", "", "y"]
        code, out, err, engine = self.interactive(lines)
        self.assertEqual(code, 0, err)
        save = engine.calls[-1]["config_save"]
        self.assertTrue(save.existed)
        self.assertEqual(save.content, (S.EXAMPLES / "vault" / "ai-rules.yaml").read_text() + "platforms:\n  - cursor\n")
        self.assertIn("--- a/ai-rules.yaml", out)
        self.assertIn("+platforms:", out)
        self.assertIn("workflows.shared-local   (current: edit-only)", out)

    def test_interactive_dry_run_never_asks_to_save(self):
        code, out, err, engine = self.interactive(["y"], argv=["init", "--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertEqual([c["mode"] for c in engine.calls], ["dry-run"])
        self.assertNotIn("Write the config", out)

    def test_dry_run_with_yes_needs_no_input(self):
        code, out, err, engine = self.run_cli(["init", "--yes", "--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertEqual([c["mode"] for c in engine.calls], ["dry-run"])

    def test_explicit_set_flags_win_over_wizard_answers_and_are_not_asked(self):
        lines = ["n", "", "", "", "", "", "", "y"]
        code, out, err, engine = self.interactive(lines, argv=["init", "--set", "workflows.shared-local=edit-only"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("workflows.shared-local   (current", out)
        self.assertIn("shared-local: edit-only", engine.calls[-1]["config_save"].content)

    def test_wizard_conflict_after_answers_is_a_usage_error(self):
        self.assert_rejected(["init", "--set", "agents.implementer-cloud=true", "--set", "platforms=[]"],
                             "agents.implementer-cloud", stdin_text="")


class SubprocessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = S.make_consumer(Path(self.tmp.name), "sub process consumer")

    def test_print_config_over_a_real_process(self):
        (self.root / "ai-rules.yaml").write_text((S.EXAMPLES / "vault" / "ai-rules.yaml").read_text())
        nested = self.root / "a b"
        nested.mkdir()
        before = S.snapshot(self.root)
        proc = S.run_subprocess(["generate", "--print-config"], nested)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        self.assertEqual(json.loads(proc.stdout), S.load_resolved("vault"))
        self.assertEqual(S.snapshot(self.root), before)

    def test_invalid_input_exit_codes_and_streams(self):
        before = S.snapshot(self.root)
        proc = S.run_subprocess(["generate", "--print-config", "--set", "workflows.shared-local=bogus"], self.root)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("bogus", proc.stderr)
        proc = S.run_subprocess(["generate", "--check", "--dry-run"], self.root)
        self.assertEqual(proc.returncode, 2)
        proc = S.run_subprocess(["generate", "--bogus"], self.root)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(S.snapshot(self.root), before)

    def test_init_without_terminal_or_yes_is_blocked(self):
        before = S.snapshot(self.root)
        proc = S.run_subprocess(["init"], self.root, stdin_text="y\n")
        self.assertEqual(proc.returncode, 3)
        self.assertIn("--yes", proc.stderr)
        self.assertEqual(S.snapshot(self.root), before)

    def test_read_only_modes_over_a_real_process_write_nothing(self):
        before = S.snapshot(self.root)
        proc = S.run_subprocess(["generate", "--dry-run"], self.root)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        proc = S.run_subprocess(["generate", "--check"], self.root)
        self.assertEqual((proc.returncode, proc.stderr), (1, ""))
        self.assertEqual(S.snapshot(self.root), before)

    def test_help_over_a_real_process(self):
        for command in ("generate", "init"):
            proc = S.run_subprocess([command, "--help"], self.root)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""))
            self.assertIn("workflows.shared-local", proc.stdout)


if __name__ == "__main__":
    unittest.main()
