# Task Execution Rules

## Sequence

Execute tasks in order by default. After escalating a blocker, keep the
affected task open and its dependents blocked. Record the blocker and continue
only tasks that are explicitly independent and share no file changes with the
blocked work. Apply the same independence check before parallelizing tasks.

## Per-Task Checklist

For each task, follow this sequence:

1. Read the task description and its validation criteria.
2. Read the session state file (if resuming — see [06-session-state.md](06-session-state.md)).
3. Write the validation plan (per [04-validation-first.md](04-validation-first.md)).
4. Complete the task preflight ledger.
5. Proceed with the recorded plan unless an explicit review checkpoint applies.
6. Write failing tests (if applicable).
7. Implement the task.
8. Run all validation steps.
9. Report validation results in an inspectable artifact.
10. On any-fail: fix and re-validate. Do NOT mark complete.
11. On all-pass: update the session state file (current position, decisions, learnings).
12. Create the per-parent-task commit with a meaningful message referencing the task number.
13. Then mark the task `[x]` in the task file and proceed.

## Progress Tracking

### Real-time updates
Update the task markdown file as you complete each sub-task. Do not batch
checkbox updates. Mark each sub-task as you finish it.

### Stopping mid-feature
If you must stop before completing all tasks:

1. Update the session state file with a detailed "What's Next" section
   (see [06-session-state.md](06-session-state.md)).
2. Add a brief status block at the top of the task file:

```markdown
## Current Status
**Stopped after:** Task 2.3
**Reason:** [why you stopped]
**Session state:** session-state-<feature-name>.md has full context
```

### Resuming work
When picking up a feature after a break or context loss, read files in this
order:
1. `session-state-<feature>.md` — where you are, what you know
2. `tasks-<feature>.md` — what's done, what's left
3. The requirements cited in the task list (PRD, issue or recorded request)
   and any applicable codebase analysis
4. Only then start reading implementation files

### Task file is source of truth
The task markdown file is the canonical record of progress. The session state
file is the canonical record of context. Keep both accurate.

## Scope Discipline

### No silent additions
Record implementation steps discovered during the work and map them to the
approved criteria. Continue within scope. List unrelated improvements as
follow-up work.

### Scope drift notice required
If a proposed command, route, schema, dependency or other change would alter
the approved scope, behavior or acceptance criteria, get a human decision
before making that change. The addition of a task or file alone does not
require approval.

Use this format:

> "Scope drift notice:
> - Discovered change: [what changed]
> - Why it is needed: [reason]
> - Affected acceptance criteria: [ACs or none]
> - Options:
>   A) Approve and proceed
>   B) Add/adjust tasks first
>   C) Revisit the requirements"

Minor refactors that do not change scope may proceed, but they should still be
noted in the task file or session state when they materially affect review.

### No silent removals
If a task turns out to be unnecessary, do not delete it. Mark it as skipped
with a reason:

```markdown
- [~] 3.0 Add database migration            <- SKIPPED
  - **Reason:** Schema already supports the new fields (verified in
    `src/db/schema.ts:45`). No migration needed.
```

### No criteria changes
Never modify acceptance criteria without human approval. If you believe an AC
is wrong, incomplete, or impossible, raise it:

> "AC-2 specifies a 50ms response time, but the current architecture requires
> two sequential database queries that average 80ms combined. Options:
> A) Optimize with a single joined query
> B) Add caching
> C) Revise the AC to 150ms
> Which approach do you prefer?"

## Error Handling

### Fix and re-validate
When a validation step fails:
1. Diagnose the root cause.
2. Fix the issue.
3. Re-run ALL validation steps for that task (not just the one that failed).
4. Report the complete results table.

### Three-strike escalation
After three failed attempts, pause the failed approach and seek independent
diagnosis per [04-validation-first.md](04-validation-first.md). Keep the
affected task open. Do not repeat the same fix or relax the check.

### Regression checking
After completing each task, run that task's own validation and the tests of
the files it touched. Do not run the whole suite after every task.

```
[project test command for the touched files]
```

Treat new test failures as validation failures for the current task. Fix them
and rerun validation before completing that task or starting dependent work.
After escalation, only independent work may continue under the sequence rule
above. Unresolved failures still block integration.

After a failure, rerun the failing steps first, then run the full suite once.
Reuse a passing full-suite run for the same tree (the same commit or an
identical tree). See [13-phase-gate-audits.md](13-phase-gate-audits.md).

## Code Quality

### Read before write
Before modifying any file, read it first. Understand the existing patterns,
naming conventions, and structure. Match them.

### Follow existing patterns
Do not introduce new architectural patterns, libraries, or conventions unless
the task explicitly calls for it. When in doubt, match what is already there.

### No test infrastructure? Flag it.
Document missing tools and the available validation options as described in
[04-validation-first.md](04-validation-first.md).

## Completion

When all tasks are checked off:

### 1. Run full project checks
Execute the project's complete validation suite using the repository's canonical
command surface when it exists (see [07-command-surface.md](07-command-surface.md)).
Run the full test suite once, on the tree you submit for review. Run it locally
only where required CI will not run the full test suite on that same tree.
Otherwise cite the passing CI run on that tree as the evidence. A CI job that
did not run the full test suite is not that evidence. The other checks below
stay separate. Push one head per fix round.
- Full test suite (once, as above)
- Linter
- Type checker (if applicable)
- Build (if applicable)

### 2. Present the acceptance criteria verification table

```markdown
## Acceptance Criteria Verification

| AC   | Criterion                            | Evidence                              | Status |
|------|--------------------------------------|---------------------------------------|--------|
| AC-1 | Users can edit their profile         | Tests pass, manual verification done  | MET    |
| AC-2 | Invalid input returns 422            | 4 test cases covering edge cases      | MET    |
| AC-3 | Changes persist across page reloads  | Integration test confirms DB write    | MET    |
```

### 3. Verify completion

Before declaring the feature complete, confirm that the work matches the
acceptance criteria, what was actually verified and how, that nothing listed
as done is not done, and that any decision or scope change is recorded. See
[13-phase-gate-audits.md](13-phase-gate-audits.md). Fix anything that blocks
completion. Log minor findings as follow-up work.

### 4. List any discovered issues or follow-up work

```markdown
## Follow-Up Items
- [ ] Performance: Profile page loads in 400ms, could be optimized with caching
- [ ] Tech debt: `src/api/users.ts` is now 350 lines, consider splitting
- [ ] Enhancement: Bulk profile updates not supported (was a non-goal)
```

### 5. Verify completion independently

Use the existing independent review to check the implementation against
the criteria and evidence. Address findings and verify required checks on
the current revision. Report any pending review, failing check or active
hold. No additional human sign-off is needed unless explicitly required.

A parent task should not be treated as complete until:
- the validation results table exists,
- evidence bullets or notes exist for the implemented checks,
- the session state has been updated,
- and the corresponding commit has been created.

## Commit Conventions

Create one commit per completed parent task (not each sub-task). The commit is
part of completing the parent task, not a follow-up step after completion.
Reference the task number in the commit message:

```
feat: implement profile update API (task 2.0)
```

Follow the project's existing commit conventions if they exist. If none exist,
use conventional commits (feat, fix, chore, refactor, test, docs).
