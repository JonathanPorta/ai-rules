# PRD Generation Rules

## Trigger

When a human provides a feature request, bug report, or improvement idea.

## Process

1. **Analyze the request.** Identify what is being asked, who it is for, and why
   it matters.

2. **Explore the codebase and produce a Codebase Analysis.** Before writing
   anything, read the relevant parts of the project. Produce a structured
   **Codebase Analysis** artifact (see format below) documenting what you found.
   Verify the analysis against the code. Identify any assumptions that change
   the requested outcome.

3. **Resolve open decisions.** Check existing requirements and decisions first.
   Ask only the questions that remain material to scope or acceptance. For
   those decisions, offer concrete options and wait on the dependent work.

   Example format:
   ```
   1. What scope should this cover?
      A) Only the API layer
      B) API + UI
      C) Full stack including database migrations
      D) Other: ___

   2. Should this support bulk operations?
      A) No, single-item only for now
      B) Yes, up to 100 items
      C) Yes, unlimited with pagination
      D) Other: ___
   ```

4. **Generate the PRD** using the structure below.

5. **Map the acceptance criteria to the requested outcomes.** Reuse approved
   criteria. Seek a decision before adding or changing requirements. When
   asked only for a PRD, deliver that document and stop there.

## Codebase Analysis Format

The codebase analysis is a mandatory artifact produced BEFORE the PRD. It is
embedded in the PRD's "Codebase Analysis" section.

```markdown
## Codebase Analysis: <Feature Area>

### Explored
- `src/api/` — REST layer, Express-based, middleware pattern for auth
- `src/db/schema.ts` — Drizzle ORM, 12 tables, users table has no `bio` column
- `src/components/` — React, no form library, hand-rolled validation
- `package.json` — Jest configured, 85% coverage threshold

### Relevant Patterns
- API routes follow `src/api/<resource>.ts` convention
- Validation is inline (no shared validation utilities)
- Auth middleware at `src/middleware/auth.ts` checks JWT
- Tests co-located with source files (`*.test.ts` alongside `*.ts`)

### Constraints Discovered
- No database migration tooling — schema changes require manual SQL
- `src/api/users.ts` is 580 lines, already complex — adding here increases risk
- Rate limiting is global, not per-endpoint

### Assumptions to verify
- The existing inline validation pattern should be followed (vs. introducing Zod)
- No breaking API changes allowed (existing mobile clients consume this)
- The `users` table can be altered directly (no shared ownership with other teams)
```

### Rules for the Codebase Analysis

- **List what you actually read.** File paths, not vague references.
- **Surface constraints.** Missing tooling, large files, shared ownership,
  undocumented dependencies — anything that will affect implementation.
- **State assumptions explicitly.** If you are making a judgment call about how
  something works, flag it so the human can correct you.
- **Keep it short.** One line per finding. The goal is fast human review, not
  comprehensive documentation.

## PRD Structure

```markdown
# PRD: <Feature Name>

## Summary
One paragraph. What is being built and why.

## Codebase Analysis
<!-- Embed the codebase analysis produced in Step 2 here. -->

## Background
What exists today. What is wrong or missing. Reference specific files, modules,
and patterns discovered during codebase exploration. Cite file paths.

## Goals
- Bulleted list of what this feature achieves
- Each goal should be measurable or observable

## Non-Goals
- Explicitly out-of-scope items
- Prevents scope creep during implementation

## Architecture & Approach
How this fits into the existing codebase. Specific modules, patterns, integration
points, and dependencies identified during codebase exploration. Include:
- Files to be modified (with rationale)
- New files to be created (with purpose)
- External dependencies or services involved
- Data flow or state changes

## Acceptance Criteria
- [ ] AC-1: <Criterion>
- [ ] AC-2: <Criterion>
- [ ] AC-3: <Criterion>

## Open Questions
Anything unresolved that could affect implementation.
```

## Rules for Acceptance Criteria

### Must be verifiable
Every criterion must allow a human to look at it and answer yes or no.

**Good:**
- "Returns 422 with field-level errors when required fields are missing"
- "Profile changes persist across page reloads"
- "API responds within 200ms for 95th percentile under normal load"

**Bad:**
- "Has proper error handling"
- "Works correctly"
- "Is performant"
- "Handles edge cases"

### Must be specific
Include concrete values, status codes, behaviors, or outcomes where possible.

### Must be testable
If you cannot describe a test (manual or automated) that would verify the
criterion, it is too vague. Rewrite it.

### When the human provides vague criteria
Look for an existing decision or specification. If the expected behavior
remains unclear, ask a focused question.

> "AC-3 says 'handles errors gracefully.' Could you specify which errors and
> what the user should see? For example: 'When the API returns 500, the UI
> displays a retry button and a user-friendly error message.'"

### Numbering
Use `AC-1`, `AC-2`, etc. These identifiers are referenced throughout the task
list and final verification. They must remain stable once approved.
