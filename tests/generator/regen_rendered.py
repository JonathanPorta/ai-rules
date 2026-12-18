#!/usr/bin/env python3
"""Rewrite the golden rendered trees under tests/generator/fixtures/rendered/.

    generator/run.sh --python tests/generator/regen_rendered.py

Renders the `default` and `vault` resolved configs from the current package
and replaces the committed expected trees. Review the diff before committing:
every change is a change to generated instructions.
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "generator"))
sys.path.insert(0, ROOT)

from pathlib import Path  # noqa: E402

from ai_rules_generator.catalog import load_catalog  # noqa: E402
from ai_rules_generator.render import render  # noqa: E402
from tests.generator import render_support as rs  # noqa: E402

NAMES = ("default", "vault")


def main() -> int:
    catalog = load_catalog(Path(ROOT))
    for name in NAMES:
        filemap = render(catalog, Path(ROOT), rs.resolved_config(name))
        rs.write_fixture_tree(rs.snapshot(filemap), rs.RENDERED / name)
        print("rewrote tests/generator/fixtures/rendered/%s (%d entries)" % (name, len(filemap)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
