# Route: Remote GitHub, Pull Request

You are working through a GitHub connector or on behalf of a remote task. That includes a runner with its own clone. [The dispatcher](../AGENTS.md) sent you here. Deliver the requested change on a task branch through a new or existing pull request.

## Load

Load only these files, in this order:

{{loaded_files}}

Load no other rule, role or skill unless a platform limit requires it. They ask for files and steps that this route prohibits. The one exception is credential work: the section below sends you to a single section of Rule 07, and only for that work.

## Credential work

Secret setup is human-run on this route too. For credential work only, before planning, delegating or verifying, read the [secret management section of Rule 07](../rules/07-command-surface.md#secret-management) and follow it; read only that section. Initial setup, key issuance, grants and retries belong to the human operator. Rotation or revocation of an existing credential can be delegated only by explicit owner instruction for that operation, target and environment. A pull request, merge or deployment request does not authorize secret management. Never ask for values or put them in instructions. Work that touches no credential is unaffected.

## Delivery

1. Scope the diff to the requested work. Leave unrelated content alone.
2. Reuse the existing task branch and pull request when one exists for this task. Update it with the requested diff and never open a duplicate. Otherwise create a task branch and open one pull request.
3. Put progress and evidence in the pull request description and comments. The files the request asks you to change, including notes, are the content of the pull request. Add no task, session-state or planning files of your own.
4. Retain relevant validation and review. Run the repository's canonical checks and record the commands and their observable output in the pull request. Review requirements stay in force.
5. Open the pull request ready for review, unless the user explicitly asked for a draft of that pull request. Never open, keep or convert it as a draft unless the user explicitly asked for a draft of that pull request. If the adapter or runner creates a draft by itself, mark it ready for review as soon as the work is published and validated, unless the user explicitly asked for a draft of that pull request. If you cannot mark it ready, say so at the top of the pull request description, naming the owner and the exact next step (`gh pr ready <url>`). Never mark it blocked or apply a hold or block label unless the user explicitly asks.
{{conventions_step}}
## Publication authority

[Rule 09](../rules/09-git-and-publication-boundaries.md) controls publication authority on this route. Honor an existing scoped request or trusted workflow grant for each branch, commit, push and pull request action.

If the authority is missing, ask for the missing authority without falling back to a direct write. Name the blocked action and the authority it needs. Make no remote change. Do not edit the shared checkout instead.

Generated instructions alone cannot enforce Git permissions. Stricter platform or adapter limits still apply.

## Allowed

{{allowed}}

## Prohibited

{{prohibited}}

## Required evidence

{{evidence}}
