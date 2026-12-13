#!/usr/bin/env bash
# Static semantic contract for the ai-rules workflow policy.
#
# Policy (owner decision, PR #58): proceed on clear instructions, agreed
# acceptance criteria, evidence and independent review; ask the human for
# material new or changed outcomes, policy changes, new or broader exceptions,
# extensions and overrides. Explicit checkpoints, failed checks, holds,
# independent review and publication/deployment limits are kept.
#
# The check decides: listed statements are present; no listed superseded phrase
# appears; no sentence pairs a waiting term with an approval term unless it is
# on the exact-sentence ALLOW list; no unlisted instruction file exists under
# the root. It cannot see a stop written with none of those terms; only review
# of the diff catches that.
#
# Usage:
#   check-workflow-policy.sh [--root DIR]   check the policy text under DIR
#   check-workflow-policy.sh --self-test    prove the check is not vacuous
#
# Row kinds in ROWS (fields: KIND|FILE|PHRASE; PHRASE contains no pipe):
#   P  policy: proceeds on evidence/review without routine confirmation
#   B  boundary: a preserved checkpoint, stop, hold, review or human decision
#   R  routing: criteria-complete requests start at task decomposition
#   N  negative: a restored routine approval stop (FILE may be * for all files)
# Phrases are matched as fixed strings after markdown emphasis and line
# wrapping are normalized. Rows must stay grouped by file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SELF="$REPO_ROOT/scripts/check-workflow-policy.sh"
BASE_REF="${AI_RULES_POLICY_BASE:-7bd8c22}"

# Every instruction entry point that states the workflow policy. A new rule,
# agent, template, skill or guide must be added here (or to EXEMPT) on purpose.
ENTRY_POINTS=(
  AGENTS.md
  README.md
  docs/how-to-use.md
  docs/overview.md
  rules/00-project-planning.md
  rules/01-workflow-overview.md
  rules/02-prd.md
  rules/03-task-generation.md
  rules/04-validation-first.md
  rules/05-task-execution.md
  rules/06-session-state.md
  rules/09-git-and-publication-boundaries.md
  rules/13-phase-gate-audits.md
  agents/implementer.md
  agents/planner.md
  agents/reviewer.md
  agents/validator.md
  .github/agents/implementer-cloud.agent.md
  skills/prd-authoring/SKILL.md
  skills/prd-authoring/references/acceptance-criteria.md
  skills/prd-authoring/references/codebase-analysis.md
  templates/prd.md
  templates/session-state.md
  templates/tasks.md
)

# Discovered but deliberately outside the policy statement; still scanned for
# restored approval stops.
EXEMPT=(
  docs/rule-loading-order.md
  rules/07-command-surface.md
  rules/08-tdd-enforcement.md
  rules/10-branch-pr-commit-conventions.md
  rules/11-styleguide-overlays.md
  rules/12-human-copyable-outputs.md
  agents/python-sec31.md
  templates/project-plan.md
)

read -r -d '' ROWS <<'EOF' || true
N|*|← GATE
N|*|&larr; GATE
N|*|Wait for approval
N|*|Respond with 'Go'
N|*|Wait for human sign-off
N|*|Wait for guidance
P|AGENTS.md|Use the existing decision for work within its scope
B|AGENTS.md|Ask about unresolved outcomes, policy changes, new or broader exceptions, extensions and overrides
B|AGENTS.md|Honor explicit checkpoints
B|AGENTS.md|explicit holds
B|AGENTS.md|publication and deployment boundaries
B|AGENTS.md|Keep a failed check blocking
B|AGENTS.md|a separate reviewer assesses the implementation
R|AGENTS.md|already defines the outcome and acceptance criteria starts at task decomposition (Phase 2) unless the applicable workflow requires a PRD
N|AGENTS.md|The human reviews this analysis BEFORE you propose solutions
N|AGENTS.md|Every feature has human-approved acceptance criteria before any code is written
N|AGENTS.md|Human owns acceptance, AI owns validation
P|README.md|Reuse decisions that already cover the requested outcome
B|README.md|Use the existing independent review
B|README.md|Use required for a checkpoint the user or applicable policy explicitly calls for
B|README.md|Ask before changing the outcome
B|README.md|Reopen a human decision only if the scope, intended outcome or policy needs to change
R|README.md|already defines the outcome and acceptance criteria starts at task decomposition (Phase 2) unless the applicable workflow requires a PRD
N|README.md|AI must document its understanding and get human confirmation
N|README.md|Human-approved acceptance criteria before any code is written
N|README.md|Human gates at critical decision points
N|README.md|Decomposes approved PRDs into tasks
P|docs/how-to-use.md|Derive missing artifacts from the approved assignment
B|docs/how-to-use.md|pause only the work that depends on them
B|docs/how-to-use.md|Keep the draft pending until independent review confirms the evidence
B|docs/how-to-use.md|A separate human checkpoint applies only when explicitly required
R|docs/how-to-use.md|already defines the outcome and acceptance criteria starts at task decomposition (Phase 2) unless the applicable workflow requires a PRD
N|docs/how-to-use.md|rather than inventing approval
N|docs/how-to-use.md|Generate a PRD with clear acceptance criteria
B|docs/overview.md|Humans approve policy, automation enforces policy, and independent reviewers review implementation
B|docs/overview.md|independent review of the implementation and its evidence
B|docs/overview.md|human decisions on scope changes, exceptions and overrides
N|docs/overview.md|human gates at critical decisions
P|rules/00-project-planning.md|Record the plan and proceed within the authorized scope
B|rules/00-project-planning.md|Respect any explicit checkpoint
B|rules/00-project-planning.md|Ask before changing the objectives or commitments
B|rules/00-project-planning.md|Proceed when the checks pass and all required reviews and holds are resolved
B|rules/00-project-planning.md|Take changes to scope, priorities or exit criteria to the human
N|rules/00-project-planning.md|Modify anything before I propose phases
N|rules/00-project-planning.md|Respond with changes or 'Go' to proceed
N|rules/00-project-planning.md|Get acceptance criteria approved for each PRD
N|rules/00-project-planning.md|Human reviews and decides
N|rules/00-project-planning.md|Human confirms project completion or identifies remaining work
P|rules/01-workflow-overview.md|Routine work under that contract uses the existing checks and review
P|rules/01-workflow-overview.md|Do not add a separate owner sign-off for routine implementation
B|rules/01-workflow-overview.md|Humans approve policy, automation enforces policy, and independent reviewers review implementation
B|rules/01-workflow-overview.md|Ask for decisions that change policy or scope, create or expand an exception, extend its duration or request an override
B|rules/01-workflow-overview.md|Honor explicit holds, required approvals and [publication boundaries]
B|rules/01-workflow-overview.md|Pause for plan review only when explicitly required by the user or applicable policy
B|rules/01-workflow-overview.md|keep the task open, diagnose, repair and rerun the checks
B|rules/01-workflow-overview.md|Keep it blocking. Fix the cause or report the specific dependency
B|rules/01-workflow-overview.md|The author cannot approve their own work. Missing review stays pending
R|rules/01-workflow-overview.md|already defines the outcome and acceptance criteria starts at task decomposition (Phase 2) unless the applicable workflow requires a PRD
N|rules/01-workflow-overview.md|Human reviews the codebase analysis for misunderstandings
N|rules/01-workflow-overview.md|Human reviews and approves acceptance criteria
N|rules/01-workflow-overview.md|Human confirms parent tasks align with intent
N|rules/01-workflow-overview.md|AI presents validation steps to the human unless
N|rules/01-workflow-overview.md|Human verifies each acceptance criterion is met
N|rules/01-workflow-overview.md|Phase 4: Feature Verification (Human)
N|rules/01-workflow-overview.md|Gate Summary
N|rules/01-workflow-overview.md|Every feature follows this sequence. No steps are optional.
P|rules/02-prd.md|Verify the analysis against the code
B|rules/02-prd.md|Ask only the questions that remain material to scope or acceptance
B|rules/02-prd.md|Seek a decision before adding or changing requirements
B|rules/02-prd.md|When asked only for a PRD, deliver that document and stop there
N|rules/02-prd.md|Wait for the human to confirm the analysis is accurate
N|rules/02-prd.md|Are there any misunderstandings or areas I missed before I proceed
N|rules/02-prd.md|Do not proceed to task generation until the human explicitly approves
N|rules/02-prd.md|Do these acceptance criteria fully capture what 'done' means
P|rules/03-task-generation.md|Continue to sub-tasks unless the breakdown reveals a missing decision or the user requested a checkpoint
R|rules/03-task-generation.md|A PRD, assigned issue or explicit request with clear acceptance criteria
N|rules/03-task-generation.md|Wait for confirmation before proceeding
N|rules/03-task-generation.md|An approved PRD with finalized acceptance criteria
P|rules/04-validation-first.md|Default to Validation Review Mode: auto-proceed
B|rules/04-validation-first.md|Use required when the human or an applicable policy specifically requires plan review
B|rules/04-validation-first.md|Keep the task open. An acknowledgment alone cannot satisfy a check
B|rules/04-validation-first.md|Take unresolved policy, scope or authorization decisions to the human
B|rules/04-validation-first.md|Keep affected work blocked
N|rules/04-validation-first.md|The default is to present and wait
N|rules/04-validation-first.md|Do not mark the task complete until the human acknowledges the unverifiable step
P|rules/05-task-execution.md|Proceed with the recorded plan unless an explicit review checkpoint applies
P|rules/05-task-execution.md|No additional human sign-off is needed unless explicitly required
B|rules/05-task-execution.md|get a human decision before making that change
B|rules/05-task-execution.md|Never modify acceptance criteria without human approval
B|rules/05-task-execution.md|Use the existing independent review to check the implementation against the criteria
B|rules/05-task-execution.md|Report any pending review, failing check or active hold
B|rules/05-task-execution.md|Unresolved failures still block integration
N|rules/05-task-execution.md|Present the validation plan unless session state explicitly records
N|rules/05-task-execution.md|Features are not complete until the human confirms
N|rules/05-task-execution.md|Please review and confirm, or identify any criteria that need additional work
P|rules/06-session-state.md|A missing field does not create a new approval step
B|rules/06-session-state.md|For required, record who requested review or which policy mandates it
B|rules/06-session-state.md|Keep explicit holds in force
B|rules/06-session-state.md|Retain the history of human decisions
N|rules/06-session-state.md|When a feature passes final verification and the human signs off
P|rules/09-git-and-publication-boundaries.md|Use existing checks and independent review for routine implementation
B|rules/09-git-and-publication-boundaries.md|A new or expanded exception, extension, change in policy or proposed override requires a human decision
B|rules/09-git-and-publication-boundaries.md|Keep failed checks and explicit holds blocking
B|rules/09-git-and-publication-boundaries.md|Permission to publish still comes from the authorization contract or a trusted workflow below
B|rules/09-git-and-publication-boundaries.md|Neither permission replaces independent review or any required repository protection
B|rules/09-git-and-publication-boundaries.md|Without human or trusted-automation authority, the agent must not use any
P|rules/13-phase-gate-audits.md|The audit itself adds no owner approval step
B|rules/13-phase-gate-audits.md|passing required checks
B|rules/13-phase-gate-audits.md|the independent review applicable at this stage
B|rules/13-phase-gate-audits.md|Preserve explicit holds
P|agents/implementer.md|Proceed unless the user or applicable policy requires a checkpoint here
B|agents/implementer.md|Honor explicit review checkpoints
B|agents/implementer.md|Ask for a decision if the breakdown would change scope
B|agents/implementer.md|Keep affected work blocked and proceed only with independent tasks
B|agents/implementer.md|Keep failures blocking
B|agents/implementer.md|Use the existing independent review for the implementation and evidence
B|agents/implementer.md|Honor any separate publication limits
R|agents/implementer.md|already defines the outcome and acceptance criteria starts at task decomposition (Phase 2) unless the applicable workflow requires a PRD
N|agents/implementer.md|Please review the breakdown and AC mapping. Respond with 'Go'
N|agents/implementer.md|Present the validation plan to the human
N|agents/implementer.md|Wait for human sign-off
N|agents/implementer.md|You never start coding without an approved PRD and task list
P|agents/planner.md|Record the analysis with the proposed plan
B|agents/planner.md|Honor any explicit checkpoint
B|agents/planner.md|Ask only about unresolved choices that materially affect scope, policy, or acceptance
B|agents/planner.md|Flag any proposed changes for a human decision before dependent work starts
B|agents/planner.md|You do not skip explicit checkpoints or decide new acceptance requirements
R|agents/planner.md|already defines the outcome and acceptance criteria starts at task decomposition (Phase 2) unless the applicable workflow requires a PRD
N|agents/planner.md|Do not skip this gate
N|agents/planner.md|Do these acceptance criteria fully capture what 'done' means
N|agents/planner.md|Do not hand off to implementation until the human explicitly approves
N|agents/planner.md|You do not skip human gates
P|agents/reviewer.md|A routine implementation within approved scope requires no extra owner sign-off
B|agents/reviewer.md|Humans approve policy, automation enforces policy, and independent reviewers review implementation
B|agents/reviewer.md|Review the actual change and independently reproduce its evidence
B|agents/reviewer.md|Flag a new or broader exception, extended expiry, override, or policy change for a human decision
B|agents/reviewer.md|Preserve existing checks, explicit holds, and publication restrictions
P|agents/validator.md|Record the plan and proceed unless the user or applicable policy requires a checkpoint here
B|agents/validator.md|Record the step as blocked, explain why, and identify the evidence needed
B|agents/validator.md|pause retries and request independent diagnosis
B|agents/validator.md|Ask the human if the fix requires a change to policy, scope, acceptance criteria, or authority
N|agents/validator.md|Present the plan to the human (unless auto-proceed is enabled
N|agents/validator.md|Human verification required for this step
P|.github/agents/implementer-cloud.agent.md|Use Validation Review Mode: auto-proceed by default
B|.github/agents/implementer-cloud.agent.md|At a checkpoint required by the user or policy, record the decision needed in the draft and pause affected work
B|.github/agents/implementer-cloud.agent.md|Do not invent missing product decisions
B|.github/agents/implementer-cloud.agent.md|pause dependent work until the human resolves them
B|.github/agents/implementer-cloud.agent.md|Self-checks cannot satisfy independent review
B|.github/agents/implementer-cloud.agent.md|Never merge it or perform later publication actions
B|.github/agents/implementer-cloud.agent.md|Never hide a failed or unavailable check
N|.github/agents/implementer-cloud.agent.md|final human gate
N|.github/agents/implementer-cloud.agent.md|human acceptance gate
N|.github/agents/implementer-cloud.agent.md|Human owns acceptance and publication
N|.github/agents/implementer-cloud.agent.md|has no approved PRD and task list
P|skills/prd-authoring/SKILL.md|Analysis and the PRD may be delivered together
B|skills/prd-authoring/SKILL.md|Keep proposed scope or acceptance changes separate from approved requirements until the human decides them
B|skills/prd-authoring/SKILL.md|honoring any explicit checkpoints
N|skills/prd-authoring/SKILL.md|Wait for the human to confirm it before continuing
N|skills/prd-authoring/SKILL.md|Wait for human approval
N|skills/prd-authoring/SKILL.md|Hard gates
B|skills/prd-authoring/references/acceptance-criteria.md|Return proposed changes to agreed acceptance criteria to the human for a decision
N|skills/prd-authoring/references/acceptance-criteria.md|requires returning to the PRD gate
P|skills/prd-authoring/references/codebase-analysis.md|Document these alongside the PRD unless an earlier checkpoint was requested
B|skills/prd-authoring/references/codebase-analysis.md|Ask about unresolved product choices before building on them
N|skills/prd-authoring/references/codebase-analysis.md|This is the highest-leverage gate in the workflow
N|skills/prd-authoring/references/codebase-analysis.md|ask the human to confirm before continuing
P|templates/prd.md|Record the evidence and any decision that could change the requested outcome
B|templates/prd.md|Distinguish routine choices from unresolved policy, scope or acceptance decisions
N|templates/prd.md|Must be reviewed and confirmed by the human
N|templates/prd.md|need human confirmation
P|templates/session-state.md|auto-proceed (default)
B|templates/session-state.md|required (cite the checkpoint)
R|templates/tasks.md|Based on <PRD link, issue link or recorded request with its acceptance criteria>
N|templates/tasks.md|Generated from [PRD
EOF

# Generic stop rule. After markdown normalization every file is split into
# sentences (list items, table rows, headings and code lines are separate;
# wrapped lines are joined; terminal punctuation is dropped). A sentence that
# contains both a waiting term (wait, pause, stop, until, before, only after,
# do not proceed/continue/start/begin, ...) and an approval term (approv*,
# confirm*, sign-off, acknowledg*, permission, go-ahead, consent, human review,
# ask the human/user/owner) fails unless FILE and exact sentence are listed in
# ALLOW. Allowed sentences state kept boundaries or use "approved" only as an
# adjective.
read -r -d '' FLAG_AWK <<'EOF' || true
function flush(   n, a, i, s, l) {
  if (cur == "") return
  n = split(cur, a, /[.?!]+ +/)
  for (i = 1; i <= n; i++) {
    s = a[i]; gsub(/ +/, " ", s); sub(/[.?!]+$/, "", s); gsub(/^ +| +$/, "", s)
    if (s == "") continue
    l = tolower(s)
    if (match(l, WAIT) && match(l, APPR)) print s
  }
  cur = ""
}
BEGIN {
  WAIT = "(^|[^a-z])(wait|waits|waiting|pause|paused|stop|stops|until|before|only after|not until|blocked on|block on|do not (proceed|continue|start|begin)|must not proceed)([^a-z]|$)"
  APPR = "(approv|confirm|sign(s|ed)?[- ]?off|acknowledg|permission|go-ahead|consent|human review|ask the (human|user|owner))"
}
/^[ \t]*```/ { flush(); fence = !fence; next }
fence { cur = $0; flush(); next }
{ gsub(/`/, "") }
/^#/ { flush(); next }
/^[ \t]*$/ || /^[ \t]*([-*]|[0-9]+\.)[ \t]/ || /^[ \t]*\|/ { flush(); sub(/^[ \t]*([-*]|[0-9]+\.)[ \t]+/, ""); sub(/^[ \t#|]+/, "") }
{ gsub(/[ \t]+/, " "); if (cur == "") cur = $0; else cur = cur " " $0 }
END { flush() }
EOF

read -r -d '' ALLOW <<'EOF' || true
docs/how-to-use.md|Keep the draft pending until independent review confirms the evidence
rules/04-validation-first.md|Ask before adding infrastructure outside the approved scope
rules/05-task-execution.md|If a proposed command, route, schema, dependency or other change would alter the approved scope, behavior or acceptance criteria, get a human decision before making that change
rules/11-styleguide-overlays.md|If a referenced styleguide is missing and required: true, ask the human before producing style-sensitive prose
agents/implementer.md|Derive the task list from the approved scope before coding
.github/agents/implementer-cloud.agent.md|You follow the ai-rules framework while adapting its review gates to a run that cannot pause for conversational approval between steps
skills/prd-authoring/SKILL.md|Keep proposed scope or acceptance changes separate from approved requirements until the human decides them
EOF

# ---------------------------------------------------------------- helpers

FAILS=0
VERBOSE=1
tmp=""

norm() {
  sed -e 's/\*\*//g' -e 's/`//g' -e 's/^[[:space:]]*>[[:space:]]*//' "$1" |
    tr '\n' ' ' | tr -s ' '
}

flag_stdin() {
  sed -e 's/\*\*//g' -e 's/^[[:space:]]*>[[:space:]]*//' | awk "$FLAG_AWK"
}

report() {
  FAILS=$((FAILS + 1))
  if [[ "$VERBOSE" == 1 ]]; then
    echo "FAIL: $*" >&2
  fi
}

# NAMES[i] / TEXTS[i] hold each scanned file and its normalized text.
NAMES=()
TEXTS=()
FLAGS=()

load_tree() {
  local root="$1" f
  NAMES=()
  TEXTS=()
  FLAGS=()
  FAILS=0
  for f in "${ENTRY_POINTS[@]}" "${EXEMPT[@]}"; do
    if [[ -f "$root/$f" ]]; then
      NAMES+=("$f")
      TEXTS+=("$(norm "$root/$f")")
      FLAGS+=("$(flag_stdin < "$root/$f")")
    else
      case " ${EXEMPT[*]} " in
        *" $f "*) ;; # an exempt file may be absent
        *) report "entry point missing: $f" ;;
      esac
    fi
  done
}

discover_unlisted() {
  local root="$1" f found
  # Globs expand under the selected root, never the caller's directory.
  # Symlinked profiles (.github/agents/*.md) resolve to a listed file.
  found="$(cd "$root" && for f in AGENTS.md README.md docs/*.md rules/*.md \
    agents/*.md templates/*.md .github/agents/*.md skills/*/SKILL.md \
    skills/*/references/*.md; do
    if [[ -f "$f" && ! -L "$f" ]]; then echo "$f"; fi
  done)"
  while IFS= read -r f; do
    [[ -n "$f" ]] || continue
    case " ${ENTRY_POINTS[*]} ${EXEMPT[*]} " in
      *" $f "*) ;;
      *) report "unlisted instruction file $f: add it to ENTRY_POINTS (with rows) or EXEMPT" ;;
    esac
  done <<< "$found"
}

# Parsed rows (parallel arrays) and, per row, the index of its file in NAMES
# (-1 for a * row). Resolved once per tree so evaluation forks nothing.
RK=()
RF=()
RP=()
RI=()

parse_rows() {
  local kind file phrase i idx
  RK=()
  RF=()
  RP=()
  RI=()
  while IFS='|' read -r kind file phrase; do
    [[ -n "$kind" ]] || continue
    idx=-1
    if [[ "$file" != '*' ]]; then
      for ((i = 0; i < ${#NAMES[@]}; i++)); do
        if [[ "${NAMES[$i]}" == "$file" ]]; then
          idx="$i"
          break
        fi
      done
      [[ "$idx" -ge 0 ]] || report "$file: not loaded (row: $phrase)"
    fi
    RK+=("$kind")
    RF+=("$file")
    RP+=("$phrase")
    RI+=("$idx")
  done <<< "$ROWS"
}

AF=()
AS=()
parse_allow() {
  local file sentence
  AF=()
  AS=()
  while IFS='|' read -r file sentence; do
    [[ -n "$file" ]] || continue
    AF+=("$file")
    AS+=("$sentence")
  done <<< "$ALLOW"
}

# stop_rule INDEX: report flagged sentences of file INDEX not on the allowlist.
stop_rule() {
  local i="$1" s a ok
  while IFS= read -r s; do
    [[ -n "$s" ]] || continue
    ok=0
    for ((a = 0; a < ${#AF[@]}; a++)); do
      if [[ "${AF[$a]}" == "${NAMES[$i]}" && "${AS[$a]}" == "$s" ]]; then
        ok=1
        break
      fi
    done
    [[ "$ok" -eq 1 ]] || report "${NAMES[$i]}: waiting plus approval sentence not allowed: $s"
  done <<< "${FLAGS[$i]}"
}

# evaluate [FILE_INDEX]: apply the rows (only those touching FILE_INDEX when
# given) to TEXTS; failures are counted in FAILS.
evaluate() {
  local only="${1:-}" r i
  for ((r = 0; r < ${#RK[@]}; r++)); do
    if [[ "${RF[$r]}" == '*' ]]; then
      for ((i = 0; i < ${#NAMES[@]}; i++)); do
        [[ -z "$only" || "$only" == "$i" ]] || continue
        if [[ "${TEXTS[$i]}" == *"${RP[$r]}"* ]]; then
          report "${NAMES[$i]}: restored approval stop: ${RP[$r]}"
        fi
      done
      continue
    fi
    i="${RI[$r]}"
    [[ "$i" -ge 0 ]] || continue
    [[ -z "$only" || "$only" == "$i" ]] || continue
    if [[ "${RK[$r]}" == N ]]; then
      if [[ "${TEXTS[$i]}" == *"${RP[$r]}"* ]]; then
        report "${RF[$r]}: restored approval stop: ${RP[$r]}"
      fi
    elif [[ "${TEXTS[$i]}" != *"${RP[$r]}"* ]]; then
      report "${RF[$r]}: missing ${RK[$r]} statement: ${RP[$r]}"
    fi
  done
  for ((i = 0; i < ${#NAMES[@]}; i++)); do
    [[ -z "$only" || "$only" == "$i" ]] || continue
    stop_rule "$i"
  done
}

check_root() {
  local root="$1"
  load_tree "$root"
  discover_unlisted "$root"
  parse_rows
  parse_allow
  evaluate
}

# ---------------------------------------------------------------- self-test

self_test() {
  local base_out rc f n i r total kind file phrase saved miss=0
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT

  check_root "$REPO_ROOT"
  [[ "$FAILS" -eq 0 ]] || {
    echo "SELF-TEST FAIL: head files do not satisfy the contract" >&2
    return 1
  }
  total="${#NAMES[@]}"

  # (i) The base branch's files must fail the contract through the real CLI.
  git -C "$REPO_ROOT" rev-parse --verify --quiet "$BASE_REF^{commit}" >/dev/null || {
    echo "SELF-TEST FAIL: base ref $BASE_REF not available (fetch full history)" >&2
    return 1
  }
  for f in "${ENTRY_POINTS[@]}" "${EXEMPT[@]}"; do
    mkdir -p "$tmp/base/$(dirname "$f")"
    git -C "$REPO_ROOT" show "$BASE_REF:$f" > "$tmp/base/$f" 2>/dev/null ||
      : > "$tmp/base/$f"
  done
  rc=0
  base_out="$(bash "$SELF" --root "$tmp/base" 2>&1)" || rc=$?
  n="$(grep -c '^FAIL' <<< "$base_out" || true)"
  if [[ "$rc" -eq 0 || "$n" -eq 0 ]]; then
    echo "SELF-TEST FAIL (i): base files at $BASE_REF passed the contract" >&2
    return 1
  fi
  echo "(i) base $BASE_REF fails the contract: $n failures, exit $rc"

  # Every negative phrase must be real old text, or it proves nothing.
  while IFS='|' read -r kind file phrase; do
    [[ "$kind" == N ]] || continue
    if [[ "$file" == '*' ]]; then
      saved=0
      for f in "${ENTRY_POINTS[@]}" "${EXEMPT[@]}"; do
        [[ "$(norm "$tmp/base/$f")" == *"$phrase"* ]] && saved=1
      done
    else
      saved=0
      [[ "$(norm "$tmp/base/$file")" == *"$phrase"* ]] && saved=1
    fi
    if [[ "$saved" -eq 0 ]]; then
      echo "SELF-TEST FAIL: negative phrase not found in base text: $file: $phrase" >&2
      miss=1
    fi
  done <<< "$ROWS"
  [[ "$miss" -eq 0 ]] || return 1

  # (ii) Removing any one positive statement from head text must fail.
  n=0
  for ((r = 0; r < ${#RK[@]}; r++)); do
    [[ "${RK[$r]}" != N ]] || continue
    i="${RI[$r]}"
    saved="${TEXTS[$i]}"
    TEXTS[i]="${saved//"${RP[$r]}"/}"
    VERBOSE=0
    FAILS=0
    evaluate "$i"
    VERBOSE=1
    TEXTS[i]="$saved"
    if [[ "$FAILS" -eq 0 ]]; then
      echo "SELF-TEST FAIL (ii): removing '${RP[$r]}' from ${RF[$r]} went undetected" >&2
      miss=1
    fi
    n=$((n + 1))
  done
  [[ "$miss" -eq 0 ]] || return 1
  echo "(ii) removing any one of $n policy/boundary/routing statements fails the contract"

  # (iii) Restoring any one removed approval stop must fail.
  n=0
  for ((r = 0; r < ${#RK[@]}; r++)); do
    [[ "${RK[$r]}" == N ]] || continue
    for ((i = 0; i < total; i++)); do
      if [[ "${RF[$r]}" != '*' && "${RI[$r]}" != "$i" ]]; then
        continue
      fi
      saved="${TEXTS[$i]}"
      TEXTS[i]="$saved ${RP[$r]}"
      VERBOSE=0
      FAILS=0
      evaluate "$i"
      VERBOSE=1
      TEXTS[i]="$saved"
      if [[ "$FAILS" -eq 0 ]]; then
        echo "SELF-TEST FAIL (iii): restoring '${RP[$r]}' in ${NAMES[$i]} went undetected" >&2
        miss=1
      fi
      n=$((n + 1))
    done
  done
  [[ "$miss" -eq 0 ]] || return 1
  echo "(iii) restoring any one of $n removed approval stops fails the contract"

  # (iv)/(v) A plain restatement of a stop, in new wording, must be caught.
  # (iv) is the exact sentence from the re-review; the rest vary the wording.
  n=0
  for case_ in \
    "AGENTS.md|Before implementing any approved task, pause until the human explicitly approves the validation plan." \
    "rules/05-task-execution.md|Do not continue to the next task until the owner signs off on the parent task." \
    "agents/validator.md|Hold implementation until the reviewer gives a go-ahead on the test plan." \
    "README.md|Wait for the human to confirm the phase before starting the next one." \
    "templates/tasks.md|Work must not proceed without the user's consent on this breakdown." \
    "docs/overview.md|Only after a human review of the analysis may the PRD be written." \
    ".github/agents/implementer-cloud.agent.md|Stop and ask the human for permission before editing files."; do
    file="${case_%%|*}"
    phrase="${case_#*|}"
    for ((i = 0; i < total; i++)); do
      [[ "${NAMES[$i]}" == "$file" ]] || continue
      saved="${FLAGS[$i]}"
      FLAGS[i]="$saved"$'\n'"$(printf '%s\n' "$phrase" | flag_stdin)"
      VERBOSE=0
      FAILS=0
      evaluate "$i"
      VERBOSE=1
      FLAGS[i]="$saved"
      if [[ "$FAILS" -eq 0 ]]; then
        echo "SELF-TEST FAIL (iv/v): '$phrase' appended to $file went undetected" >&2
        miss=1
      fi
      n=$((n + 1))
    done
  done
  [[ "$miss" -eq 0 && "$n" -eq 7 ]] || return 1
  echo "(iv)/(v) $n restated waiting-plus-approval sentences, including the re-review sentence, fail the contract"

  # (vi) Discovery runs under --root, from the repository and from inside it.
  mkdir -p "$tmp/tree/rules"
  printf 'Wait for approval before implementation.\n' > "$tmp/tree/rules/14-new-policy.md"
  for f in "$REPO_ROOT" "$tmp/tree"; do
    rc=0
    base_out="$(cd "$f" && bash "$SELF" --root "$tmp/tree" 2>&1)" || rc=$?
    if [[ "$rc" -eq 0 ]] || ! grep -qF 'unlisted instruction file rules/14-new-policy.md' <<< "$base_out"; then
      echo "SELF-TEST FAIL (vi): unlisted file not found with --root when run from $f" >&2
      return 1
    fi
  done
  echo "(vi) an unlisted rules/14-new-policy.md under --root is found from both directories"

  # (vii) Every allowlisted sentence must still be a flagged sentence on head.
  for ((r = 0; r < ${#AF[@]}; r++)); do
    miss=1
    for ((i = 0; i < total; i++)); do
      if [[ "${NAMES[$i]}" == "${AF[$r]}" && $'\n'"${FLAGS[$i]}"$'\n' == *$'\n'"${AS[$r]}"$'\n'* ]]; then
        miss=0
      fi
    done
    if [[ "$miss" -eq 1 ]]; then
      echo "SELF-TEST FAIL (vii): stale allowlist entry: ${AF[$r]}: ${AS[$r]}" >&2
      return 1
    fi
  done
  echo "(vii) all ${#AF[@]} allowlisted sentences occur on head"

  echo "Workflow policy contract self-test: PASS"
}

# ---------------------------------------------------------------- main

ROOT="$REPO_ROOT"
MODE=check
while [[ $# -gt 0 ]]; do
  case "$1" in
    --root) ROOT="${2:?--root needs a directory}"; shift 2 ;;
    --self-test) MODE=self-test; shift ;;
    -h | --help) sed -n '2,30p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ "$MODE" == self-test ]]; then
  self_test
  exit $?
fi

ROOT="$(cd "$ROOT" && pwd)"
check_root "$ROOT"
if [[ "$FAILS" -ne 0 ]]; then
  echo "Workflow policy contract: FAIL ($FAILS)" >&2
  exit 1
fi
echo "Workflow policy contract: PASS (${#ENTRY_POINTS[@]} entry points)"
