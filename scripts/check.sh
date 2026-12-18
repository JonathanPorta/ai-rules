#!/usr/bin/env bash
set -euo pipefail

# scripts/check.sh — the fast static checks behind `make check`.
# No network, no writes outside temporary directories.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

fail=0
step() { printf '\n== %s\n' "$*"; }

step "Bash syntax (every .sh file)"
while IFS= read -r -d '' f; do
  if ! bash -n "$f"; then
    echo "syntax error: $f"
    fail=1
  fi
done < <(find . \( -path ./.git -o -path ./_site \) -prune -o -type f -name '*.sh' -print0)

step "ShellCheck (severity: warning)"
if command -v shellcheck >/dev/null 2>&1; then
  sc_files=()
  while IFS= read -r -d '' f; do
    sc_files+=("$f")
  done < <(find . \( -path ./.git -o -path ./_site \) -prune -o -type f -name '*.sh' -print0)
  if ! shellcheck --severity=warning "${sc_files[@]}"; then
    fail=1
  fi
elif [[ "${AI_RULES_REQUIRE_SHELLCHECK:-0}" == "1" ]]; then
  echo "shellcheck is required (AI_RULES_REQUIRE_SHELLCHECK=1) but is not installed."
  fail=1
else
  echo "SKIPPED: shellcheck is not installed. CI sets AI_RULES_REQUIRE_SHELLCHECK=1."
fi

step "Hidden Unicode scan"
if ! python3 scripts/check-hidden-unicode.py; then
  fail=1
fi

step "Static generator checks (baseline, catalog, schema, documentation coverage)"
if ! generator/run.sh --python -m unittest discover -s tests/generator/static -t . -p 'test_*.py'; then
  fail=1
fi

if [[ "$fail" -ne 0 ]]; then
  printf '\nmake check: FAILED\n' >&2
  exit 1
fi
printf '\nmake check: OK\n'
