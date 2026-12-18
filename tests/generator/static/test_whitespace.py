"""No text file under the generator, its tests, schemas or scripts ends with a blank line or has trailing space.

A pure scan of the files git lists (tracked, plus new files not yet added), so it needs no baseline commit and
works in a shallow clone. The frozen baseline fixtures are captured data and are exempt.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
SCOPE = ("generator", "tests/generator", "schemas", "scripts")
EXEMPT = ("tests/generator/fixtures/baseline/",)


def listed_files():
    names = set()
    for extra in ([], ["--others", "--exclude-standard"]):
        out = subprocess.run(["git", "ls-files", "-z"] + extra + ["--"] + list(SCOPE), cwd=ROOT,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout
        names.update(n for n in out.decode("utf-8", "surrogateescape").split("\0") if n)
    return sorted(n for n in names if not n.startswith(EXEMPT) and "/__pycache__/" not in n)


def problems(rel):
    path = os.path.join(ROOT, rel)
    if not os.path.isfile(path) or os.path.islink(path):
        return []
    with open(path, "rb") as handle:
        data = handle.read()
    if b"\0" in data:
        return []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return []
    found = []
    if text.endswith("\n\n"):
        found.append("%s: ends with a blank line" % rel)
    for number, line in enumerate(text.split("\n"), 1):
        body = line[:-1] if line.endswith("\r") else line
        if body != body.rstrip(" \t"):
            found.append("%s:%d: trailing whitespace" % (rel, number))
            break
    return found


@unittest.skipUnless(shutil.which("git") and os.path.exists(os.path.join(ROOT, ".git")), "needs a git checkout")
class Whitespace(unittest.TestCase):
    def test_no_blank_line_at_eof_and_no_trailing_whitespace(self):
        found = [p for rel in listed_files() for p in problems(rel)]
        self.assertEqual(found, [], "fix the file, or fix the template or renderer that produces it")


if __name__ == "__main__":
    unittest.main()
