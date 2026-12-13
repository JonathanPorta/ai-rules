# Session State Persistence

## Purpose

AI agents lose their working context when sessions end, context windows compact,
or conversations switch. The session state file preserves what the agent learned,
decided, and planned so that a new session can resume without re-exploring the
codebase or re-making decisions.

## The Session State File

For each active feature, maintain a session state file alongside the task file:

```
tasks/
  tasks-user-profile.md
  session-state-user-profile.md     <- session state
```

For multi-feature projects:

```
tasks/
  phase-1/
    tasks-auth-overhaul.md
    session-state-auth-overhaul.md
```

The filename follows the pattern `session-state-<feature-name>.md`.

## What It Contains

```markdown
## Session State: <feature-name>
Last updated: <ISO 8601 timestamp>

### Current Position
- **Current Phase:** Phase 1 / 2 / 3 / 4
- **Validation Review Mode:** auto-proceed (default) / required (cite the checkpoint)
- **Working on:** Task X.Y — <task description>
- **Status:** <specific state, e.g., "test written and failing, implementation not started">
- **Blocked:** Yes/No — <reason if blocked>

### Key Decisions
Decisions made by the human during this feature's development. These are final
unless the human changes them.

- <Decision 1> — confirmed by human on <date or "this session">
- <Decision 2> — confirmed by human on <date or "this session">

### Codebase Understanding
What the agent learned about the codebase beyond the initial PRD analysis.
Include specific file paths and line references.

- `path/to/file.ts:42` — <what you learned>
- `path/to/other.ts` — <pattern or constraint discovered during implementation>

### What's Next
Ordered list of what to do when resuming.

1. <Next immediate action>
2. <Action after that>
3. <Upcoming task>

### Blockers / Open Questions
Anything unresolved that the human needs to weigh in on.

- <Question or blocker>
```

## When to Write

Update the session state file at these points:

### After each parent task completion
When you mark a parent task (e.g., `2.0`) as complete, update the session state
with the new current position, any decisions made during that task, and anything
learned about the codebase.

### After any human decision
When the human makes a judgment call (approves an approach, picks between options,
changes direction), record it in the Key Decisions section immediately. These are
the most expensive things to lose — re-asking wastes the human's time and may
get a different answer.

Default to `auto-proceed` for validation plans. For `required`, record who
requested review or which policy mandates it, and the work it covers. Keep
explicit holds in force. A missing field does not create a new approval step.

### Before ending a session
If you know the session is ending (human says "stopping for today", context is
getting large, etc.), write a final update with detailed "What's Next" steps.

### When context is getting large
If you sense that context compaction may happen soon (many files read, long
conversation), proactively write the session state as insurance.

## When to Read

### First action on resume
When starting a new session on an existing feature, read the session state file
BEFORE reading any code. This tells you:
- Where you are in the task list
- What decisions have been made (don't re-ask)
- What you already know about the codebase (don't re-explore)
- What to do next

### Recovery order
When resuming work, read files in this order:
1. `session-state-<feature>.md` — where you are, what you know
2. `tasks-<feature>.md` — what's done, what's left
3. The PRD, issue or recorded request cited in the task list and any codebase analysis
4. Only THEN start reading implementation files

## Rules

### Keep it concise
This is a working document, not a journal. One line per decision, one line per
learning. The goal is fast recovery, not comprehensive documentation.

### Keep the current decision clear
Retain the history of human decisions. When one supersedes another, mark
the old instruction as superseded and remove it from active tasks and
checklists. Resume from the current decision.

```markdown
- Superseded (session 1): use Zod for validation.
- Current (session 3): use Valibot per human request.
```

### Don't duplicate the task file
The task file tracks what's done (checkboxes). The session state tracks what you
know and what you decided. Don't repeat progress information that's already in
the task file — just reference the current position.

### Workflow controls must stay current
If `Validation Review Mode` or `Current Phase` changes, update the session state
immediately. These fields are workflow controls, not optional notes.

### Delete on feature completion
Once verification, independent review and any explicit checkpoints are
complete, archive or delete the session state file. Keep it off the main
branch.
