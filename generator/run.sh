#!/usr/bin/env bash
set -euo pipefail

# generator/run.sh — locate the isolated generator environment and run the
# ai_rules_generator package from the local package. It never installs,
# updates or contacts the network unless called with --setup.
#
# Usage:
#   generator/run.sh --setup            Create the pinned, hash-checked environment.
#   generator/run.sh --python ARGS...   Run the environment's interpreter (tests, tooling).
#   generator/run.sh ARGS...            Run: python -m ai_rules_generator ARGS...
#
# The environment lives OUTSIDE the consumer repository and the installed
# package so that neither is modified:
#   ${AI_RULES_GENERATOR_HOME:-${XDG_CACHE_HOME:-$HOME/.cache}/ai-rules-generator}/venv-<key>
# where <key> is derived from requirements.txt and the interpreter version.
#
# Exit codes: 3 for a missing runtime or environment (matches the generator's
# "blocked writes, missing runtime or I/O failures" code).

GEN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PACKAGE_ROOT="$(cd "$GEN_DIR/.." && pwd -P)"
REQUIREMENTS="$GEN_DIR/requirements.txt"
MIN_MINOR=9

err() { printf '%s\n' "ai-rules generator: $*" >&2; }

# Shell-quote a path for a copy-pasteable recovery command.
quote() { printf '%q' "$1"; }

find_python() {
  local candidate
  for candidate in "${AI_RULES_PYTHON:-}" python3 python; do
    [[ -n "$candidate" ]] || continue
    if command -v "$candidate" >/dev/null 2>&1 \
       && "$candidate" -I -c "import sys; raise SystemExit(0 if sys.version_info >= (3, $MIN_MINOR) else 1)" 2>/dev/null; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

PYTHON_BIN="$(find_python || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  err "Python 3.$MIN_MINOR or newer is required for 'init' and 'generate'."
  err "Install Python 3, or set AI_RULES_PYTHON to an interpreter, then run:"
  err "  make -C $(quote "$PACKAGE_ROOT") setup"
  exit 3
fi

PY_VERSION="$("$PYTHON_BIN" -I -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
REQ_DIGEST="$(sha256_of "$REQUIREMENTS")"
ENV_HOME="${AI_RULES_GENERATOR_HOME:-${XDG_CACHE_HOME:-$HOME/.cache}/ai-rules-generator}"
VENV="$ENV_HOME/venv-py${PY_VERSION}-${REQ_DIGEST:0:16}"
VENV_PY="$VENV/bin/python"

setup_env() {
  if [[ -x "$VENV_PY" && -f "$VENV/.ai-rules-ready" ]]; then
    echo "Generator environment already present: $VENV"
    return 0
  fi
  mkdir -p "$ENV_HOME"
  local staging="$VENV.tmp.$$"
  rm -rf "$staging"
  local rc=0
  "$PYTHON_BIN" -I -m venv "$staging" || { rc=$?; rm -rf "$staging"; exit "$rc"; }
  "$staging/bin/python" -I -m pip install --quiet --disable-pip-version-check \
    --no-input --require-hashes --only-binary=:all: -r "$REQUIREMENTS" \
    || { rc=$?; rm -rf "$staging"; exit "$rc"; }
  : > "$staging/.ai-rules-ready"
  rm -rf "$VENV"
  mv "$staging" "$VENV"
  # venv scripts embed the staging path; the interpreter itself does not need
  # them, and nothing here uses console scripts.
  echo "Generator environment created: $VENV"
}

if [[ "${1:-}" == "--setup" ]]; then
  setup_env
  exit 0
fi

# True when this is an interactive 'init' whose every option the Python parser
# also accepts (it has allow_abbrev=False; this check must be at least as strict).
init_offer_applies() {
  [[ "${1:-}" == "init" ]] || return 1
  [[ -t 0 && -t 2 ]] || return 1
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --no-config) ;;
      --project-root=* | --config=* | --set=*) ;;
      --project-root | --config | --set)
        [[ $# -ge 2 && "$2" != -* ]] || return 1
        shift
        ;;
      -*) return 1 ;;
      *) return 1 ;;
    esac
    shift
  done
  return 0
}

print_missing() {
  err "the generator environment is missing for Python $PY_VERSION."
  err "Legacy install and setup commands do not need it. To create it, run:"
  err "  make -C $(quote "$PACKAGE_ROOT") setup"
}

if [[ ! -x "$VENV_PY" || ! -f "$VENV/.ai-rules-ready" ]]; then
  if ! init_offer_applies "$@"; then
    print_missing
    exit 3
  fi
  err "the generator environment is missing for Python $PY_VERSION."
  err "'init' can create it now: a one-time download of pinned, hash-checked packages (network needed)."
  err "It is stored outside this repository, in $VENV."
  printf '%s' "Create it now? [y/N] " >&2
  answer=""
  read -r answer || answer=""
  case "$answer" in
    [Yy] | [Yy][Ee][Ss]) ;;
    *)
      print_missing
      exit 3
      ;;
  esac
  # A separate process, so its own `set -e` applies: inside an `if` or `||`
  # condition a failed pip install would not stop setup_env, and a broken
  # environment would be marked ready.
  # Its progress line joins the offer on stderr; stdout stays the wizard's.
  if ! bash "$GEN_DIR/run.sh" --setup >&2; then
    err "the generator environment could not be created (see the output above)."
    err "Nothing in this repository was changed. When the network is available, run:"
    err "  make -C $(quote "$PACKAGE_ROOT") setup"
    exit 3
  fi
fi

# Keep interpreter caches out of the (possibly read-only) package tree.
export PYTHONDONTWRITEBYTECODE=1
export AI_RULES_PACKAGE_ROOT="$PACKAGE_ROOT"

# Tests and tooling: the package comes from PYTHONPATH, as the caller expects.
if [[ "${1:-}" == "--python" ]]; then
  shift
  export PYTHONPATH="$GEN_DIR"
  exec "$VENV_PY" "$@"
fi

# Production: the consumer repository is the working directory, so run in
# isolated mode (-I: no current directory or script directory on sys.path, and
# PYTHON* variables ignored). launch.py adds the package directory itself.
unset PYTHONPATH PYTHONSTARTUP PYTHONHOME
exec "$VENV_PY" -I "$GEN_DIR/launch.py" "$@"
