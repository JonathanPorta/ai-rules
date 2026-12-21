#!/usr/bin/env python3
"""Capture the compatibility baseline from a pinned ai-rules revision.

    python tests/generator/capture_baseline.py --revision <sha> \
        [--out tests/generator/fixtures/baseline]

The revision is materialized with ``git archive | tar -x`` into a temporary
directory, so the fixtures never depend on the working tree or on the new
generator catalog. Stdlib only.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import baseline_extract as be  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
DEFAULT_OUT = os.path.join(HERE, "fixtures", "baseline")


def materialize(revision: str, dest: str, repo: str = REPO_ROOT) -> None:
    """Extract ``revision`` into ``dest`` preserving symlinks."""
    archive = subprocess.Popen(
        ["git", "-C", repo, "archive", "--format=tar", revision],
        stdout=subprocess.PIPE,
    )
    untar = subprocess.run(["tar", "-x", "-C", dest], stdin=archive.stdout)
    if archive.stdout is not None:
        archive.stdout.close()
    if archive.wait() != 0 or untar.returncode != 0:
        raise SystemExit("could not materialize revision %s" % revision)


def capture(revision: str, repo: str = REPO_ROOT) -> Dict[str, str]:
    """Return {fixture file name: rendered text} for ``revision``."""
    with tempfile.TemporaryDirectory(prefix="baseline-rev-") as tmp:
        materialize(revision, tmp, repo)
        facts = be.extract_all(tmp)
        facts[be.CLI_FIXTURE] = be.capture_cli(tmp)
    # The tag is recorded only for the pin itself; any other capture names no tag.
    facts["provenance.json"] = {
        "revision": revision,
        "tag": be.PINNED_TAG if revision == be.PINNED_REVISION else None,
    }
    return {name: be.dumps(value) for name, value in facts.items()}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--revision",
        default=be.PINNED_REVISION,
        help="commit to capture (default: PINNED_REVISION in baseline_extract.py)",
    )
    parser.add_argument("--out", default=DEFAULT_OUT, help="fixture directory")
    args = parser.parse_args(argv)
    rendered = capture(args.revision)
    os.makedirs(args.out, exist_ok=True)
    for name, text in sorted(rendered.items()):
        with open(os.path.join(args.out, name), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        print("wrote %s" % os.path.join(args.out, name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
