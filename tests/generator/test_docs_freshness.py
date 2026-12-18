"""F13: ``docs --check --out DIR`` compares the built tree with a fresh render before the structural checks."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from ai_rules_generator import dev
from tests.generator.render_support import copy_package

ROOT = Path(__file__).resolve().parents[2]


def run_dev(root: Path, *argv: str):
    out, err = io.StringIO(), io.StringIO()
    old = os.environ.get("AI_RULES_PACKAGE_ROOT")
    os.environ["AI_RULES_PACKAGE_ROOT"] = str(root)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dev.main(list(argv))
    finally:
        if old is None:
            del os.environ["AI_RULES_PACKAGE_ROOT"]
        else:
            os.environ["AI_RULES_PACKAGE_ROOT"] = old
    return code, out.getvalue(), err.getvalue()


class DocsFreshness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-docs-")
        self.addCleanup(self.tmp.cleanup)
        self.pkg = copy_package(Path(self.tmp.name) / "pkg")
        for extra in ("schemas", "examples"):
            shutil.copytree(str(ROOT / extra), str(self.pkg / extra), ignore=shutil.ignore_patterns("__pycache__"))
        self.site = Path(self.tmp.name) / "site"
        code, out, err = run_dev(self.pkg, "docs", "--out", str(self.site))
        self.assertEqual(code, 0, err)

    def check(self):
        return run_dev(self.pkg, "docs", "--check", "--out", str(self.site))

    def test_an_unchanged_build_passes(self):
        code, out, err = self.check()
        self.assertEqual((code, err), (0, ""), out)

    def test_changed_prose_fails_and_names_the_file(self):
        page = self.site / "index.html"
        page.write_bytes(page.read_bytes().replace(b"<h1>", b"<h1>Stale ", 1))
        code, out, err = self.check()
        self.assertEqual(code, 1, out)
        self.assertIn("index.html", err)

    def test_a_deleted_page_fails(self):
        (self.site / "upgrade" / "index.html").unlink()
        code, out, err = self.check()
        self.assertEqual(code, 1, out)
        self.assertIn("upgrade/index.html", err)

    def test_an_extra_file_fails(self):
        (self.site / "extra.txt").write_text("not produced by the build\n", encoding="utf-8")
        code, out, err = self.check()
        self.assertEqual(code, 1, out)
        self.assertIn("extra.txt", err)

    def test_a_changed_catalog_text_makes_the_old_build_fail_until_rebuilt(self):
        catalog = self.pkg / "generator" / "catalog.json"
        raw = json.loads(catalog.read_text(encoding="utf-8"))
        first = next(s for s in raw["settings"] if s["key"] == "skills")
        first["applicability"] = first["applicability"] + " Changed applicability text."
        catalog.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        code, out, err = self.check()
        self.assertEqual(code, 1, (out, err))
        code, out, err = run_dev(self.pkg, "docs", "--out", str(self.site))
        self.assertEqual(code, 0, err)
        code, out, err = self.check()
        self.assertEqual((code, err), (0, ""), out)


if __name__ == "__main__":
    unittest.main()
