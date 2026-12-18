"""Shared helpers for the AC3 input tests (consumer repos, tree snapshots, CLI runs)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

from ai_rules_generator import cli
from ai_rules_generator.catalog import load_catalog

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "generator" / "fixtures"
CONFIGS = FIXTURES / "configs"
WIZARD = FIXTURES / "wizard"
RESOLVED = FIXTURES / "resolved"
EXAMPLES = ROOT / "examples" / "generator"

VAULT_SETS = [
    "--set", "version=1",
    "--set", "workflows.shared-local=edit-only",
    "--set", "workflows.remote-github=pull-request",
    "--set", "domains.design=false",
    "--set", "rules.human-copyable-outputs=false",
]


def catalog():
    return load_catalog(ROOT)


def load_resolved(name: str) -> Dict[str, Any]:
    return json.loads((RESOLVED / (name + ".json")).read_text(encoding="utf-8"))


def git(cwd: Path, *args: str) -> str:
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    out = subprocess.run(["git", "-C", str(cwd)] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         universal_newlines=True, env=env, check=True)
    return out.stdout


def make_consumer(parent: Path, name: str = "consumer repo") -> Path:
    """A throwaway Git repository with one commit, a dirty file and an untracked file."""
    root = parent / name
    root.mkdir(parents=True)
    git(root, "-c", "init.defaultBranch=main", "init", "-q", ".")
    git(root, "config", "user.name", "Test User")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "README.md").write_text("hello\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "notes.md").write_text("notes\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    (root / "README.md").write_text("hello, edited\n", encoding="utf-8")
    (root / "scratch.txt").write_text("untracked\n", encoding="utf-8")
    return root


def snapshot(root: Path) -> Dict[str, Any]:
    """Paths, modes, contents and symlink targets, plus git status; excludes .git internals."""
    entries: Dict[str, Any] = {}
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for name in sorted(dirnames + filenames):
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            st = os.lstat(str(full))
            if full.is_symlink():
                entries[rel] = ("link", os.readlink(str(full)))
            elif full.is_dir():
                entries[rel] = ("dir", oct(st.st_mode))
            else:
                entries[rel] = ("file", oct(st.st_mode), full.read_bytes())
    return {"entries": entries, "status": git(root, "status", "--porcelain"),
            "head": git(root, "rev-parse", "HEAD"), "refs": git(root, "show-ref")}


class EngineRecorder:
    """Stands in for ``run_engine``: records every call, returns ``code``."""

    def __init__(self, code: int = 0) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.code = code

    def __call__(self, mode, **kwargs):
        self.calls.append(dict(kwargs, mode=mode))
        return self.code


def run_cli(argv: List[str], cwd: Path, stdin_text: str = "", tty: Optional[bool] = None,
            engine: Optional[EngineRecorder] = None) -> Tuple[int, str, str, EngineRecorder]:
    """Run ``cli.main`` in-process with the engine seam replaced by a recorder."""
    engine = engine or EngineRecorder()
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(cli, "run_engine", engine):
        code = cli.main(argv, stdin=io.StringIO(stdin_text), stdout=out, stderr=err, cwd=Path(cwd),
                        package_root=ROOT, is_tty=tty)
    return code, out.getvalue(), err.getvalue(), engine


def run_subprocess(argv: List[str], cwd: Path, stdin_text: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update({"PYTHONPATH": str(ROOT / "generator"), "AI_RULES_PACKAGE_ROOT": str(ROOT),
                "PYTHONDONTWRITEBYTECODE": "1"})
    import sys
    return subprocess.run([sys.executable, "-m", "ai_rules_generator"] + argv, cwd=str(cwd), env=env,
                          input=stdin_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)


def session_lines(path: Path) -> List[str]:
    """Keystroke lines of a scripted session: ``#`` comments skipped, ``<enter>`` is empty."""
    lines = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.startswith("#"):
            continue
        lines.append("" if raw == "<enter>" else raw)
    return lines


def scripted_input(lines: List[str]):
    it = iter(lines)

    def input_fn(prompt: str) -> str:
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    return input_fn


def temp_dir():
    return tempfile.TemporaryDirectory(prefix="ai-rules-inputs-")
