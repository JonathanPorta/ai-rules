"""A manifest that differs only in the recorded release tag is not drift.

The recorded version is the release that last rendered the files. When a newer release changes no generated
output, ``generate --check`` stays clean (with a note on stderr) and ``generate`` and ``--dry-run`` change nothing.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ai_rules_generator.manifest import JOURNAL_REL, MANIFEST_REL, is_release_tag

from tests.generator import engine_support as E

OK_PLAIN = "ok: generated files, managed blocks, links and manifest match the config\n"
CHECK = ["generate", "--check"]
OFF = "version: 1\nrules:\n  human-copyable-outputs: false\n"
CRASH = {"AI_RULES_FAIL_AFTER": "5", "AI_RULES_SKIP_ROLLBACK": "1"}
NOTE = ("notice: the manifest was rendered by release v1.0.0 and the installed package is v2.0.0; "
        "nothing else differs (no action needed)\n")
TAG_A, TAG_B = "v1.0.0", "v2.0.0"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-relonly-")
        self.addCleanup(self.tmp.cleanup)
        self.root = self.consumer("consumer repo")
        self.pkg = self.root / ".ai-rules"
        self.stamp(TAG_A)

    def consumer(self, name):
        root = E.make_consumer(Path(self.tmp.name), name)
        E.install_package(root)
        (root / "ai-rules.yaml").write_text("version: 1\n", encoding="utf-8")
        return root

    def stamp(self, tag, root=None):
        pkg = (root or self.root) / ".ai-rules"
        text = "origin=https://example.invalid/ai-rules\n" + ("tag=%s\n" % tag if tag is not None else "")
        (pkg / ".version").write_text(text, encoding="utf-8")

    def run_gen(self, *argv, env=None):
        return E.gen(self.root, list(argv), env=env, package_root=self.pkg)

    def install_sh(self, *argv, env=None):
        return E.run_script(["bash", str(self.pkg / "install.sh")] + list(argv), self.root, env)

    def applied(self):
        code, _, err = self.run_gen("generate")
        self.assertEqual((code, err), (0, ""))

    def manifest(self):
        return json.loads((self.root / MANIFEST_REL).read_text(encoding="utf-8"))

    def write_manifest(self, document):
        (self.root / MANIFEST_REL).write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8")

    def restamped(self):
        """Generated at TAG_A, then the package moves to TAG_B with no other change."""
        self.applied()
        self.stamp(TAG_B)

    def assert_drift(self, expect=MANIFEST_REL):
        code, out, err = self.run_gen(*CHECK)
        self.assertEqual(code, 1, out + err)
        self.assertTrue(out.startswith("drift detected:\n"), out)
        self.assertIn(expect, out)
        self.assertNotIn("notice:", err)
        return out


class VersionOnly(Base):
    def test_would_be_manifests_differ_only_in_the_version(self):
        other = self.consumer("other")
        self.stamp(TAG_B, other)
        self.applied()
        self.assertEqual(E.gen(other, ["generate"], package_root=other / ".ai-rules")[0], 0)
        theirs = json.loads((other / MANIFEST_REL).read_text(encoding="utf-8"))
        mine = self.manifest()
        self.assertEqual((mine["source"]["version"], theirs["source"]["version"]), (TAG_A, TAG_B))
        mine["source"]["version"] = theirs["source"]["version"]
        self.assertEqual(mine, theirs)

    def test_check_is_clean_with_a_note_and_writes_nothing(self):
        clean = self.run_gen("generate")[0]  # tree under tag A
        self.assertEqual(clean, 0)
        plain = self.run_gen(*CHECK)
        self.assertEqual(plain, (0, OK_PLAIN, ""))
        self.stamp(TAG_B)
        before = E.file_view(self.root)
        first = self.run_gen(*CHECK)
        self.assertEqual(first, (0, OK_PLAIN, NOTE))
        self.assertEqual(first[1], plain[1])
        self.assertEqual(self.run_gen(*CHECK), first)
        self.assertEqual(E.file_view(self.root), before)

    def test_dry_run_reports_no_changes(self):
        self.restamped()
        before = E.file_view(self.root)
        code, out, err = self.run_gen("generate", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith("no changes\n"), out)
        self.assertNotIn(MANIFEST_REL, out)
        self.assertEqual(E.file_view(self.root), before)

    def test_plain_generate_writes_nothing_and_the_manifest_keeps_the_old_tag(self):
        self.restamped()
        before = E.file_view(self.root)
        code, out, err = self.run_gen("generate")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("created 0, updated 0, removed 0", out)
        self.assertEqual(E.file_view(self.root), before)
        self.assertEqual(self.manifest()["source"]["version"], TAG_A)
        self.assertEqual(self.run_gen(*CHECK), (0, OK_PLAIN, NOTE))
        self.assertTrue(self.run_gen("generate", "--dry-run")[1].startswith("no changes\n"))

    def test_version_plus_real_change_rewrites_the_manifest(self):
        self.restamped()
        (self.root / "ai-rules.yaml").write_text(OFF, encoding="utf-8")
        out = self.assert_drift()
        self.assertRegex(out, r"\.ai-rules-generated/\S+: ")
        self.assertEqual(self.run_gen("generate")[0], 0)
        self.assertEqual(self.manifest()["source"]["version"], TAG_B)
        self.assertEqual(self.run_gen(*CHECK), (0, OK_PLAIN, ""))

    def test_missing_versions_read_as_none_never_as_a_tag(self):
        self.applied()
        (self.pkg / ".version").unlink()
        self.assert_drift()
        self.stamp(None)
        self.assert_drift()


class OrdinaryDrift(Base):
    def test_edited_generated_file(self):
        self.restamped()
        target = self.root / ".ai-rules-generated" / "AGENTS.md"
        target.write_text(target.read_text(encoding="utf-8") + "edited\n", encoding="utf-8")
        self.assert_drift(".ai-rules-generated/AGENTS.md")
        self.assert_drift(MANIFEST_REL)

    def test_deleted_generated_file(self):
        self.restamped()
        (self.root / ".ai-rules-generated" / "AGENTS.md").unlink()
        self.assert_drift(".ai-rules-generated/AGENTS.md: create")

    def test_config_change_that_alters_output(self):
        self.restamped()
        (self.root / "ai-rules.yaml").write_text(OFF, encoding="utf-8")
        self.assert_drift()

    def test_any_other_recorded_field_differs(self):
        for field in ("digest", "config_digest", "extra", "entry", "order"):
            with self.subTest(field=field):
                self.applied()
                self.stamp(TAG_A)
                document = self.manifest()
                if field == "digest":
                    document["source"]["digest"] = "sha256:" + "0" * 64
                elif field == "config_digest":
                    document["config_digest"] = "sha256:" + "0" * 64
                elif field == "extra":
                    document["extra"] = True
                elif field == "entry":
                    document["entries"][0]["sha256"] = "0" * 64
                else:  # same parsed content, different bytes: the comparison is on bytes
                    document["entries"].reverse()
                self.write_manifest(document)
                self.stamp(TAG_B)
                code, out, err = self.run_gen(*CHECK)
                self.assertEqual(code, 1, out + err)
                self.assertNotIn("notice:", err)
                self.stamp(TAG_A)
                self.applied()

    def test_leftover_journal(self):
        self.applied()
        (self.root / "ai-rules.yaml").write_text(OFF, encoding="utf-8")
        self.assertEqual(self.run_gen("generate", env=CRASH)[0], 3)
        self.assertTrue((self.root / JOURNAL_REL).exists())
        (self.root / "ai-rules.yaml").write_text("version: 1\n", encoding="utf-8")
        self.stamp(TAG_B)
        self.assert_drift(JOURNAL_REL)

    def test_invalid_recorded_version(self):
        for bad in (None, "latest", "v1.0", "1.0.0", "v1.0.0\n", 7, ["v1.0.0"], ""):
            with self.subTest(recorded=bad):
                self.applied()
                self.stamp(TAG_A)
                document = self.manifest()
                document["source"]["version"] = bad
                self.write_manifest(document)
                self.stamp(TAG_B)
                self.assert_drift()
                self.stamp(TAG_A)
                self.applied()

    def test_invalid_installed_version(self):
        self.applied()
        for bad in ("latest", "v2.0", "2.0.0", "v2.0.0-rc1", "vx.y.z"):
            with self.subTest(installed=bad):
                self.stamp(bad)
                self.assert_drift()

    def test_source_not_an_object(self):
        self.applied()
        document = self.manifest()
        document["source"] = TAG_A
        self.write_manifest(document)
        self.stamp(TAG_B)
        self.assertEqual(self.run_gen(*CHECK)[0], 1)

    def test_valid_tag_predicate(self):
        for good in ("v0.0.1", "v10.20.30"):
            self.assertTrue(is_release_tag(good), good)
        for bad in (None, "", "v1", "v1.0", "1.0.0", "v1.0.0\n", " v1.0.0", "v1.0.0-rc1", 1):
            self.assertFalse(is_release_tag(bad), bad)


class PublicEntryPoint(Base):
    def test_version_only_through_install_sh(self):
        done = self.install_sh("generate")
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
        clean = self.install_sh(*CHECK)
        self.assertEqual((clean.returncode, clean.stdout, clean.stderr), (0, OK_PLAIN, ""))
        self.stamp(TAG_B)
        before = E.file_view(self.root)
        done = self.install_sh(*CHECK)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, OK_PLAIN, NOTE))
        done = self.install_sh("generate")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(E.file_view(self.root), before)
        self.assertEqual(self.manifest()["source"]["version"], TAG_A)

    def test_real_change_through_install_sh(self):
        self.assertEqual(self.install_sh("generate").returncode, 0)
        self.stamp(TAG_B)
        (self.root / "ai-rules.yaml").write_text(OFF, encoding="utf-8")
        done = self.install_sh(*CHECK)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(MANIFEST_REL, done.stdout)
        self.assertEqual(self.install_sh("generate").returncode, 0)
        self.assertEqual(self.manifest()["source"]["version"], TAG_B)
        done = self.install_sh(*CHECK)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, OK_PLAIN, ""))


if __name__ == "__main__":
    unittest.main()
