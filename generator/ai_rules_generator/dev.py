"""Developer entry point: ``python -m ai_rules_generator.dev <command>``.

    check             validate the catalog, the committed schema and the examples
    schema --write    regenerate schemas/ai-rules.v1.schema.json
    schema --check    fail when the committed schema is stale
    docs --out DIR    build the static settings reference into DIR (default _site)
    docs --check      build in memory and check it (add --out DIR to compare a built tree with a fresh
                      render byte for byte, then check it)

The package root is $AI_RULES_PACKAGE_ROOT when set, else the repository that
contains this module.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional

from .catalog import CatalogError, load_catalog, validate_catalog
from .errors import EXIT_DRIFT, EXIT_OK, EXIT_USAGE
from .schema import SCHEMA_RELPATH, example_problems, render_schema, schema_problems


def package_root() -> Path:
    env = os.environ.get("AI_RULES_PACKAGE_ROOT")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2]


def _cmd_check(root: Path) -> int:
    try:
        catalog = load_catalog(root)
    except CatalogError as exc:
        print("catalog: " + str(exc), file=sys.stderr)
        return EXIT_DRIFT
    problems: List[str] = list(validate_catalog(catalog, root))
    if not problems:
        # The schema and the examples are derived from the catalog. Checking
        # them against an invalid catalog would hide the real problem behind a
        # secondary failure, so report the catalog problems first.
        problems += schema_problems(catalog, root)
        problems += example_problems(catalog, root)
    for p in problems:
        print("catalog check: " + p, file=sys.stderr)
    if problems:
        print("catalog check: %d problem(s)" % len(problems), file=sys.stderr)
        return EXIT_DRIFT
    print("catalog check: OK")
    return EXIT_OK


def _cmd_schema(root: Path, write: bool) -> int:
    catalog = load_catalog(root)
    if write:
        target = root / SCHEMA_RELPATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_schema(catalog), encoding="utf-8")
        print("wrote " + SCHEMA_RELPATH)
        return EXIT_OK
    problems = schema_problems(catalog, root)
    for p in problems:
        print("schema: " + p, file=sys.stderr)
    return EXIT_DRIFT if problems else EXIT_OK


def _cmd_docs(root: Path, out: Optional[str], check: bool) -> int:
    from . import docs

    catalog = load_catalog(root)
    if check:
        fresh = docs.site_files(catalog, root)
        files = docs.read_site(Path(out)) if out else fresh
        problems = docs.check_site(files, package_root=root, catalog=catalog)
        if out:  # a built tree must equal a fresh render, byte for byte, before it counts as checked
            for rel in sorted(set(fresh) - set(files)):
                problems.append("%s is missing from %s (a fresh build produces it); rebuild with docs --out" % (rel, out))
            for rel in sorted(set(files) - set(fresh)):
                problems.append("%s in %s is not produced by a fresh build (extra file); rebuild with docs --out"
                                % (rel, out))
            for rel in sorted(set(files) & set(fresh)):
                if files[rel] != fresh[rel]:
                    problems.append("%s in %s differs from a fresh build (stale or edited); rebuild with docs --out"
                                    % (rel, out))
        for p in problems:
            print("docs check: " + p, file=sys.stderr)
        if problems:
            print("docs check: %d problem(s)" % len(problems), file=sys.stderr)
            return EXIT_DRIFT
        outbound = docs.outbound_links(files)
        print("docs check: OK (%d files, %d outbound links)" % (len(files), len(outbound)))
        for link in outbound:
            print("  outbound " + link)
        return EXIT_OK
    written = docs.build_site(catalog, root, Path(out or "_site"))
    print("wrote %d files to %s" % (len(written), out or "_site"))
    return EXIT_OK


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="ai_rules_generator.dev", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="validate catalog, schema staleness and example configs")
    sp = sub.add_parser("schema", help="write or check the committed JSON Schema")
    mode = sp.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="regenerate the schema file")
    mode.add_argument("--check", action="store_true", help="exit 1 when the schema file is stale")
    dp = sub.add_parser("docs", help="build or check the static settings reference")
    dp.add_argument("--out", default=None, metavar="DIR", help="output directory (default _site); with --check, a built tree to check")
    dp.add_argument("--check", action="store_true", help="check the site and exit 1 listing every problem; writes nothing")
    args = parser.parse_args(argv)
    root = package_root()
    try:
        if args.cmd == "check":
            return _cmd_check(root)
        if args.cmd == "schema":
            return _cmd_schema(root, args.write)
        return _cmd_docs(root, args.out, args.check)
    except CatalogError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
