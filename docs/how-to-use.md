# How to Use

## For engineering work

1. Read `AGENTS.md`.
2. Start with `rules/00-project-planning.md` for multi-feature work. For a
   single feature, a task, issue or recorded request that already defines the
   outcome and acceptance criteria starts at task decomposition (Phase 2)
   unless the applicable workflow requires a PRD. Otherwise start with
   `rules/02-prd.md`.
3. Use the PRD, issue or recorded request as the source of acceptance criteria.
4. Generate tasks (`rules/03-task-generation.md`).
5. Define validation before implementation.
6. Implement, run the checks and provide evidence for independent review.
7. Preserve session state as work progresses.

## For GitHub Copilot cloud work

Install or refresh the repository-native Copilot profile through the normal
versioned setup path:

```bash
.ai-rules/setup.sh --platforms copilot
```

That command installs the Copilot instruction stub and skills, then links
`.github/agents/implementer-cloud.agent.md` to the canonical profile inside the
`.ai-rules/` subtree. Do not manually copy the profile; `setup.sh` owns the
repository-level target and its drift state. Re-running setup is idempotent, and
`.ai-rules/setup.sh --check --platforms copilot` reports a missing, current, or
drifted agent target. On filesystems that reject symlinks, setup installs a
verified copy; `--check` detects when that copy later drifts from the versioned
source.

1. Start through one of these explicit paths:
   - **Issue assignment:** assign a clear, bounded GitHub issue and select
     `implementer-cloud`. GitHub normally creates the task branch and pull
     request for this path.
   - **Prompt-started task:** include an explicit instruction such as **“Create
     and maintain a pull request for this task”**, then select
     `implementer-cloud`. Do not use a branch-only prompt for this workflow.
2. Let the agent write its scope and validation plan before implementation.
   For a prompt-started task it first confirms that the runner can create a pull
   request, keeps the plan in its working notes or the task's channel, then
   opens the pull request once the smallest coherent change is implemented and
   validated, with the plan and evidence in the description. It is opened ready
   for review, unless you explicitly asked for a draft of that pull request.
   There is no placeholder pull request. For an assigned issue, GitHub creates a
   draft before any work; the agent keeps the plan and progress in its
   description and marks it ready once the change is validated, unless you
   explicitly asked for a draft of that pull request.
3. Let the agent choose the lightweight lane only for narrow, unambiguous work
   without API, schema, dependency, security, architecture, migration, or
   deployment changes.
4. Use the full PRD, task and session workflow for larger work. Derive missing
   artifacts from the approved assignment. Record unresolved scope or
   acceptance decisions in the pull request description, report them, and pause
   only the work that depends on them.
5. The pull request is ready for review unless you explicitly asked for a draft
   of that pull request. If GitHub creates a draft you did not ask for, the
   agent marks it ready or names the step for you. Merge only after independent
   review confirms the evidence. Use the existing repository process for
   acceptance and merge. A separate human checkpoint applies only when
   explicitly required.

The cloud profile may commit to its task branch and create or maintain its
pull request because those remote mutations are explicitly configured by the
workflow. It must never merge, release, deploy, publish packages, or mutate
production.

## For design work

1. Read `AGENTS.md`.
2. Start with `rules/design/31-ux-brief-and-intent.md`.
3. Capture the user, job, success criteria, emotional goal, and constraints.
4. Define information architecture and map the journey.
5. Enumerate the state inventory.
6. Draft screen specs or concepts.
7. Review for trust, feedback, hierarchy, accessibility, and consistency.
8. Save the outputs using the templates in `templates/design/`.

## For critique of an existing product

1. Use `templates/design/visual-audit-template.md`.
2. Organize observations using the template sections:
   - works well
   - UX patterns
   - UI patterns
   - risks
   - lessons
   - copy / adapt / avoid
3. Capture observations in the matching section so the audit follows the documented template.
