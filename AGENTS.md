# AI Development Rules

**Humans approve policy, automation enforces policy, and independent reviewers review implementation.**

Use the existing decision for work within its scope. Ask about unresolved
outcomes, policy changes, new or broader exceptions, extensions and overrides.
Honor explicit checkpoints, explicit holds, and the repository's publication and
deployment boundaries.

## Choose Your Route

**Secret setup is human-run.** For credential work only, before planning,
delegating or verifying, follow [Rule 07](rules/07-command-surface.md#secret-management).
Use approved tooling only. Never improvise provisioning or ask for values.
Only an explicit, scoped request can delegate rotation or revocation.

- **Reviewing a pull request (not authoring one):** do not load the full rule
  set. Read [agents/reviewer.md](agents/reviewer.md) and follow its review-only
  entry route; it names the few rules a review needs and the trigger for each
  one that is loaded on demand. Skip the rest of this file, except the
  `Optional Rules` lists when the profile asks whether a rule is enabled.
- **Authoring** (planning, PRDs, tasks, implementation, validation): continue
  below and read all required rules.

These rules govern how AI agents approach feature development in this project.
They are **mandatory** — not suggestions.

Read and internalize ALL rules before beginning any feature work.

## Required Rules

These rules are mandatory for all feature work. Read all of them before starting.

0. [Project Planning](rules/00-project-planning.md) — Phased planning for multi-feature projects
1. [Workflow Overview](rules/01-workflow-overview.md) — The end-to-end process
2. [PRD Generation](rules/02-prd.md) — How to produce a Product Requirements Document
3. [Task Generation](rules/03-task-generation.md) — How to decompose a PRD into tasks
4. [Validation-First Development](rules/04-validation-first.md) — Writing validation before code
5. [Task Execution](rules/05-task-execution.md) — How to implement and verify tasks
6. [Session State](rules/06-session-state.md) — Persisting context across sessions
7. [Command Surface](rules/07-command-surface.md) — Use Makefile as the canonical command surface
8. [Git and Publication Boundaries](rules/09-git-and-publication-boundaries.md) — Remote mutation is local-only by default and allowed within explicit human authorization
9. [Phase-Gate Audits](rules/13-phase-gate-audits.md) — Verify at task completion, feature completion and genuine phase exits; recheck only evidence that became unreliable

<!-- ai-rules:when key="any-design" -->
## Domain Rule Sets

These rules are required **when the work includes user-facing UX, UI, flows,
IA, screen specs, design systems, or design critique**.

<!-- ai-rules:region id="numbering-comment" -->
<!-- Rule numbering: 00–07 + 09 + 13 core (required), 08 + 10–12 optional
     (see Available/Enabled lists below), 14–29 reserved, 30–38 design domain. -->


<!-- ai-rules:endregion -->
<!-- ai-rules:region id="domain-rules" -->
30. [Design Principles](rules/design/30-design-principles.md) — What makes a product feel coherent, trustworthy, and polished
31. [UX Brief and Intent](rules/design/31-ux-brief-and-intent.md) — Define the user, job, emotional goal, and success criteria
32. [Information Architecture](rules/design/32-information-architecture.md) — Organize navigation and content so it stays legible under growth
33. [User Journeys and State Inventory](rules/design/33-user-journeys-and-state-inventory.md) — Enumerate flows and states before polishing screens
34. [Trust, Feedback, and Confirmation](rules/design/34-trust-feedback-and-confirmation.md) — Make system status visible and risky actions proportionate
35. [Visual System and Hierarchy](rules/design/35-visual-system-and-hierarchy.md) — Create emphasis, rhythm, and visual coherence
36. [Screen Review and Critique](rules/design/36-screen-review-and-critique.md) — Evaluate screens with concrete review questions
37. [Accessibility and Legibility](rules/design/37-accessibility-and-legibility.md) — Ensure the interface is usable, readable, and robust
38. [Design Memory and Consistency](rules/design/38-design-memory-and-consistency.md) — Preserve recurring patterns and decisions over time
<!-- ai-rules:endregion -->

<!-- ai-rules:end -->
## Optional Rules

<!-- ai-rules:region id="optional-rules" -->
Optional rules listed under **Available** are inactive in this repo;
those under **Enabled** are active. Forks edit the lists to taste — move
a rule from Available to Enabled to turn it on, or vice versa.

**Available:**
- [TDD Enforcement](rules/08-tdd-enforcement.md) — Red-then-green evidence requirement
- [Styleguide Overlays](rules/11-styleguide-overlays.md) — Optional private writing-style inputs loaded from `.ai-local/`

**Enabled:**
- [Branch, PR, and Commit Conventions](rules/10-branch-pr-commit-conventions.md) — `{initials}/{type}/slug` branches, `type: Title Cased` PR titles, squash-merge default
- [Human-Copyable Outputs](rules/12-human-copyable-outputs.md) — Write paste-ready prose to `/tmp/ai-*` files with a clipboard command for the human
<!-- ai-rules:endregion -->

## Core Principles

1. **Understand before you propose.** Before writing a PRD or suggesting changes,
   explore the codebase and produce a written analysis. Document what you found,
   what patterns exist, and what constraints you discovered. Continue when
   the requested outcome is clear. Surface material open decisions.

2. **Define acceptance before coding.** Use the requested outcome and existing
   decisions to write testable criteria. Ask before changing those outcomes.

3. **Validation before implementation.** For every task, define how you will prove
   it works BEFORE writing the code.

4. **Observable proof over self-assessment.** "It works" is not validation. Show a
   test passing, a command output, or a verifiable state change.

5. **Verify independently.** The author supplies evidence. Automation checks
   the rules and a separate reviewer assesses the implementation. Use the
   existing review process without adding a second owner sign-off.

6. **Fail loudly.** Keep a failed check blocking. Diagnose, repair and rerun it.
   Report any unresolved blocker and continue independent work.

7. **Scope is sacred.** Do not add, remove, or modify acceptance criteria without
   human approval. Record in-scope implementation steps and flag scope changes.

8. **Plan scales to scope.** Reuse existing artifacts. A task, issue or
   recorded request that already defines the outcome and acceptance criteria
   starts at task decomposition (Phase 2) unless the applicable workflow
   requires a PRD. Start multi-feature projects with a phased project plan.

9. **Preserve what you learn.** Maintain a session state file so that context
   loss — from compaction, session end, or conversation switch — does not mean
   knowledge loss. Decisions made by the human are especially expensive to lose.

10. **Know the deciding fact before building the mechanism.** Before building a
    detector, heuristic, interpreter, new service or policy exception, name the
    decision it must make and the fact that could justify it. Take one case that
    must pass and the closest case that must be refused. If the mechanism would
    see the two as the same, stop: have whoever knows the fact record it,
    support a narrower behavior, or remove the need for the decision. Age,
    silence and a missing record are not facts about intent. Prove the uncertain
    part on a real example before building around it, and treat each new special
    case as a question about the design, not as the next patch. Routine,
    well-understood edits proceed directly.

<!-- ai-rules:when key="any-design" -->
11. **Design the state machine, not just the hero screen.** For user-facing work,
    spend effort on orientation, trust, progress visibility, edge states, and
    confirmation moments — not only on a polished happy path.
<!-- ai-rules:end -->
