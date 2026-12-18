"""T2: recovery accepts exactly the config destinations init can save. T3: markerless legacy references block adoption."""

from __future__ import annotations

import io
import json
import os
import re
import unittest
from unittest import mock

from ai_rules_generator import cli
from ai_rules_generator.manifest import JOURNAL_REL
from tests.generator import engine_support as E
from tests.generator import inputs_support as S
from tests.generator.test_ownership import PLATFORMS, TOKEN, Base, platforms_arg, stub_bytes, _ScriptedStdin, jbody, jentry, jstage, sha


class InterruptedInit(Base):
    def session(self):
        return S.session_lines(S.WIZARD / "vault.session") + ["y"]

    def init(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        stdin = _ScriptedStdin("\n".join(self.session()) + "\n")
        with mock.patch.dict(os.environ, env or {}):
            code = cli.main(["init"] + list(argv), stdin=stdin, stdout=out, stderr=err, cwd=self.root,
                            package_root=E.ROOT, is_tty=True)
        return code, out.getvalue(), err.getvalue()

    def interrupted(self, config, *argv):
        self.put(config, "version: 1\n" if not config.endswith(".json") else '{"version": 1}\n', 0o640)
        crash = {"AI_RULES_FAIL_AFTER": "0", "AI_RULES_SKIP_ROLLBACK": "1"}
        code, out, err = self.init(*argv, env=crash)
        self.assertEqual(code, 3, (out, err))
        self.assertTrue((self.root / JOURNAL_REL).exists())
        return code

    def recovers(self, config, *argv):
        self.interrupted(config, *argv)
        extra = list(argv)
        before_config = self.read(config)
        code, out, err = self.gen("generate", *extra)
        self.assertEqual(code, 0, err)
        self.assertIn("interrupted", err)
        self.assertFalse((self.root / JOURNAL_REL).exists())
        self.assertEqual(self.gen("generate", "--check", *extra)[0], 0)
        self.no_staging_leftovers()
        self.assertTrue(self.read(config))
        self.assertNotEqual(before_config, None)

    def test_dotfile_config(self):
        self.recovers(".ai-rules")

    def test_yaml_config(self):
        self.recovers("ai-rules.yaml")

    def test_explicit_nested_json_config(self):
        self.recovers("sub/custom.json", "--config", "sub/custom.json")

    def forged(self, dest):
        name = ".%s.%s.ai-rules-tmp" % (os.path.basename(dest), TOKEN)
        staged = os.path.join(os.path.dirname(dest), name) if os.path.dirname(dest) else name
        data = b"forged\n"
        self.put(staged, data)
        self.put(dest, b"mine\n")
        (self.root / ".ai-rules-generated").mkdir(exist_ok=True)
        self.put(JOURNAL_REL, json.dumps(jbody([jentry(dest, kind="config", pre="file:" + sha(b"mine\n"),
                                                       post=["file:" + sha(data)],
                                                       staging=[jstage(staged, ["file:" + sha(data)])])])))
        before = self.snap()
        code, out, err = self.gen("generate")
        self.assertEqual(code, 3, (out, err))
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.read(dest), b"mine\n")
        self.assertSnapshotEqual(before)

    def test_forged_journals_naming_other_paths_are_refused(self):
        for dest in ("docs/notes.txt", ".ai-rulesX", "docs/.ai-rules.bak"):
            with self.subTest(dest=dest):
                self.forged(dest)
                for rel in (JOURNAL_REL,):
                    os.unlink(str(self.root / rel))


HOSTS = {  # selected platform -> host file that first adoption writes a managed block into
    "claude": "CLAUDE.md",
    "copilot": ".github/copilot-instructions.md",
    "cursor": ".cursor/rules/ai-rules.mdc",
    "windsurf": ".windsurf/rules/ai-rules.md",
    "amp": "AGENTS.md",
}
FM = "---\ndescription: mine\nalwaysApply: true\n---\n"


class MarkerlessLegacyReference(Base):
    def host(self, platform, body):
        dest = HOSTS[platform]
        head = FM if platform in ("cursor", "windsurf") else ""
        self.put(dest, head + body, 0o640)
        return dest

    def test_markerless_reference_blocks_first_adoption_for_every_platform(self):
        for platform in HOSTS:
            for body in ("# Mine\n\n@.ai-rules/AGENTS.md\n", "# Mine\nSee [rules](.ai-rules/AGENTS.md) first.\n",
                         "# Mine\nRead .ai-rules/AGENTS.md\n"):
                with self.subTest(platform=platform, body=body):
                    root = E.make_consumer(self.base, "r-%s-%d" % (platform, hash(body) % 1000))
                    dest = HOSTS[platform]
                    head = FM if platform in ("cursor", "windsurf") else ""
                    self.put(dest, head + body, 0o640, root=root)
                    got = self.blocked(["generate"] + platforms_arg(platform), [dest, "line", ".ai-rules/AGENTS.md"],
                                       root=root)
                    line_no = (head + body).split("\n").index(
                        next(l for l in body.split("\n") if ".ai-rules/AGENTS.md" in l)) + 1
                    self.assertIn("line %d" % line_no, got[2])
                    self.blocked(["generate", "--check"] + platforms_arg(platform), [dest], code=1, root=root)

    def test_after_the_manual_migration_generate_succeeds(self):
        dest = self.host("claude", "# Mine\n\n@.ai-rules/AGENTS.md\n")
        self.blocked(["generate"] + platforms_arg("claude"), [dest])
        self.put(dest, "# Mine\n\n@.ai-rules-generated/AGENTS.md\n", 0o640)
        self.applied("generate", *platforms_arg("claude"))
        self.clean(platforms_arg("claude"))
        self.assertIn(b"# Mine", self.read(dest))

    def test_controls_without_a_reference_are_adopted(self):
        for platform in HOSTS:
            with self.subTest(platform=platform):
                root = E.make_consumer(self.base, "c-" + platform)
                dest = HOSTS[platform]
                head = FM if platform in ("cursor", "windsurf") else ""
                self.put(dest, head + "# Mine\n\nnothing about the old package\n", 0o640, root=root)
                self.applied("generate", *platforms_arg(platform), root=root)
                self.assertIn(b"# Mine", self.read(dest, root=root))

    def test_generated_route_mentions_do_not_block(self):
        dest = self.host("claude", "# Mine\n@.ai-rules-generated/AGENTS.md\nsee .ai-rules-generated/AGENTS.md\n")
        self.applied("generate", *platforms_arg("claude"))
        self.assertIn(b"see .ai-rules-generated/AGENTS.md", self.read(dest))

    def test_text_inside_the_managed_block_never_counts(self):
        self.applied("generate", *platforms_arg("claude"))
        text = self.read("CLAUDE.md").decode()
        self.assertIn("ai-rules:generated:begin", text)
        self.assertEqual(self.gen("generate", "--check", *platforms_arg("claude"))[0], 0)

    def test_an_exact_unmodified_legacy_stub_is_still_adopted(self):
        for platform in HOSTS:
            with self.subTest(platform=platform):
                root = E.make_consumer(self.base, "x-" + platform)
                self.put(HOSTS[platform], stub_bytes(platform), 0o640, root=root)
                self.applied("generate", *platforms_arg(platform), root=root)
                self.clean(platforms_arg(platform), root=root)

    def test_a_reference_added_after_adoption_is_not_reported_by_check(self):
        # Chosen: only the first insertion of a block into a user file is gated. Once adopted, the file is
        # the user's outside the markers and --check compares only what the generator owns.
        self.applied("generate", *platforms_arg("claude"))
        text = self.read("CLAUDE.md")
        self.put("CLAUDE.md", text + b"\n@.ai-rules/AGENTS.md\n", 0o640)
        self.clean(platforms_arg("claude"))


if __name__ == "__main__":
    unittest.main()
