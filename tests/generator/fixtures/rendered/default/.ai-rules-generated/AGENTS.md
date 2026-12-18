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
| Local agent working in the active checkout shared with a person or a sync tool | `standard` | [routes/standard.md](routes/standard.md) |
| Agent working remotely through GitHub or on behalf of a remote task, including a runner with its own clone | `standard` | [routes/standard.md](routes/standard.md) |
| Ordinary isolated local clone, or any other known context | `standard` | [routes/standard.md](routes/standard.md) |

- An ordinary isolated local clone is not the shared checkout. Never apply the shared-checkout exception to an ordinary isolated clone.
- A remote runner can have its own clone and still follow the remote route.
- If the context is ambiguous or contradictory and the possible routes differ, inspect only and ask one targeted question before writing anything. Do not guess.
- In this configuration the shared-checkout, remote and other contexts all use `routes/standard.md`, so ambiguity among them does not block. Ambiguity about whether you are reviewing or authoring still does.
- The same agent product can work in either context. Decide from the task, not from the product.
- Only [routes/standard.md](routes/standard.md) lists the full required rule set. The other routes load just the files they name.

## Limits on every route

- [Rule 07](rules/07-command-surface.md#secret-management) keeps secret setup with the human operator on every route.
- [Rule 09](rules/09-git-and-publication-boundaries.md) controls publication authority on every route. A route never grants publication rights and never suppresses a review or safety requirement.
- Generated instructions alone cannot enforce Git permissions. Stricter platform or adapter limits always apply.
- Roles, skills and platform entry points start here. Each carries a route preamble that sends you back to this file before it can pull in other instructions.
- The machine-readable mapping of each route to its allowed actions, prohibited actions, required evidence and loaded files is `routes.json`, next to this file.

## Domain Rule Sets

On the standard and review routes, these rules are required **when the work includes user-facing UX, UI, flows, IA, screen specs, design systems, or design critique**. Only the rules listed here are part of this installation. Every other route loads just the files it names.

30. [Design Principles](rules/design/30-design-principles.md) — What makes a product feel coherent, trustworthy, and polished
31. [UX Brief and Intent](rules/design/31-ux-brief-and-intent.md) — Define the user, job, emotional goal, and success criteria
32. [Information Architecture](rules/design/32-information-architecture.md) — Organize navigation and content so it stays legible under growth
33. [User Journeys and State Inventory](rules/design/33-user-journeys-and-state-inventory.md) — Enumerate flows and states before polishing screens
34. [Trust, Feedback, and Confirmation](rules/design/34-trust-feedback-and-confirmation.md) — Make system status visible and risky actions proportionate
35. [Visual System and Hierarchy](rules/design/35-visual-system-and-hierarchy.md) — Create emphasis, rhythm, and visual coherence
36. [Screen Review and Critique](rules/design/36-screen-review-and-critique.md) — Evaluate screens with concrete review questions
37. [Accessibility and Legibility](rules/design/37-accessibility-and-legibility.md) — Ensure the interface is usable, readable, and robust
38. [Design Memory and Consistency](rules/design/38-design-memory-and-consistency.md) — Preserve recurring patterns and decisions over time

## Optional Rules

These lists apply to the standard and review routes. Every other route loads just the files it names.

**Enabled:**
- [Branch, PR, and Commit Conventions](rules/10-branch-pr-commit-conventions.md) — `{initials}/{type}/slug` branches, `type: Title Cased` PR titles, squash-merge default
- [Human-Copyable Outputs](rules/12-human-copyable-outputs.md) — Write paste-ready prose to `/tmp/ai-*` files with a clipboard command for the human
