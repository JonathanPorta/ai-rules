# Workflow Overview

**Humans approve policy, automation enforces policy, and independent reviewers review implementation.**

Use the user's instructions and approved requirements as the contract.
Ask for decisions that change policy or scope, create or expand an exception,
extend its duration or request an override. Bring the specific tradeoff to
the human. Continue work that does not depend on the decision.

Routine work under that contract uses the existing checks and review. Honor
explicit holds, required approvals and [publication boundaries](09-git-and-publication-boundaries.md).

## Scope Check

Before starting, determine the scope of the work:

- **Multi-feature project** (new product, major initiative, multiple workstreams):
  Start with [00-project-planning.md](00-project-planning.md) to create a phased
  project plan BEFORE generating any PRDs.
- **Single feature** (one feature, bug fix, improvement): Proceed directly to
  Phase 1 below.

Use the simplest plan that covers the work. A task, issue or recorded request
that already defines the outcome and acceptance criteria starts at task
decomposition (Phase 2) unless the applicable workflow requires a PRD. Reuse
existing artifacts.

## Phases

### Phase 1: PRD (Human + AI)

1. Human provides a feature request, bug report, or improvement idea (any level of detail).
2. AI explores the codebase and produces a **Codebase Analysis** (see [02-prd.md](02-prd.md)).
3. Resolve questions from the code and existing decisions. Ask the human only
   when a material choice remains open.
4. AI generates the PRD following [02-prd.md](02-prd.md), using the requested
   outcomes as acceptance criteria. Get approval for new or changed outcomes.
5. PRD is saved to `tasks/prd-<feature-name>.md`.

### Phase 2: Task Decomposition

1. AI generates parent tasks from the approved requirements.
2. Check that tasks cover the criteria and stay in scope.
3. AI generates sub-tasks with validation criteria per [03-task-generation.md](03-task-generation.md).
4. AI identifies relevant files by READING THE CODEBASE (not guessing).
5. Task list is saved to `tasks/tasks-<feature-name>.md`.

### Phase 3: Validation-First Implementation (AI, per task)

For EACH task:

1. AI writes validation steps BEFORE implementation per [04-validation-first.md](04-validation-first.md).
2. AI records the validation review mode in session state (`required` or `auto-proceed`) if it is not already present.
3. AI completes the per-task preflight ledger defined in [04-validation-first.md](04-validation-first.md) BEFORE touching implementation files.
4. Default to `auto-proceed`. Pause for plan review only when explicitly
   required by the user or applicable policy.
5. AI implements the task per [05-task-execution.md](05-task-execution.md).
6. AI executes validation steps and reports results.
7. On pass: update session state, create the per-parent-task commit, check off the parent task, and proceed to the next.
8. On failure, keep the task open, diagnose, repair and rerun the checks.

**Session state:** The AI maintains a session state file throughout this phase
(see [06-session-state.md](06-session-state.md)). This file persists decisions,
codebase learnings, and current position so that context loss does not require
re-exploration. Updated after each parent task and after any human decision.

**Reconciliation audits:** After every two completed parent tasks, and again
before claiming feature completion, the AI runs a reconciliation audit comparing
implementation against the recorded requirements, task list, session state
and any applicable design or spec documents. Resolve blockers and major
discrepancies before advancing the phase. Independent tasks in the current
phase can continue under the sequence rule in [05-task-execution.md](05-task-execution.md).

### Phase 4: Feature Verification

1. Map each acceptance criterion to observable evidence.
2. Use the existing independent review of the implementation and evidence.
   The author cannot approve their own work. Missing review stays pending.
3. Correct unmet criteria and rerun the applicable checks and review.
4. Report completion once the criteria, checks and required reviews are
   satisfied. Do not add a separate owner sign-off for routine implementation.

## Handling review findings

Review findings do not automatically become product requirements. A review
comment alone cannot expand the agreed outcome, change policy or mandate a
particular solution.

- A finding that shows a defect or regression is fixed within scope and
  verified. That means a violated requirement, existing behavior, an applicable
  safeguard or a concrete risk, shown with evidence, including correctness,
  security, data-loss and authorization defects the request did not anticipate.
  The implementer may choose a simpler fix that meets the same obligation.
- A suggestion or scope expansion is a new capability, a broader guarantee, a
  preferred architecture or a hypothetical future use. Record it as a
  recommendation and defer or decline it with a brief reason in the existing
  review, without a repair round, unless an existing obligation requires it.
- For a disputed finding, reproduce it or inspect its evidence and explain the
  disagreement in the thread. Required checks, formal change requests,
  unresolved threads and holds stay in force.
- Ask the human only when a material decision about outcome, scope, policy or
  authority is actually needed.

Automate the enforcement of observable behavior. Independently review the
meaning of written policy.

## Decision guide

| Situation | Action |
|---|---|
| Approved work, including routine pin or fingerprint updates | Verify the change automatically and review the implementation independently. |
| A change to a verifier | Review the behavior against the approved rule. Escalate if the change alters the rule itself. |
| New policy, changed scope, new or broader exception, renewal or override | Obtain a human decision on the change. Keep existing limits in force meanwhile. |
| Failed or missing required check | Keep it blocking. Fix the cause or report the specific dependency. |
| Explicit hold or required external authorization | Honor the restriction until released by the appropriate authority. |

## Phase 3 Blocking Conditions

Phase 3 work MUST NOT begin for a task until all of the following are true:

- the validation plan exists,
- the preflight ledger is fully marked ready,
- the relevant Make targets or equivalent command surface have been identified,
- any material scope change has been approved per [05-task-execution.md](05-task-execution.md),
- and the current validation review mode is recorded in session state.

## File Organization

All artifacts are stored in a `tasks/` directory at the project root.

### Single Feature

```
tasks/
  prd-<feature-name>.md
  tasks-<feature-name>.md
  session-state-<feature-name>.md
```

### Multi-Feature Project

```
tasks/
  project-plan.md
  phase-1/
    prd-<feature-a>.md
    tasks-<feature-a>.md
    session-state-<feature-a>.md
    prd-<feature-b>.md
    tasks-<feature-b>.md
    session-state-<feature-b>.md
  phase-2/
    prd-<feature-c>.md
    tasks-<feature-c>.md
    session-state-<feature-c>.md
```

Use kebab-case for feature names. If the feature request is "Add user profile editing",
the files are `prd-user-profile-editing.md` and `tasks-user-profile-editing.md`.
