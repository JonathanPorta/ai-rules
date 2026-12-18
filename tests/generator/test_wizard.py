"""AC3 wizard: scripted sessions, navigation, cancellation, and what an edit is."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from ai_rules_generator.configio import parse_config
from ai_rules_generator.resolve import dump_config, flatten, minimal_config, resolve
from ai_rules_generator.wizard import Cancelled, run_wizard
from tests.generator import inputs_support as S


def play(lines, file_config=None, cli_flat=None, catalog=None):
    c = catalog or S.catalog()
    out = io.StringIO()
    edits = run_wizard(c, file_flat=flatten(file_config) if file_config else {}, cli_flat=cli_flat or {},
                       input_fn=S.scripted_input(lines), output=out)
    return edits, out.getvalue()


def saved_text(edits, file_config=None, label="ai-rules.yaml"):
    c = S.catalog()
    r = resolve(c, file_config=file_config, file_label=label if file_config is not None else None, interactive=edits)
    keep = set(flatten(file_config) if file_config else {}) | set(edits)
    return dump_config(minimal_config(c, r, keep), "yaml")


class ScriptedSessionTests(unittest.TestCase):
    def test_recorded_sessions_produce_the_expected_saved_config(self):
        for name in ("defaults", "walkthrough-defaults", "vault"):
            with self.subTest(name):
                lines = S.session_lines(S.WIZARD / (name + ".session"))
                edits, _ = play(lines)
                self.assertEqual(saved_text(edits), (S.WIZARD / (name + ".expected.yaml")).read_text())

    def test_default_answers_resolve_like_no_file_and_a_version_only_file(self):
        c = S.catalog()
        want = S.load_resolved("default")["config"]
        for name in ("defaults", "walkthrough-defaults"):
            edits, _ = play(S.session_lines(S.WIZARD / (name + ".session")))
            self.assertEqual(edits, {})
            r = resolve(c, file_config=None, file_label=None, interactive=edits)
            self.assertEqual(r.config, want)
            self.assertEqual(r.sources, S.load_resolved("default")["sources"])

    def test_vault_session_resolves_to_the_vault_fixture_with_interactive_sources(self):
        c = S.catalog()
        edits, _ = play(S.session_lines(S.WIZARD / "vault.session"))
        self.assertEqual(edits, {
            "workflows.shared-local": "edit-only", "workflows.remote-github": "pull-request",
            "domains.design": False, "rules.human-copyable-outputs": False,
        })
        r = resolve(c, file_config=None, file_label=None, interactive=edits)
        want = S.load_resolved("vault")
        self.assertEqual(r.config, want["config"])
        self.assertEqual(r.sources["domains.design"], "interactive")
        self.assertEqual(r.sources["rules.human-copyable-outputs"], "interactive")
        self.assertEqual(r.sources["rules.design-principles"], "inherited:domains.design")
        self.assertEqual(r.sources["version"], "default")

    def test_every_prompt_shows_key_current_value_and_consequences(self):
        _, text = play(["n"] + [""] * 3 + ["y"] + [""] * 13 + [""] * 3)
        self.assertIn("workflows.shared-local   (current: standard)", text)
        self.assertIn("edit-only: Edit only the requested files in place", text)
        self.assertIn("domains.design   (current: true)", text)
        self.assertIn("rules.tdd-enforcement   (current: false)", text)
        self.assertIn("Individual rules   (11 of 13 selectable rules are on)", text)
        self.assertIn("platforms   (current: [claude, copilot])", text)
        self.assertIn("agents.implementer-cloud   (current: true)", text)
        self.assertIn("Configure ai-rules.", text)


class NavigationTests(unittest.TestCase):
    def test_back_returns_to_the_previous_question_and_can_change_the_answer(self):
        # shared-local -> edit-only, remote -> back, shared-local -> standard, then keep the rest
        edits, text = play(["n", "edit-only", "b", "1", "", "", "", "", "", ""])
        self.assertEqual(edits, {})
        self.assertEqual(text.count("workflows.shared-local   (current"), 2)
        self.assertIn("(current: edit-only)", text)  # the second visit shows the earlier answer

    def test_back_at_the_first_question_stays_put(self):
        edits, text = play(["n", "b", "", "", "", "", "", "", ""])
        self.assertIn("first question", text)
        self.assertEqual(edits, {})

    def test_back_skips_questions_that_are_not_asked(self):
        # gate closed: back from platforms goes to the gate, not into the hidden rule prompts
        edits, text = play(["n", "", "", "", "", "b", "n", "", "", ""])
        self.assertEqual(text.count("Individual rules   ("), 2)
        self.assertNotIn("rules.tdd-enforcement", text)
        self.assertEqual(edits, {})

    def test_help_redisplays_the_question(self):
        _, text = play(["n", "?", "?", "", "", "", "", "", "", ""])
        self.assertEqual(text.count("workflows.shared-local   (current"), 3)

    def test_unrecognised_answers_ask_again(self):
        edits, text = play(["n", "maybe", "edit-only", "", "", "", "", "", ""])
        self.assertIn("Not understood", text)
        self.assertEqual(edits, {"workflows.shared-local": "edit-only"})

    def test_numbers_and_names_both_select_enum_values(self):
        edits, _ = play(["n", "2", "pull-request", "", "", "", "", "", ""])
        self.assertEqual(edits, {"workflows.shared-local": "edit-only", "workflows.remote-github": "pull-request"})

    def test_retyping_the_current_value_is_not_an_edit(self):
        edits, _ = play(["n", "standard", "standard", "yes", "", "", "", "", ""])
        self.assertEqual(edits, {})

    def test_changing_back_to_the_original_removes_the_edit(self):
        edits, _ = play(["n", "edit-only", "b", "standard", "", "", "", "", "", ""])
        self.assertEqual(edits, {})

    def test_individual_rule_override_in_a_disabled_group(self):
        # rules: tdd, branch, styleguide, human, then 9 design rules; accessibility is the 8th design rule
        lines = ["n", "", "", "no", "y"] + [""] * 4 + [""] * 7 + ["yes"] + [""] + [""] * 3
        edits, _ = play(lines)
        self.assertEqual(edits, {"domains.design": False, "rules.accessibility-and-legibility": True})
        self.assertEqual(saved_text(edits),
                         "version: 1\ndomains:\n  design: false\nrules:\n  accessibility-and-legibility: true\n")

    def test_platforms_accept_names_none_and_json(self):
        for answer, want in (("cursor, amp", ["cursor", "amp"]), ("amp cursor", ["cursor", "amp"]),
                             ("none", []), ('["claude"]', ["claude"])):
            with self.subTest(answer):
                edits, _ = play(["n", "", "", "", "", answer, "", ""])
                self.assertEqual(edits["platforms"], want)

    def test_native_agent_prompt_only_when_copilot_is_selected(self):
        _, text = play(["n", "", "", "", "", "cursor", ""])
        self.assertNotIn("agents.implementer-cloud   (current", text)
        _, text = play(["n", "", "", "", "", "copilot", "", ""])
        self.assertIn("agents.implementer-cloud   (current: true)", text)

    def test_dropping_copilot_settles_an_explicit_native_agent_choice(self):
        existing = {"version": 1, "agents": {"implementer-cloud": True}}
        edits, text = play(["n", "", "", "", "", "cursor", ""], file_config=existing)
        self.assertEqual(edits["agents.implementer-cloud"], False)
        self.assertIn("copilot is not selected", text)
        r = resolve(S.catalog(), file_config=existing, file_label="c.yaml", interactive=edits)
        self.assertFalse(r.config["agents"]["implementer-cloud"])

    def test_existing_values_are_the_starting_point(self):
        existing = parse_config(S.EXAMPLES / "vault" / "ai-rules.yaml")
        edits, text = play(["n"] + [""] * 3 + ["y"] + [""] * 13 + [""] * 3, file_config=existing)
        self.assertEqual(edits, {})
        self.assertIn("workflows.shared-local   (current: edit-only)", text)
        self.assertIn("domains.design   (current: false)", text)
        self.assertIn("rules.human-copyable-outputs   (current: false)", text)
        self.assertEqual(saved_text(edits, existing), (S.EXAMPLES / "vault" / "ai-rules.yaml").read_text())

    def test_keys_given_with_set_are_not_asked(self):
        edits, text = play(["n", "", "", "", "", ""], cli_flat={"workflows.shared-local": "edit-only", "platforms": ["amp"]})
        self.assertNotIn("workflows.shared-local   (current", text)
        self.assertIn("workflows.shared-local is set with --set", text)
        self.assertEqual(edits, {})


class CancellationTests(unittest.TestCase):
    def test_cancel_words_raise_cancelled_at_any_question(self):
        for word in ("q", "quit", "cancel", "Q"):
            for position in range(0, 4):
                with self.subTest(word=word, position=position):
                    lines = ["n"] + [""] * (position - 1) if position else []
                    with self.assertRaises(Cancelled):
                        play(lines + [word])

    def test_eof_at_every_depth_raises_cancelled(self):
        full = ["n", "edit-only", "pull-request", "no", "y", "", "", "", "no"]
        for n in range(0, len(full) + 1):
            with self.subTest(answered=n):
                with self.assertRaises(Cancelled):
                    play(full[:n])

    def test_cancel_after_answers_discards_them(self):
        with self.assertRaises(Cancelled):
            play(["n", "edit-only", "pull-request", "q"])

    def test_cancelling_the_gate_question(self):
        with self.assertRaises(Cancelled):
            play(["n", "", "", "", "q"])


class WizardTreeTests(unittest.TestCase):
    """The wizard itself never touches the filesystem."""

    def test_sessions_leave_the_consumer_tree_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = S.make_consumer(Path(tmp))
            before = S.snapshot(root)
            play(S.session_lines(S.WIZARD / "vault.session"))
            with self.assertRaises(Cancelled):
                play(["n", "q"])
            self.assertEqual(S.snapshot(root), before)


if __name__ == "__main__":
    unittest.main()
