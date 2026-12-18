"""F5: the production entry point never imports from the consumer directory or the caller's PYTHONPATH."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from tests.generator import engine_support as E

MARKER = "SHADOW-EXECUTED"
SHADOW_SOURCE = ('import pathlib\n'
                 'pathlib.Path(__file__).with_name("%s.marker").write_text("ran")\n'
                 'raise SystemExit("SHADOW")\n') % MARKER


def plant(directory: Path) -> None:
    for name in ("json.py", "yaml.py", "jsonschema.py", "ai_rules_generator.py", "re.py", "sitecustomize.py"):
        (directory / name).write_text(SHADOW_SOURCE, encoding="utf-8")
    package = directory / "ai_rules_generator"
    package.mkdir()
    (package / "__init__.py").write_text(SHADOW_SOURCE, encoding="utf-8")


class EntryIsolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-rules-isolation-")
        self.addCleanup(self.tmp.cleanup)
        self.root = E.make_consumer(Path(self.tmp.name), "consumer repo")
        plant(self.root)
        self.install = str(E.ROOT / "install.sh")

    def run_install(self, *args, env=None, stdin=None):
        return E.run_script(["bash", self.install] + list(args), self.root, env, stdin)

    def assert_not_shadowed(self, done):
        text = (done.stdout or "") + (done.stderr or "")
        self.assertNotIn("SHADOW", text)
        self.assertEqual(sorted(p.name for p in self.root.rglob("*.marker")), [])

    def test_no_mode_executes_consumer_modules(self):
        cases = [["generate", "--check"], ["generate", "--dry-run"], ["generate"],
                 ["generate", "--check"], ["init", "--yes"], ["generate", "--help"], ["init", "--help"]]
        for args in cases:
            with self.subTest(args=args):
                done = self.run_install(*args)
                self.assert_not_shadowed(done)
                self.assertNotIn("Traceback", done.stderr)

    def test_normal_generate_succeeds_and_check_is_clean(self):
        first = self.run_install("generate")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue((self.root / ".ai-rules-generated" / "manifest.json").exists())
        check = self.run_install("generate", "--check")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assert_not_shadowed(check)

    def test_caller_pythonpath_is_ignored(self):
        outside = Path(self.tmp.name) / "evil path"
        outside.mkdir()
        plant(outside)
        env = {"PYTHONPATH": str(outside)}
        for args in (["generate", "--check"], ["generate", "--dry-run"], ["generate"]):
            with self.subTest(args=args):
                done = self.run_install(*args, env=env)
                self.assert_not_shadowed(done)
                self.assertEqual(sorted(p.name for p in outside.glob("*.marker")), [])

    def test_caller_python_startup_and_home_are_ignored(self):
        startup = Path(self.tmp.name) / "startup.py"
        startup.write_text('import pathlib\npathlib.Path(%r).write_text("ran")\n'
                           % str(Path(self.tmp.name) / "startup.marker"), encoding="utf-8")
        done = self.run_install("generate", "--dry-run", env={"PYTHONSTARTUP": str(startup)})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((Path(self.tmp.name) / "startup.marker").exists())

    def test_ai_rules_environment_variables_still_apply(self):
        done = self.run_install("generate", env={"AI_RULES_FAIL_AFTER": "1"})
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("AI_RULES_FAIL_AFTER", done.stdout + done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_run_sh_python_keeps_its_contract(self):
        # Tests and tooling rely on --python importing the package through PYTHONPATH.
        done = E.run_script([str(E.ROOT / "generator" / "run.sh"), "--python", "-c",
                             "import os, ai_rules_generator, ruamel.yaml, jsonschema; print(os.environ['PYTHONPATH'])"],
                            Path(self.tmp.name))
        self.assertEqual((done.returncode, done.stdout.strip()), (0, str(E.ROOT / "generator")), done.stderr)

    def test_probing_ignores_consumer_modules(self):
        # find_python probes with -c while the consumer is the working directory.
        (self.root / "sys.py").write_text(SHADOW_SOURCE, encoding="utf-8")
        done = self.run_install("generate", "--dry-run")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assert_not_shadowed(done)


if __name__ == "__main__":
    unittest.main()
