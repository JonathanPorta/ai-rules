"""Shared helpers for the engine, end-to-end and install-dispatch tests."""

from __future__ import annotations

import atexit
import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from unittest import mock

from ai_rules_generator import cli

from tests.generator import inputs_support as S
from tests.generator.inputs_support import ROOT, make_consumer, snapshot  # noqa: F401
from tests.generator.render_support import PACKAGE_PIECES

EXTRA_PIECES = ["install.sh", "setup.sh", ".version", "generator/run.sh", "generator/requirements.txt",
                "generator/ai_rules_generator", "schemas", "examples"]
_PACKAGE: Optional[Path] = None


def package_copy() -> Path:
    """One shared private copy of the package (used as an installed or external checkout)."""
    global _PACKAGE
    if _PACKAGE is None:
        base = Path(tempfile.mkdtemp(prefix="ai-rules-pkg-"))
        atexit.register(shutil.rmtree, str(base), True)
        dest = base / "pkg"
        for piece in PACKAGE_PIECES + EXTRA_PIECES:
            source = ROOT / piece
            if not os.path.lexists(str(source)):
                continue
            target = dest / piece
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(str(source), str(target), symlinks=True,
                                ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
            else:
                shutil.copy2(str(source), str(target))
        _PACKAGE = dest
    return _PACKAGE


def install_package(consumer: Path) -> Path:
    dest = consumer / ".ai-rules"
    shutil.copytree(str(package_copy()), str(dest), symlinks=True)
    return dest


def gen(consumer: Path, argv: List[str], stdin: str = "", tty: Optional[bool] = None,
        env: Optional[Dict[str, str]] = None, package_root: Optional[Path] = None,
        cwd: Optional[Path] = None) -> Tuple[int, str, str]:
    """Run the real CLI and engine in-process; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, env or {}):
        code = cli.main(list(argv), stdin=io.StringIO(stdin), stdout=out, stderr=err,
                        cwd=Path(cwd or consumer), package_root=package_root or ROOT, is_tty=tty)
    return code, out.getvalue(), err.getvalue()


def tree(consumer: Path) -> Dict[str, object]:
    return snapshot(consumer)["entries"]


def git_state(root: Path) -> Dict[str, object]:
    index = (root / ".git" / "index").read_bytes()
    return {
        "head": S.git(root, "rev-parse", "HEAD"),
        "refs": S.git(root, "show-ref"),
        "ls": S.git(root, "ls-files", "-s"),
        "index": index,
        "unrelated": [l for l in S.git(root, "status", "--porcelain").splitlines()
                      if l.endswith("README.md") or l.endswith("scratch.txt")],
    }


def run_script(args: List[str], cwd: Path, env: Optional[Dict[str, str]] = None,
               stdin: Optional[bytes] = None) -> subprocess.CompletedProcess:
    full = dict(os.environ)
    full.update(env or {})
    return subprocess.run(args, cwd=str(cwd), env=full, input=stdin, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=stdin is None)


def run_setup(consumer: Path, *args: str) -> subprocess.CompletedProcess:
    return run_script(["bash", str(consumer / ".ai-rules" / "setup.sh")] + list(args), consumer)
