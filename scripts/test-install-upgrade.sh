#!/usr/bin/env bash
set -euo pipefail

# test-install-upgrade.sh -- exercise a real install and upgrade with git subtree,
# using only temporary local repositories. Nothing here reaches the network or the
# caller's git configuration.
#
# What it builds (all under one mktemp directory, removed on exit unless KEEP=1):
#   * a "source" repository holding two tagged snapshots of this tree:
#       v90.0.0 (snapshot A) and v90.1.0 (snapshot B). Each stamps a matching
#       .version file. B changes one shipped rule sentence and one route template
#       sentence, so a copied file and a rendered file both differ.
#   * a consumer repository (its path contains a space).
#   * a private global git config that rewrites the GitHub URL install.sh uses to
#     the local source repository, plus GIT_ALLOW_PROTOCOL=file and fake curl/wget
#     so anything that tries to leave the machine fails loudly and is reported.
#
# Flow: install A (piped bootstrap, as a user would), legacy setup.sh, user text,
# adopt the generator, commit; dirty-tree behavior; pull B with install.sh;
# generate --check (drift), --dry-run, generate, --check, generate again.
#
# Requires the generator environment (run `make setup` once). It installs nothing.
#
# Environment:
#   KEEP=1                 keep the temporary directory and print its path
#   INSTALL_TEST_SOURCE=   tree to snapshot instead of this repository (default: repo root)

PASS=0
FAIL=0
STEP=0
RC=0
OUT=""
WD=""
START_TIME=$(date +%s)

ok()  { PASS=$((PASS + 1)); printf 'PASS: %s\n' "$*"; }
bad() { FAIL=$((FAIL + 1)); printf 'FAIL: %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 2; }
check() { # check <description> <command...>
  local desc=$1
  shift
  if "$@"; then ok "$desc"; else bad "$desc"; fi
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT="$(cd "${INSTALL_TEST_SOURCE:-$SCRIPT_DIR/..}" && pwd -P)"
TAG_A="v90.0.0"
TAG_B="v90.1.0"
TAG_C="v90.2.0"  # a release that changes only .version

# ---------------------------------------------------------------- prerequisites
command -v git >/dev/null 2>&1 || die "git is required."
# 'git subtree' with no arguments prints its usage and exits non-zero, so the
# output is captured first: under pipefail a direct pipeline would fail even
# when the usage text is there.
subtree_usage="$(git subtree 2>&1 || true)"
grep -qi usage <<<"$subtree_usage" || die "git subtree is required (see install.sh for how to get it)."
if command -v sha256sum >/dev/null 2>&1; then
  SHA=(sha256sum)
elif command -v shasum >/dev/null 2>&1; then
  SHA=(shasum -a 256)
else
  die "sha256sum or shasum is required."
fi
[[ -f "$ROOT/install.sh" && -f "$ROOT/generator/run.sh" ]] || die "$ROOT is not an ai-rules tree."
git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1 || die "$ROOT is not a git repository (needed to list files)."
if ! "$ROOT/generator/run.sh" --python -c 'pass' >/dev/null 2>&1; then
  printf 'ERROR: the generator environment is missing. Run: make setup\n' >&2
  printf '       (this test never installs anything; it reuses the environment that make setup creates)\n' >&2
  exit 3
fi
ORIGIN="$(grep '^origin=' "$ROOT/.version" 2>/dev/null | cut -d= -f2- || true)"
[[ -n "$ORIGIN" ]] || die "$ROOT/.version has no origin= line."
CLONE_URL="${ORIGIN}.git"

# ------------------------------------------------------------------ sandbox
TMP="$(mktemp -d "${TMPDIR:-/tmp}/ai-rules-install-test.XXXXXX")"
TMP="$(cd "$TMP" && pwd -P)"
cleanup() {
  local rc=$?
  if [[ "${KEEP:-0}" == 1 ]]; then
    printf 'KEEP=1: leaving %s\n' "$TMP"
  else
    rm -rf "$TMP"
  fi
  exit "$rc"
}
trap cleanup EXIT

SRC="$TMP/source"
CONSUMER="$TMP/my consumer repo"
CONSUMER2="$TMP/second consumer"
LOGS="$TMP/logs"
GUARD_DIR="$TMP/guard-bin"
GUARD_FIRED="$TMP/guard-fired"
mkdir -p "$LOGS" "$GUARD_DIR"

unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY \
  GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT \
  AI_RULES_HOST AI_RULES_OWNER AI_RULES_REPO
export GIT_CONFIG_GLOBAL="$TMP/gitconfig"
export GIT_CONFIG_NOSYSTEM=1
export GIT_ALLOW_PROTOCOL=file
export GIT_TERMINAL_PROMPT=0
export GIT_MERGE_AUTOEDIT=no
export GIT_EDITOR=true
export AI_RULES_LATEST_TAG="$TAG_A"
: > "$GIT_CONFIG_GLOBAL"
git config --file "$GIT_CONFIG_GLOBAL" user.name "Install Test"
git config --file "$GIT_CONFIG_GLOBAL" user.email "install-test@example.invalid"
git config --file "$GIT_CONFIG_GLOBAL" init.defaultBranch main
git config --file "$GIT_CONFIG_GLOBAL" commit.gpgsign false
git config --file "$GIT_CONFIG_GLOBAL" tag.gpgsign false
git config --file "$GIT_CONFIG_GLOBAL" protocol.version 2
git config --file "$GIT_CONFIG_GLOBAL" url."$SRC".insteadOf "$CLONE_URL"

# Fake network clients: any use is recorded and fails.
for tool in curl wget; do
  cat > "$GUARD_DIR/$tool" <<EOF
#!/bin/sh
echo "$tool \$*" >> "$GUARD_FIRED"
echo "install-test guard: $tool is not allowed (no network)" >&2
exit 97
EOF
  chmod +x "$GUARD_DIR/$tool"
done
export PATH="$GUARD_DIR:$PATH"

# ------------------------------------------------------------------ helpers
sha_stdin() { "${SHA[@]}" | cut -d' ' -f1; }

# Digest of every regular file and symlink target below a directory (.git excluded).
files_digest() {
  (
    cd "$1"
    {
      find . -path ./.git -prune -o -type f -print0 | LC_ALL=C sort -z | xargs -0 "${SHA[@]}"
      find . -path ./.git -prune -o -type l -print | LC_ALL=C sort | while IFS= read -r link; do
        printf '%s -> %s\n' "$link" "$(readlink "$link")"
      done
    } | sha_stdin
  )
}

# Refs, HEAD, index (two ways) and the whole .ai-rules subtree, as comparable text.
git_state() {
  (
    cd "$WD"
    echo "refs:"
    git for-each-ref
    echo "HEAD: $(git rev-parse HEAD) $(git symbolic-ref -q HEAD || echo detached)"
    echo "index: $(git ls-files -s | sha_stdin)"
    echo "tree: $(git write-tree)"
    echo "subtree: $(files_digest .ai-rules)"
  )
}

# Run a command in $WD, capturing combined output in $OUT and the status in $RC.
run() {
  local label=$1
  shift
  STEP=$((STEP + 1))
  OUT="$LOGS/$(printf '%02d' "$STEP")-$label.log"
  set +e
  (cd "$WD" && "$@") > "$OUT" 2>&1
  RC=$?
  set -e
}

show_output() { sed 's/^/    | /' "$OUT" | tail -30; }

expect_rc() { # expect_rc <rc> <description> <command...>
  local want=$1 desc=$2
  shift 2
  run step "$@"
  if [[ "$RC" -eq "$want" ]]; then
    ok "$desc (exit $RC)"
  else
    bad "$desc (exit $RC, wanted $want)"
    show_output
  fi
}

out_has() { grep -qF -- "$1" "$OUT"; }
out_lacks() { ! grep -qF -- "$1" "$OUT"; }
not() { ! "$@"; }
out_line() { grep -qE -- "$1" "$OUT"; }
HINT_LEAD="This repository uses the rules generator"
HINT_CMD_RE='  \.ai-rules/install\.sh generate --check($|'$'\033'')'
OLD_HINT="Regenerate so the generated files match"
file_has() { grep -qF -- "$2" "$WD/$1"; }
file_lacks() { ! grep -qF -- "$2" "$WD/$1"; }

# Run a generator command and compare git state (and, for read-only modes, the whole
# working tree) before and after.  mode: ro = nothing may change; rw = only the
# working tree may change.
gen_op() { # gen_op <rc> <ro|rw> <description> <args...>
  local want=$1 mode=$2 desc=$3
  shift 3
  local before after wbefore="" wafter=""
  before="$(git_state)"
  if [[ "$mode" == ro ]]; then wbefore="$(files_digest "$WD")"; fi
  expect_rc "$want" "$desc" ./.ai-rules/install.sh "$@"
  after="$(git_state)"
  if [[ "$mode" == ro ]]; then wafter="$(files_digest "$WD")"; fi
  if [[ "$before" == "$after" ]]; then
    ok "$desc: refs, HEAD, index and .ai-rules subtree unchanged"
  else
    bad "$desc: refs, HEAD, index or .ai-rules subtree changed"
    diff <(printf '%s\n' "$before") <(printf '%s\n' "$after") | sed 's/^/    | /' || true
  fi
  if [[ "$mode" == ro ]]; then
    if [[ "$wbefore" == "$wafter" ]]; then
      ok "$desc: working tree unchanged"
    else
      bad "$desc: working tree changed"
    fi
  fi
}

replace_once() { # replace_once <file> <old> <new>; fails the run if old is absent
  local file=$1 old=$2 new=$3 content updated
  content="$(cat "$file"; printf x)"
  content="${content%x}"
  case "$content" in *"$old"*) ;; *) die "expected text not found in $file: $old" ;; esac
  updated="${content/"$old"/$new}"
  printf '%s' "$updated" > "$file"
}

manifest_field() { # manifest_field <file> <version|digest> : the source block's value
  awk -v k="\"$2\":" '/"source"/ {s = 1} s && index($0, k) {gsub(/^[^:]*: *"|",?$/, ""); print; exit}' "$1"
}

commit_all() { # commit_all <message>  (in $WD)
  (cd "$WD" && git add -A && git commit -q -m "$1")
}

new_consumer() { # new_consumer <dir>
  mkdir -p "$1"
  (
    cd "$1"
    git init -q
    printf 'node_modules/\n*.log\n' > .gitignore
    printf '# Example project\n\nUser-owned README.\n' > README.md
    git add -A
    git commit -q -m "fixture: initial commit"
  )
}

bootstrap_install() { # install the tag in AI_RULES_LATEST_TAG the way the curl-pipe does
  STEP=$((STEP + 1))
  OUT="$LOGS/$(printf '%02d' "$STEP")-bootstrap.log"
  set +e
  (cd "$WD" && git -C "$SRC" show "$TAG_A:install.sh" | bash) > "$OUT" 2>&1
  RC=$?
  set -e
}

# ------------------------------------------------------------ 1. source repo
echo "== Source repository with two tagged snapshots"
mkdir -p "$SRC"
git -C "$SRC" init -q

copy_tree_into_source() {
  local list="$TMP/filelist"
  : > "$list"
  git -C "$ROOT" ls-files -co --exclude-standard | while IFS= read -r f; do
    if [[ -e "$ROOT/$f" || -L "$ROOT/$f" ]]; then printf '%s\n' "$f" >> "$list"; fi
  done
  tar -C "$ROOT" -cf - -T "$list" | tar -C "$SRC" -xf -
}

stamp_version() { printf 'origin=%s\ntag=%s\n' "$ORIGIN" "$1" > "$SRC/.version"; }

RULE_FILE="rules/12-human-copyable-outputs.md"
RULE_OLD="Do not automatically copy to the clipboard."
RULE_NEW="Do not automatically copy to the clipboard (snapshot B rule text)."
ROUTE_FILE="generator/templates/routes/shared-local-edit-only.md"
ROUTE_OLD="The sync tool owns automatic commits and sync."
ROUTE_NEW="The sync tool owns automatic commits and sync (snapshot B route text)."

copy_tree_into_source
stamp_version "$TAG_A"
git -C "$SRC" add -A
git -C "$SRC" commit -q -m "snapshot A"
git -C "$SRC" tag "$TAG_A"

replace_once "$SRC/$RULE_FILE" "$RULE_OLD" "$RULE_NEW"
replace_once "$SRC/$ROUTE_FILE" "$ROUTE_OLD" "$ROUTE_NEW"
stamp_version "$TAG_B"
git -C "$SRC" add -A
git -C "$SRC" commit -q -m "snapshot B"
git -C "$SRC" tag "$TAG_B"

WD="$TMP"
check "source tags $TAG_A and $TAG_B exist and differ" \
  test "$(git -C "$SRC" rev-parse "$TAG_A^{commit}")" != "$(git -C "$SRC" rev-parse "$TAG_B^{commit}")"
check ".version at $TAG_A matches its tag" \
  test "$(git -C "$SRC" show "$TAG_A:.version")" = "$(printf 'origin=%s\ntag=%s' "$ORIGIN" "$TAG_A")"
check ".version at $TAG_B matches its tag" \
  test "$(git -C "$SRC" show "$TAG_B:.version")" = "$(printf 'origin=%s\ntag=%s' "$ORIGIN" "$TAG_B")"
check "snapshot B differs from A in the rule file" \
  test "$(git -C "$SRC" show "$TAG_A:$RULE_FILE")" != "$(git -C "$SRC" show "$TAG_B:$RULE_FILE")"
check "snapshot B differs from A in the route template" \
  test "$(git -C "$SRC" show "$TAG_A:$ROUTE_FILE")" != "$(git -C "$SRC" show "$TAG_B:$ROUTE_FILE")"
check "both snapshots carry the generator" \
  bash -c 'git -C "$1" cat-file -e "$2:generator/run.sh" && git -C "$1" cat-file -e "$3:generator/run.sh"' _ "$SRC" "$TAG_A" "$TAG_B"

# ---------------------------------------------------- no-network guard control
WD="$TMP"
run guard-control git ls-remote https://example.invalid/none.git
if [[ "$RC" -ne 0 ]] && grep -qi "not allowed" "$OUT"; then
  ok "network guard: a non-local git URL is refused (GIT_ALLOW_PROTOCOL=file)"
else
  bad "network guard: a non-local git URL was not refused"
  show_output
fi
run rewrite-control git ls-remote "$CLONE_URL" "refs/tags/$TAG_A"
if [[ "$RC" -eq 0 ]] && grep -q "refs/tags/$TAG_A" "$OUT"; then
  ok "URL rewrite: $CLONE_URL resolves to the local source repository"
else
  bad "URL rewrite: $CLONE_URL did not resolve to the local source repository"
  show_output
fi

# ------------------------------------------------------ 2. consumer + install A
echo "== Consumer: install $TAG_A"
new_consumer "$CONSUMER"
WD="$CONSUMER"
export AI_RULES_LATEST_TAG="$TAG_A"
bootstrap_install
if [[ "$RC" -eq 0 && -f "$CONSUMER/.ai-rules/setup.sh" ]]; then
  ok "bootstrap install of $TAG_A through a pipe (exit $RC)"
else
  bad "bootstrap install of $TAG_A (exit $RC)"
  show_output
fi
check ".ai-rules/.version reports $TAG_A" grep -qx "tag=$TAG_A" "$CONSUMER/.ai-rules/.version"
check "install.sh left the .ai-local/ gitignore entry for the consumer to commit" \
  grep -qF "# ai-rules-local-config" "$CONSUMER/.gitignore"
check "the package carries the generator" test -x "$CONSUMER/.ai-rules/generator/run.sh"
check "fresh install next steps lead with install.sh init" out_has "  1. Run: .ai-rules/install.sh init"
check "fresh install next steps mention the environment offer" \
  out_has "The first run offers to create the generator environment (one download)."
check "fresh install next steps still name setup.sh" \
  out_has "Legacy platform stubs instead: .ai-rules/setup.sh --platforms cursor,windsurf,copilot"
check "fresh install no longer leads with setup.sh" out_lacks "  1. Run: .ai-rules/setup.sh"
check "fresh install step 3 names the repository-root AGENTS.md" \
  out_has "  3. Read AGENTS.md at the repository root; it points agents to the"
check "fresh install step 3 names the generated dispatcher" \
  out_has ".ai-rules-generated/AGENTS.md"
check "fresh install no longer sends a generator user to the package defaults" \
  out_lacks "Read .ai-rules/AGENTS.md"

# ----------------------------------------------------- 3. legacy setup + user text
echo "== Legacy setup and user text"
expect_rc 0 "legacy setup.sh" ./.ai-rules/setup.sh --platforms claude,copilot,amp
USER_AGENTS="USER-TEXT-IN-AGENTS-MD"
USER_CLAUDE="USER-TEXT-IN-CLAUDE-MD"
printf '%s\n' "$USER_AGENTS" >> "$CONSUMER/AGENTS.md"
printf '%s\n' "$USER_CLAUDE" >> "$CONSUMER/CLAUDE.md"
commit_all "fixture: legacy setup, gitignore and user text"
check "consumer is clean after the legacy fixture commit" test -z "$(git -C "$CONSUMER" status --porcelain)"

# --------------------------------------------------------------- 4. adopt generator
echo "== Adopt the generator"
cat > "$CONSUMER/ai-rules.yaml" <<'EOF'
version: 1
workflows:
  shared-local: edit-only
  remote-github: pull-request
EOF
CONFIG_SHA="$(sha_stdin < "$CONSUMER/ai-rules.yaml")"
MANIFEST=".ai-rules-generated/manifest.json"

survives() { # survives <step label>
  local label=$1
  check "$label: ai-rules.yaml bytes unchanged" \
    test "$(sha_stdin < "$CONSUMER/ai-rules.yaml")" = "$CONFIG_SHA"
  check "$label: user text in AGENTS.md survives" file_has AGENTS.md "$USER_AGENTS"
  check "$label: user text in CLAUDE.md survives" file_has CLAUDE.md "$USER_CLAUDE"
}

gen_op 1 ro "generate --check before adoption reports drift" generate --check
gen_op 0 rw "generate adopts the legacy wiring" generate
survives "after adoption"
check "manifest records source $TAG_A" \
  test "$(manifest_field "$CONSUMER/$MANIFEST" version)" = "$TAG_A"
MANIFEST_DIGEST_A="$(manifest_field "$CONSUMER/$MANIFEST" digest)"
gen_op 0 ro "generate --check after adoption" generate --check
commit_all "fixture: adopt generator"
check "consumer is clean after committing the adopted fixture" test -z "$(git -C "$CONSUMER" status --porcelain)"
check "rule text A is generated" file_has ".ai-rules-generated/rules/12-human-copyable-outputs.md" "$RULE_OLD"
check "route text A is generated" file_has ".ai-rules-generated/routes/shared-local-edit-only.md" "$ROUTE_OLD"
check "snapshot B rule text is not generated yet" \
  file_lacks ".ai-rules-generated/rules/12-human-copyable-outputs.md" "(snapshot B rule text)"

# init --yes in a second, independent consumer
WD="$CONSUMER2"
new_consumer "$CONSUMER2"
bootstrap_install
if [[ "$RC" -eq 0 ]]; then ok "second consumer: bootstrap install of $TAG_A"; else bad "second consumer: bootstrap install"; show_output; fi
commit_all "fixture: gitignore"
expect_rc 0 "second consumer: init --yes writes the config and generates" \
  ./.ai-rules/install.sh init --yes \
  --set workflows.shared-local=edit-only --set workflows.remote-github=pull-request
check "second consumer: init --yes created ai-rules.yaml" test -s "$CONSUMER2/ai-rules.yaml"
expect_rc 0 "second consumer: generate --check is clean after init" ./.ai-rules/install.sh generate --check
WD="$CONSUMER"

# --------------------------------------------------------------- 5. dirty tree
echo "== Dirty consumer"
printf 'uncommitted edit\n' >> "$CONSUMER/README.md"
printf 'untracked\n' > "$CONSUMER/untracked-note.txt"
gen_op 0 ro "dirty tree: generate --check works" generate --check
gen_op 0 ro "dirty tree: generate (nothing to change) works" generate
check "dirty tree: the user's uncommitted edit is still there" file_has README.md "uncommitted edit"
# The real legacy subtree update must keep its preflight.
export AI_RULES_LATEST_TAG="$TAG_B"
before="$(git_state)"
wbefore="$(files_digest "$CONSUMER")"
expect_rc 1 "dirty tree: install.sh update refuses" ./.ai-rules/install.sh
check "dirty tree: refusal uses the usual preflight message" \
  out_has "You have uncommitted changes. Commit or stash them before installing."
check "dirty tree: refusal changed nothing in git" test "$before" = "$(git_state)"
check "dirty tree: refusal changed nothing in the working tree" test "$wbefore" = "$(files_digest "$CONSUMER")"
check "dirty tree: .ai-rules/.version still reports $TAG_A" grep -qx "tag=$TAG_A" "$CONSUMER/.ai-rules/.version"
git -C "$CONSUMER" checkout -q -- README.md
rm -f "$CONSUMER/untracked-note.txt"
check "dirty tree: consumer is clean again" test -z "$(git -C "$CONSUMER" status --porcelain)"
survives "after the dirty-tree checks"

# ------------------------------------------------------------------ 6. pull B
echo "== Upgrade to $TAG_B with install.sh"
export AI_RULES_LATEST_TAG="$TAG_B"
expect_rc 0 "install.sh --dry-run previews $TAG_B" ./.ai-rules/install.sh --dry-run
check "dry run with a config prints no generator hint" out_lacks "$HINT_LEAD"
check "dry run with a config prints no generate --check line" not out_line "$HINT_CMD_RE"
expect_rc 0 "install.sh pulls $TAG_B" ./.ai-rules/install.sh
check "install.sh reported the update" out_has "Update complete: $TAG_A"
check "update with ai-rules.yaml prints the check-first hint" \
  out_has "$HINT_LEAD (ai-rules.yaml)."
check "check-first hint shows the complete generate --check command line" out_line "$HINT_CMD_RE"
check "check-first hint explains exit 0" out_has "Exit 0 means nothing needs regenerating"
check "check-first hint explains exit 1" out_has "Exit 1 lists drift"
check "update no longer advises unconditional regeneration" out_lacks "$OLD_HINT"
check ".ai-rules/.version reports $TAG_B" grep -qx "tag=$TAG_B" "$CONSUMER/.ai-rules/.version"
check "the pull left the consumer clean" test -z "$(git -C "$CONSUMER" status --porcelain)"
check "package rule text is now B" file_has ".ai-rules/$RULE_FILE" "(snapshot B rule text)"
expect_rc 0 "install.sh --check reports up to date" ./.ai-rules/install.sh --check
check "install.sh --check says up to date" out_has "up to date"
expect_rc 0 "install.sh again is already up to date" ./.ai-rules/install.sh
check "already up to date prints no generator hint" out_lacks "$HINT_LEAD"
check "already up to date prints no generate --check line" not out_line "$HINT_CMD_RE"
survives "after pulling $TAG_B"
check "manifest still reflects $TAG_A before regeneration" \
  test "$(manifest_field "$CONSUMER/$MANIFEST" version)" = "$TAG_A"

# An update in a repository without a generator config keeps today's output.
WD="$CONSUMER2"
rm -rf "$CONSUMER2/ai-rules.yaml" "$CONSUMER2/.ai-rules-generated"
commit_all "fixture: drop the generator config"
check "second consumer is clean without a config" test -z "$(git -C "$CONSUMER2" status --porcelain)"
expect_rc 0 "second consumer without a config: install.sh pulls $TAG_B" ./.ai-rules/install.sh
check "second consumer without a config reported the update" out_has "Update complete: $TAG_A"
check "update without a config prints no generate --check line" not out_line "$HINT_CMD_RE"
check "update without a config does not mention the generator" out_lacks "rules generator"
WD="$CONSUMER"

# ---------------------------------------------------------- 7. drift and regenerate
echo "== Drift, regeneration and repeat"
gen_op 1 ro "after the pull: generate --check reports drift" generate --check
check "drift report lists the changed rule copy" out_has ".ai-rules-generated/rules/12-human-copyable-outputs.md"
check "drift report lists the changed route" out_has ".ai-rules-generated/routes/shared-local-edit-only.md"
check "drift report names the repair command" out_has "repair: .ai-rules/install.sh generate"
check "drift report lists the manifest" out_has "$MANIFEST"
survives "after the drift check"

gen_op 0 ro "generate --dry-run previews without writing" generate --dry-run
check "dry run shows the changed route text" out_has "snapshot B route text"
check "manifest still reflects $TAG_A after the dry run" \
  test "$(manifest_field "$CONSUMER/$MANIFEST" version)" = "$TAG_A"

gen_op 0 rw "generate regenerates for $TAG_B" generate
REGEN_SUMMARY="$(grep -E '^created [0-9]+, updated' "$OUT" | head -1 || true)"
REGEN_FILES="$(git -C "$CONSUMER" status --porcelain | wc -l | tr -d ' ')"
survives "after regeneration"
check "manifest reflects $TAG_B" test "$(manifest_field "$CONSUMER/$MANIFEST" version)" = "$TAG_B"
check "manifest digest changed" \
  test -n "$(manifest_field "$CONSUMER/$MANIFEST" digest)" -a "$(manifest_field "$CONSUMER/$MANIFEST" digest)" != "$MANIFEST_DIGEST_A"
check "B rule text appears in the regenerated rule" \
  file_has ".ai-rules-generated/rules/12-human-copyable-outputs.md" "(snapshot B rule text)"
check "B route text appears in the regenerated route" \
  file_has ".ai-rules-generated/routes/shared-local-edit-only.md" "(snapshot B route text)"
check "A rule text is gone from the regenerated rule" \
  file_lacks ".ai-rules-generated/rules/12-human-copyable-outputs.md" "$RULE_OLD"
check "A route text is gone from the regenerated route" \
  file_lacks ".ai-rules-generated/routes/shared-local-edit-only.md" "$ROUTE_OLD"
check "regeneration changed only generated paths" \
  test -z "$(git -C "$CONSUMER" status --porcelain | grep -v -e ' \.ai-rules-generated/' || true)"

gen_op 0 ro "generate --check is clean after regeneration" generate --check
gen_op 0 rw "second generate" generate
check "second generate reports everything unchanged" out_has "created 0, updated 0, removed 0"
survives "after the second generate"

# ------------------------------------------------- 7b. a release that changes only .version
echo "== Version-only release $TAG_C"
commit_all "fixture: commit the regenerated files"
stamp_version "$TAG_C"
git -C "$SRC" add -A
git -C "$SRC" commit -q -m "snapshot C (version only)"
git -C "$SRC" tag "$TAG_C"
check "$TAG_C differs from $TAG_B in .version alone" \
  test "$(git -C "$SRC" diff --name-only "$TAG_B" "$TAG_C")" = ".version"
export AI_RULES_LATEST_TAG="$TAG_C"
expect_rc 0 "install.sh pulls $TAG_C" ./.ai-rules/install.sh
check "update to $TAG_C prints the check-first hint" out_has "$HINT_LEAD (ai-rules.yaml)."
check "update to $TAG_C shows the complete generate --check command line" out_line "$HINT_CMD_RE"
check "update to $TAG_C no longer advises unconditional regeneration" out_lacks "$OLD_HINT"
check ".ai-rules/.version reports $TAG_C" grep -qx "tag=$TAG_C" "$CONSUMER/.ai-rules/.version"
check "the $TAG_C pull left the consumer clean" test -z "$(git -C "$CONSUMER" status --porcelain)"
gen_op 0 ro "version-only release: generate --check" generate --check
check "version-only check prints the ok line" \
  out_has "ok: generated files, managed blocks, links and manifest match the config"
check "version-only check names both releases" \
  out_has "the manifest was rendered by release $TAG_B and the installed package is $TAG_C; nothing else differs"
gen_op 0 ro "version-only release: generate --dry-run" generate --dry-run
check "version-only dry run reports no changes" out_has "no changes"
gen_op 0 ro "version-only release: generate writes nothing" generate
check "version-only generate reports everything unchanged" out_has "created 0, updated 0, removed 0"
check "version-only generate leaves no diff" test -z "$(git -C "$CONSUMER" status --porcelain)"
check "manifest still reports $TAG_B" test "$(manifest_field "$CONSUMER/$MANIFEST" version)" = "$TAG_B"
gen_op 0 ro "version-only release: generate --check again" generate --check
check "repeated check keeps the note" out_has "installed package is $TAG_C"
survives "after the version-only release"

# --------------------------------------------------------- 8. commit accounting
echo "== Commit accounting"
subtree_commits=0
other_unaccounted=0
test_commits=0
generator_commits=0
while IFS= read -r c; do
  subject="$(git -C "$CONSUMER" log -1 --format=%s "$c")"
  nparents="$(git -C "$CONSUMER" log -1 --format=%p "$c" | wc -w | tr -d ' ')"
  # Only whether the list is empty matters. The whole list is captured: piping
  # it through 'head -1' ends git with SIGPIPE on a large subtree, which
  # pipefail turns into a failure.
  touched=""
  if [[ "$nparents" -eq 0 ]]; then
    touched="$(git -C "$CONSUMER" diff-tree -r --root --name-only --no-commit-id "$c" -- .ai-rules)"
  else
    touched="$(git -C "$CONSUMER" diff-tree -r --name-only --no-commit-id "$c^1" "$c" -- .ai-rules)"
  fi
  body="$(git -C "$CONSUMER" log -1 --format=%B "$c")"
  if [[ "$body" == *"git-subtree-dir: .ai-rules"* ]]; then
    : # a squash commit written by git subtree itself
  elif [[ "$nparents" -eq 2 && "$(git -C "$CONSUMER" log -1 --format=%B "$c^2")" == *"git-subtree-dir: .ai-rules"* ]]; then
    subtree_commits=$((subtree_commits + 1))
  elif [[ "$subject" == fixture:* ]]; then
    test_commits=$((test_commits + 1))
    if [[ -n "$touched" ]]; then other_unaccounted=$((other_unaccounted + 1)); fi
  else
    generator_commits=$((generator_commits + 1))
  fi
done < <(git -C "$CONSUMER" rev-list HEAD)
check "exactly three subtree commits (add, two pulls) touch .ai-rules" test "$subtree_commits" -eq 3
check "no fixture commit touches .ai-rules" test "$other_unaccounted" -eq 0
check "every other commit is a fixture commit (the generator made none)" test "$generator_commits" -eq 0

# ----------------------------------------------------------------- 9. no network
if [[ ! -e "$GUARD_FIRED" ]]; then
  ok "no network: curl and wget were never invoked"
else
  bad "no network: the guard fired"
  sed 's/^/    | /' "$GUARD_FIRED"
fi

# ------------------------------------------------------------------- summary
COMMITS="$(git -C "$CONSUMER" rev-list --count HEAD)"
ELAPSED=$(($(date +%s) - START_TIME))
echo
echo "== Summary"
printf '  snapshots:             %s -> %s -> %s (origin %s)\n' "$TAG_A" "$TAG_B" "$TAG_C" "$ORIGIN"
printf '  consumer commits:      %s (3 subtree merges, rest fixtures and squashes)\n' "$COMMITS"
printf '  regeneration:          %s\n' "${REGEN_SUMMARY:-unknown}"
printf '  paths changed in tree: %s\n' "$REGEN_FILES"
printf '  assertions:            %s passed, %s failed\n' "$PASS" "$FAIL"
printf '  elapsed:               %ss\n' "$ELAPSED"

if [[ "$FAIL" -ne 0 ]]; then
  echo "install-test FAILED" >&2
  exit 1
fi
echo "install-test passed"
