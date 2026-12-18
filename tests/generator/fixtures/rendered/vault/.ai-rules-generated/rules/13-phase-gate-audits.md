# Phase-Gate Audits

Verification happens at three points that already exist:

1. When a task is marked done, as set out in
   [05-task-execution.md](05-task-execution.md).
2. When a feature is claimed complete, as set out in the Completion section of
   [05-task-execution.md](05-task-execution.md).
3. When leaving a genuine documented phase. If the work has no formal phases,
   there is no phase exit.

## What to confirm

At each of those points, confirm:

- The work matches the acceptance criteria.
- What was actually verified, and how.
- Whether anything listed as done is not done.
- Whether any decision or scope change should be recorded.

Do not mark work done because code was written. Evidence, passing required
checks and the applicable independent review are still required. Preserve
explicit holds. A recorded deviation cannot change the approved requirements
or clear a failed check.

## Evidence

When a change or a failure makes earlier evidence unreliable, recheck the
affected evidence. That is not a reason to repeat a full reconciliation.

This does not shorten any required check. After a fix, rerun the validation
steps that [04-validation-first.md](04-validation-first.md) and
[05-task-execution.md](05-task-execution.md) require, and run the completion
checks they define.

Reuse evidence that is still valid for the current revision.

## What does not require a full reconciliation

An ordinary command failure, a PR description, release notes or a routine
handoff does not by itself require a full reconciliation.

A request to keep going means take the next authorized step.

None of this adds an owner approval step or a report format.
