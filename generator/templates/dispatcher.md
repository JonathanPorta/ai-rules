# AI Development Rules: Route First

**Humans approve policy, automation enforces policy, and independent reviewers review implementation.**

This is the entry point. Choose a route before you load any rule, role, skill or template, then load only the files that route names. Credential work is the one exception: the section below applies first, on every route.

## Credential work comes first

**Secret setup is human-run.** For credential work only, before planning, delegating or verifying, follow [Rule 07](rules/07-command-surface.md#secret-management). Use approved tooling only. Never improvise provisioning or ask for values. Only an explicit, scoped request can delegate rotation or revocation.

This boundary holds on every route, including the review route and any route that loads no rule files, and it applies before the route's own instructions. No setting relaxes it. Work that touches no credential is unaffected.

## Choose the route

Choose by how you access the repository at task time. Use explicit runner context or a clear user instruction. Do not guess from the platform name, a `.git` directory, the branch, or the machine that generated these files.

{{route_table}}

- An ordinary isolated local clone is not the shared checkout. Never apply the shared-checkout exception to an ordinary isolated clone.
- A remote runner can have its own clone and still follow the remote route.
- If the context is ambiguous or contradictory and the possible routes differ, inspect only and ask one targeted question before writing anything. Do not guess.
- {{ambiguity_note}}
- The same agent product can work in either context. Decide from the task, not from the product.
- Only [routes/standard.md](routes/standard.md) lists the full required rule set. The other routes load just the files they name.

## Limits on every route

- [Rule 07](rules/07-command-surface.md#secret-management) keeps secret setup with the human operator on every route.
- [Rule 09](rules/09-git-and-publication-boundaries.md) controls publication authority on every route. A route never grants publication rights and never suppresses a review or safety requirement.
- Generated instructions alone cannot enforce Git permissions. Stricter platform or adapter limits always apply.
- Roles, skills and platform entry points start here. Each carries a route preamble that sends you back to this file before it can pull in other instructions.
- The machine-readable mapping of each route to its allowed actions, prohibited actions, required evidence and loaded files is `routes.json`, next to this file.
{{selected_rules}}
