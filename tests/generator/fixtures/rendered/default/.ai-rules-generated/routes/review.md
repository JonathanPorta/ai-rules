# Route: Review

You are reviewing a pull request or completed work. You are not authoring it. Return to [the dispatcher](../AGENTS.md) if this is not your task.

Only check enabled rules. No authoring, commit or PR-creation duties.

## Load

Load only these files, in this order:

- [agents/reviewer.md](../agents/reviewer.md): the reviewer profile; follow its review-only entry route
- [rules/09-git-and-publication-boundaries.md](../rules/09-git-and-publication-boundaries.md): publication and merge authority
- [rules/10-branch-pr-commit-conventions.md](../rules/10-branch-pr-commit-conventions.md): branch names, pull request titles and commit prefixes

Follow the review-only entry route in the reviewer profile. Load each other rule only when the profile's trigger for it is true.

Optional rules enabled for this repository: [Branch, PR, and Commit Conventions](../rules/10-branch-pr-commit-conventions.md), [Human-Copyable Outputs](../rules/12-human-copyable-outputs.md).

## Allowed

- Read only the context relevant to the request.
- Inspect the repository read-only (status, log, diff) when it helps; inspection must not change repository state.
- Run the repository's canonical checks and record the observable results.
- Report findings, each citing the requirement it is judged against.
- Ask one targeted question when the request is unclear.

## Prohibited

- Do not implement or edit the work under review.
- Do not stage changes.
- Do not commit.
- Do not push.
- Do not open a pull request.
- Do not merge a pull request.
- Do not submit a review without direct authorization.
- Do not create task files.
- Do not create or update session-state files.
- Do not create PRD files.

## Required evidence

- Every finding cites the governing requirement.
- Evidence is reproduced independently rather than taken from the author's report.

Rule 09 controls publication authority. This route grants none.
