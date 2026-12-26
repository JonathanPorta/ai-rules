# Route: Remote GitHub, Pull Request

You are working through a GitHub connector or on behalf of a remote task. That includes a runner with its own clone. [The dispatcher](../AGENTS.md) sent you here. Deliver the requested change on a task branch through a new or existing pull request.

## Load

Load only these files, in this order:

- [rules/09-git-and-publication-boundaries.md](../rules/09-git-and-publication-boundaries.md): publication and merge authority
- [rules/10-branch-pr-commit-conventions.md](../rules/10-branch-pr-commit-conventions.md): branch names, pull request titles and commit prefixes

Load no other rule, role or skill unless a platform limit requires it. They ask for files and steps that this route prohibits. The one exception is credential work: the section below sends you to a single section of Rule 07, and only for that work.

## Credential work

Secret setup is human-run on this route too. For credential work only, before planning, delegating or verifying, read the [secret management section of Rule 07](../rules/07-command-surface.md#secret-management) and follow it; read only that section. Initial setup, key issuance, grants and retries belong to the human operator. Rotation or revocation of an existing credential can be delegated only by explicit owner instruction for that operation, target and environment. A pull request, merge or deployment request does not authorize secret management. Never ask for values or put them in instructions. Work that touches no credential is unaffected.

## Delivery

1. Scope the diff to the requested work. Leave unrelated content alone.
2. Reuse the existing task branch and pull request when one exists for this task. Update it with the requested diff and never open a duplicate. Otherwise create a task branch and open one pull request.
3. Put progress and evidence in the pull request description and comments. The files the request asks you to change, including notes, are the content of the pull request. Add no task, session-state or planning files of your own.
4. Retain relevant validation and review. Run the repository's canonical checks and record the commands and their observable output in the pull request. Review requirements stay in force.
5. Open the pull request ready for review, unless the user explicitly asked for a draft of that pull request. Never open, keep or convert it as a draft unless the user explicitly asked for a draft of that pull request. If the adapter or runner creates a draft by itself, mark it ready for review as soon as the work is published and validated, unless the user explicitly asked for a draft of that pull request. If you cannot mark it ready, say so at the top of the pull request description, naming the owner and the exact next step (`gh pr ready <url>`). Never mark it blocked or apply a hold or block label unless the user explicitly asks.
6. Follow [Branch, PR, and Commit Conventions](../rules/10-branch-pr-commit-conventions.md) for branch names, the pull request title and commit prefixes.

## Publication authority

[Rule 09](../rules/09-git-and-publication-boundaries.md) controls publication authority on this route. Honor an existing scoped request or trusted workflow grant for each branch, commit, push and pull request action.

If the authority is missing, ask for the missing authority without falling back to a direct write. Name the blocked action and the authority it needs. Make no remote change. Do not edit the shared checkout instead.

Generated instructions alone cannot enforce Git permissions. Stricter platform or adapter limits still apply.

## Allowed

- Read only the context relevant to the request.
- Inspect the repository read-only (status, log, diff) when it helps; inspection must not change repository state.
- Make the smallest diff that delivers the requested work.
- Run the repository's canonical checks and record the observable results.
- Create the task branch when none exists for this task. Only within the publication authority granted under Rule 09.
- Commit the scoped change to the task branch. Only within the publication authority granted under Rule 09.
- Push the task branch. Only within the publication authority granted under Rule 09.
- Open a pull request for the task branch only when none exists for this task. Only within the publication authority granted under Rule 09.
- Update the existing task pull request with the requested diff and evidence. Only within the publication authority granted under Rule 09.
- Mark the task pull request ready for review unless the user explicitly asked for a draft of that pull request. Only within the publication authority granted under Rule 09.
- Record progress, validation evidence and decisions in the pull request description and comments.
- Ask for any missing publication authority, naming the blocked action and the authority needed.
- Ask one targeted question when the request is unclear.

## Prohibited

- Do not write to the default branch.
- Do not push to the default branch.
- Do not merge a pull request.
- Do not force-push.
- Do not open a duplicate pull request for work that already has one.
- Do not edit the shared checkout as a substitute for the pull request.
- Do not make any remote change without the publication authority this route needs.
- Do not create task files.
- Do not create or update session-state files.
- Do not create PRD files.
- Do not create any other workflow artifact of your own, such as plans, scratch notes or checklists. Files the request asks you to change are not workflow artifacts.

## Required evidence

- The pull request contains only the requested edits.
- The pull request records the validation commands run and their observable output.
- Progress and decisions are recorded in the pull request, not in repository files.
- Name the publication authority relied on, or the authority that is missing.
