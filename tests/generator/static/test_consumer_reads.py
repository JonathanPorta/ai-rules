"""Every consumer-side read goes through ``safefile.read_regular`` (nonblocking open, fstat, read the descriptor)."""

from __future__ import annotations

import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
PACKAGE = os.path.join(ROOT, "generator", "ai_rules_generator")
MODULES = ("manifest.py", "configio.py", "cli.py", "plan.py", "engine.py")
MARK = "# package-side read"
READERS = {"read_bytes", "read_text"}


class ConsumerReads(unittest.TestCase):
    def offenders(self, name):
        path = os.path.join(PACKAGE, name)
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        lines = source.splitlines()
        found = []
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            kind = None
            if isinstance(fn, ast.Attribute) and fn.attr in READERS:
                kind = "." + fn.attr
            elif isinstance(fn, ast.Name) and fn.id == "open":
                kind = "open"
            elif isinstance(fn, ast.Attribute) and fn.attr == "open" and isinstance(fn.value, ast.Name) \
                    and fn.value.id in ("io", "builtins"):
                kind = fn.value.id + ".open"
            if kind is None:
                continue
            span = lines[node.lineno - 1:(node.end_lineno or node.lineno)]
            if not any(MARK in line for line in span):
                found.append("%s:%d %s" % (name, node.lineno, kind))
        return found

    def test_no_direct_reads_in_the_consumer_facing_modules(self):
        offenders = [o for name in MODULES for o in self.offenders(name)]
        self.assertEqual(offenders, [], "read consumer files with safefile.read_regular, or mark a package "
                                        "file with '%s'" % MARK)


if __name__ == "__main__":
    unittest.main()
