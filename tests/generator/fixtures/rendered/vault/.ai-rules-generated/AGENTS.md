# AI Development Rules: Route First

**Humans approve policy, automation enforces policy, and independent reviewers review implementation.**

This is the entry point. Choose a route before you load any rule, role, skill or template, then load only the files that route names. Credential work is the one exception: the section below applies first, on every route.

## Credential work comes first

**Secret setup is human-run.** For credential work only, before planning, delegating or verifying, follow [Rule 07](rules/07-command-surface.md#secret-management). Use approved tooling only. Never improvise provisioning or ask for values. Only an explicit, scoped request can delegate rotation or revocation.

This boundary holds on every route, including the review route and any route that loads no rule files, and it applies before the route's own instructions. No setting relaxes it. Work that touches no credential is unaffected.

## Choose the route

Choose by how you access the repository at task time. Use explicit runner context or a clear user instruction. Do not guess from the platform name, a `.git` directory, the branch, or the machine that generated these files.

| Access context at task time | Route | File to load |
| --- | --- | --- |
| Reviewing a pull request or completed work, not authoring it | `review` | [routes/review.md](routes/review.md) |
| Local agent working in the active checkout shared with a person or a sync tool | `shared-local-edit-only` | [routes/shared-local-edit-only.md](routes/shared-local-edit-only.md) |
| Agent working remotely through GitHub or on behalf of a remote task, including a runner with its own clone | `remote-github-pull-request` | [routes/remote-github-pull-request.md](routes/remote-github-pull-request.md) |
| Ordinary isolated local clone, or any other known context | `standard` | [routes/standard.md](routes/standard.md) |

- An ordinary isolated local clone is not the shared checkout. Never apply the shared-checkout exception to an ordinary isolated clone.
- A remote runner can have its own clone and still follow the remote route.
- If the context is ambiguous or contradictory and the possible routes differ, inspect only and ask one targeted question before writing anything. Do not guess.
- Ambiguity blocks only when it changes the route. If every possible route resolves to the same file, follow that file.
- The same agent product can work in either context. Decide from the task, not from the product.
- Only [routes/standard.md](routes/standard.md) lists the full required rule set. The other routes load just the files they name.

## Limits on every route

- [Rule 07](rules/07-command-surface.md#secret-management) keeps secret setup with the human operator on every route.
- [Rule 09](rules/09-git-and-publication-boundaries.md) controls publication authority on every route. A route never grants publication rights and never suppresses a review or safety requirement.
- Generated instructions alone cannot enforce Git permissions. Stricter platform or adapter limits always apply.
- Roles, skills and platform entry points start here. Each carries a route preamble that sends you back to this file before it can pull in other instructions.
- The machine-readable mapping of each route to its allowed actions, prohibited actions, required evidence and loaded files is `routes.json`, next to this file.

## Optional Rules

These lists apply to the standard and review routes. Every other route loads just the files it names.

**Enabled:**
- [Branch, PR, and Commit Conventions](rules/10-branch-pr-commit-conventions.md) — `{initials}/{type}/slug` branches, `type: Title Cased` PR titles, squash-merge default
