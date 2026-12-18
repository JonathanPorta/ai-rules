"""A config candidate that is a symlink whose target is missing is refused (3), never replaced by the defaults."""

from __future__ import annotations

import os
import unittest

from tests.generator import engine_support as E
from tests.generator.test_ownership import Base

CANDIDATES = ("ai-rules.yaml", "ai-rules.yml", "ai-rules.json", ".ai-rules")
COMMANDS = (
    ("generate",),
    ("generate", "--check"),
    ("generate", "--dry-run"),
    ("init", "--yes"),
)


class DanglingConfigLink(Base):
    def test_every_candidate_is_refused_by_every_command_and_nothing_changes(self):
        for name in CANDIDATES:
            for argv in COMMANDS:
                with self.subTest(candidate=name, argv=" ".join(argv)):
                    root = E.make_consumer(self.base, "dangling-%s-%s" % (name.strip("."), "-".join(argv).strip("-")))
                    os.symlink("gone/real-config", str(root / name))
                    self.blocked(list(argv), [name, "target is missing", "nothing was changed",
                                              "Restore the target or remove the link"], root=root)
                    self.assertTrue(os.path.islink(str(root / name)))

    def test_a_previously_generated_repository_is_not_regenerated_with_defaults(self):
        self.put("real/ai-rules.yaml", "version: 1\nplatforms: [cursor]\n")
        os.symlink("real/ai-rules.yaml", str(self.root / "ai-rules.yaml"))
        self.applied("generate")
        self.assertFalse((self.root / "CLAUDE.md").exists())
        os.unlink(str(self.root / "real" / "ai-rules.yaml"))
        self.blocked(["generate", "--check"], ["ai-rules.yaml", "target is missing"])
        self.blocked(["generate"], ["ai-rules.yaml", "target is missing"])
        self.assertFalse((self.root / "CLAUDE.md").exists())

    def test_explicit_dangling_config_is_a_usage_error(self):
        os.symlink("gone/real-config.yaml", str(self.root / "link.yaml"))
        for argv in (["generate"], ["generate", "--check"], ["generate", "--dry-run"]):
            with self.subTest(argv=argv):
                got = self.read_only(argv + ["--config", "link.yaml"], 2)
                self.assertIn("does not exist", got[2] + got[1])

    def test_no_config_at_all_still_means_defaults(self):
        self.applied("generate")
        self.assertTrue((self.root / "CLAUDE.md").exists())

    def test_a_symlink_to_a_directory_is_not_treated_as_dangling(self):
        # Unchanged behaviour: only a link whose target is missing is new here.
        (self.root / "somedir").mkdir()
        os.symlink("somedir", str(self.root / "ai-rules.yaml"))
        got = self.gen("generate", "--dry-run")
        self.assertNotIn("target is missing", got[2] + got[1])


if __name__ == "__main__":
    unittest.main()
