# ai-rules

**Humans approve policy, automation enforces policy, and independent reviewers review implementation.**

These rules cover planning, validation and independent review for engineering
and design work. Reuse decisions that already cover the requested outcome.

## The Problem

AI coding agents will happily generate code without understanding the codebase,
skip validation, and mark their own work complete. This leads to features that
compile but don't work, tasks that are checked off but not verified, and scope
that silently drifts.

For user-facing work, the failure mode is different but just as expensive:
agents optimize for a pretty hero screen, skip state design, ignore trust and
error handling, and produce screens that look polished but fall apart in real use.

## The Solution

A set of mandatory rules that enforce:

1. **Codebase analysis before proposals** — document constraints and resolve material unknowns
2. **Testable acceptance criteria** derived from the approved scope
3. **AI-generated validation steps** before each task is implemented
4. **Observable proof** of task completion (not self-assessment)
5. **Independent review** of the implementation against those criteria
6. **Phased project planning** for multi-feature initiatives
7. **Session state persistence** so context loss doesn't mean knowledge loss
8. **Design workflow discipline** for user-facing UX/UI work: intent, journeys, states, trust, hierarchy, and critique

## Design Domain

The design rules are for work involving:
- product UX
- screen and flow design
- information architecture
- design systems
- AI-generated interface concepts
- critique of existing products

They are not a replacement for engineering rules. They are a companion domain
that keeps AI from generating glossy nonsense with no operational backbone.

Start with:
- [Design Principles](rules/design/30-design-principles.md)
- [UX Brief and Intent](rules/design/31-ux-brief-and-intent.md)
- [User Journeys and State Inventory](rules/design/33-user-journeys-and-state-inventory.md)
- [Screen Review and Critique](rules/design/36-screen-review-and-critique.md)

## Install

### One-liner (recommended)

```bash
curl -fsSL https://raw.githubusercontent.com/JonathanPorta/ai-rules/main/install.sh | bash
```

This will:
- **Fresh install:** `git subtree add` the latest release to `.ai-rules/`
- **Update:** `git subtree pull` to the latest release if already installed. If the repository uses the rules generator (`ai-rules.yaml`), run `.ai-rules/install.sh generate --check` afterwards. Exit 0 means nothing needs regenerating; on exit 1, preview with `generate --dry-run`, then run `generate`.
- **Abort:** warn and exit if `.ai-rules/` exists but wasn't installed by this script

### Manual: Git Subtree

```bash
# Add as a subtree (pin to a release tag)
git subtree add --prefix=.ai-rules https://github.com/JonathanPorta/ai-rules.git v1.0.0 --squash

# Update later
git subtree pull --prefix=.ai-rules https://github.com/JonathanPorta/ai-rules.git v1.2.0 --squash

# With the generator: check for drift; regenerate only if it reports any
.ai-rules/install.sh generate --check
```

### Manual: Git Submodule

```bash
git submodule add https://github.com/JonathanPorta/ai-rules.git .ai-rules
```

### Manual: Just copy it

```bash
cp -r ai-rules/ /path/to/your/project/.ai-rules/
```

After installing, choose your settings with `.ai-rules/install.sh init`. The
first run in a terminal offers to create the generator environment (a one-time
download); `make -C .ai-rules setup` creates it explicitly. See
[Configure the Rules with `ai-rules.yaml`](#configure-the-rules-with-ai-rulesyaml).

## Platform Setup

New repositories should start with `.ai-rules/install.sh init`; see the next
section. The `setup.sh` path below is the path for legacy platform stubs. It is
unchanged and keeps working for existing consumers. To generate
platform-specific config stubs with `setup.sh`:

```bash
# Use the defaults (claude + copilot)
.ai-rules/setup.sh

# Wire up specific platforms
.ai-rules/setup.sh --platforms cursor,windsurf,copilot

# Wire up every supported platform
.ai-rules/setup.sh --platforms all

# Overwrite an existing stub (skips the marker / frontmatter safety checks)
.ai-rules/setup.sh --platforms cursor --force

# See what's supported
.ai-rules/setup.sh --list
```

The setup script creates thin stub files at each platform's canonical config
location. These stubs reference `.ai-rules/AGENTS.md` and leave room for
project-specific additions.

### Platform Details

| Platform | Config Location | Format |
|----------|----------------|--------|
| Claude Code | `CLAUDE.md` (root) | Plain markdown; uses `@.ai-rules/AGENTS.md` import |
| Cursor | `.cursor/rules/ai-rules.mdc` | MDC with `alwaysApply: true` frontmatter |
| Windsurf | `.windsurf/rules/ai-rules.md` | Markdown with `trigger: always_on` frontmatter |
| GitHub Copilot | `.github/copilot-instructions.md` | Plain markdown |
| Amp | `AGENTS.md` (root) | Plain markdown; Amp walks parent dirs |

Stub bodies live in `templates/platform-stubs/`. To add a platform, edit
`PLATFORMS_TABLE` in `setup.sh` and drop a matching template file there.

## Configure the Rules with `ai-rules.yaml`

Choose which rules, workflows, platforms and skills a repository gets with one
small config file, `ai-rules.yaml` (or `.json`). A file containing only
`version: 1` selects the defaults. Run `.ai-rules/install.sh init` to choose
settings with prompts, or `.ai-rules/install.sh generate` to render from an
existing file. No setting grants publication rights or suppresses a safety or
review requirement.

```bash
# Choose settings with prompts, preview the diff, then write ai-rules.yaml
# and the generated files
.ai-rules/install.sh init

# The same with no prompts: defaults, existing values and flags only
.ai-rules/install.sh init --yes

# Render from the config you already have
.ai-rules/install.sh generate

# Report drift without changing anything (exit 1 when files differ; a newer
# release that changes nothing else only adds a note), or preview the diffs
# without writing
.ai-rules/install.sh generate --check
.ai-rules/install.sh generate --dry-run
```

`ai-rules.yaml` lives at the repository root. The generated instructions go to
`.ai-rules-generated/`, and the selected platforms get managed blocks in
`CLAUDE.md`, `AGENTS.md` and `.github/copilot-instructions.md`. Text outside
the markers in those files is yours and is never rewritten. Commit the config
and the generated files. The generator needs Python 3.9 or newer and one
isolated environment, created once. An interactive `init` offers to create it
on the first run; `make -C .ai-rules setup` creates it explicitly. Without a
terminal, with `--yes`, or for any other command the missing environment exits 3
and prints the exact command to create it.

Repositories wired with `setup.sh` keep working unchanged. If you later run
`init` or `generate` there, `--dry-run` shows each legacy stub that would be
replaced by a managed block before anything is written. To change the rules or
the generator, see [CONTRIBUTING.md](CONTRIBUTING.md).

- Quick start: <https://jonathanporta.github.io/ai-rules/quickstart/>
- Settings reference: <https://jonathanporta.github.io/ai-rules/>
- JSON Schema for editors: <https://jonathanporta.github.io/ai-rules/schemas/ai-rules.v1.schema.json>

Build the reference locally with `make docs`; it writes `_site/`.

## Role-Based Agents

The `agents/` directory contains four complementary agent definitions that
separate implementation from its verification. Each role has scoped tool access to
enforce separation of planning, validation, implementation, and review.

| Agent | Tools | Purpose |
|-------|-------|---------|
| [planner](agents/planner.md) | read, search | Explores the codebase, produces analysis, and generates PRDs with acceptance criteria. Does not write code. |
| [implementer](agents/implementer.md) | read, search, edit, execute | Decomposes approved requirements (a PRD, issue or recorded request) into tasks and implements them using validation-first development. |
| [validator](agents/validator.md) | read, search, edit, execute | Writes validation plans and test cases before implementation, then executes them to verify task completion. |
| [reviewer](agents/reviewer.md) | read, search, execute | Reviews completed work against acceptance criteria and produces verification evidence tables. |

These files are instruction prompts, not platform-native agent definitions.
Adapt them to your agent runner of choice — for example, GitHub Copilot's
custom agents feature requires `*.agent.md` files with specific YAML
frontmatter (prompt, tools, MCP servers), which is a per-project wrapping
step beyond what `setup.sh` generates.

These agents divide the ai-rules workflow into distinct roles with appropriate
tool access:

- **planner** handles Phases 1–2 (PRD and task generation). Limited to read-only
  tools so planning stays separate from implementation.
- **validator** handles the validation-first discipline from Phase 3. Writes
  validation plans, creates failing tests (red phase), and runs all validation
  checks after implementation (green phase). Can write test files but not
  implementation code.
- **implementer** handles Phase 3 implementation. Takes the validator's failing
  tests and validation plan as a contract, then writes the code to make them pass.
- **reviewer** handles Phase 4 (feature verification). Has execute access to
  run tests independently but cannot modify code — enforcing separation between
  implementation and review.

## Concept Boundaries

To keep the layers crisp as this repo grows, each top-level directory has a
single job. Future work should respect the boundary rather than turning any
one of them into a junk drawer.

- **`rules/`** — process law. Always-on instructions every platform stub
  loads via `AGENTS.md`. Governs how every PRD, task, and implementation
  happens.
- **`agents/`** — role definitions. Reference shapes for runners that need
  a per-role prompt (Copilot custom agents, etc.). Not auto-invoked by
  this repo; consumers adapt them to their runner.
- **`skills/`** — triggerable workflow packages. Native-skills platforms
  (Claude Code, Windsurf, Copilot) auto-discover these by their
  `description` field; reference-only platforms (Cursor, Amp) point at
  `.ai-rules/skills/` from their stub. Skills wrap rules with a trigger
  shape and explicit checkpoints; they do not duplicate rule content.
- **`hooks/`** *(reserved, not used yet)* — event-triggered enforcement
  that runs in the harness rather than the model.
- **`mcp/`** *(reserved, not used yet)* — external tool/integration
  surfaces exposed via Model Context Protocol.

Decision rule: if it is always-on, it is a rule. If it is a role with
scoped tools, it is an agent. If it is a request-triggered workflow that
preserves the applicable constraints, it is a skill.

## Structure

```text
.ai-rules/
  .version                         # Origin and version tracking
  AGENTS.md                        # Entry point and core principles
  setup.sh                         # Platform stub generator
  install.sh                       # curl|bash installer
  claim-fork.sh                    # One-shot interactive fork-claim helper
  docs/
    overview.md                    # Why the framework exists and what it covers
    how-to-use.md                  # Recommended workflow by task type
    rule-loading-order.md          # How AI should discover and apply rules
    examples/
      design-example.md            # Example of the design rules in practice
  rules/
    00-project-planning.md         # Phased planning for multi-feature projects
    01-workflow-overview.md        # Decision boundaries and independent review
    02-prd.md                      # Codebase analysis, PRD generation, acceptance criteria
    03-task-generation.md          # Task decomposition with validation criteria
    04-validation-first.md         # Write validation before implementation
    05-task-execution.md           # Execute tasks, track progress, verify completion
    06-session-state.md            # Persist context across sessions
    07-command-surface.md          # Required command and tool invocation boundaries
    08-tdd-enforcement.md          # (Optional) Red-then-green TDD evidence
    09-git-and-publication-boundaries.md  # Explicit human authority controls publication
    10-branch-pr-commit-conventions.md    # (Optional) git naming conventions
    11-styleguide-overlays.md             # (Optional) private writing-style overlays
    12-human-copyable-outputs.md          # (Optional, enabled by default) draft-only /tmp/ai-* outputs; authorized publication follows Rule 09
    13-phase-gate-audits.md               # Verify at task, feature and phase exits
    design/
      30-design-principles.md      # Design principles for coherent user-facing work
      31-ux-brief-and-intent.md    # User, job, emotional goal, constraints, success
      32-information-architecture.md
      33-user-journeys-and-state-inventory.md
      34-trust-feedback-and-confirmation.md
      35-visual-system-and-hierarchy.md
      36-screen-review-and-critique.md
      37-accessibility-and-legibility.md
      38-design-memory-and-consistency.md
  agents/
    planner.md                     # PRD and project planning agent
    validator.md                   # Validation plan and test-first agent
    implementer.md                 # Validation-first task implementation agent
    reviewer.md                    # Feature verification and AC review agent
  skills/
    prd-authoring/                 # Triggerable PRD-authoring workflow
      SKILL.md                     # Skill manifest with frontmatter
      references/                  # Rubrics + worked examples (progressive disclosure)
  scripts/
    tdd-check.sh                   # (Optional) Git timestamp TDD verifier
  templates/
    project-plan.md                # Blank project plan template
    prd.md                         # Blank PRD template
    tasks.md                       # Blank task list template
    session-state.md               # Blank session state template
    design/
      ux-brief-template.md         # Blank UX brief
      state-inventory-template.md  # Flow and state inventory
      screen-spec-template.md      # Single-screen specification
      design-review-checklist.md   # Structured critique checklist
      visual-audit-template.md     # Audit an existing product or screen set
    platform-stubs/
      claude.md                    # CLAUDE.md stub with @.ai-rules/AGENTS.md import
      cursor.mdc                   # Cursor MDC stub (alwaysApply: true)
      windsurf.md                  # Windsurf stub (trigger: always_on)
      copilot.md                   # .github/copilot-instructions.md stub
      amp.md                       # Root AGENTS.md stub for Amp
    styleguides/
      README.md                    # Explains public/private styleguide split
      example-voice-styleguide.md  # Generic public voice styleguide example
      example-work-styleguide.md   # Generic public work-tone styleguide example
      styleguides.example.yaml     # Loader config example for .ai-local/
  examples/
    sample-ux-brief.md             # Filled UX brief example
    sample-state-inventory.md      # Filled state inventory example
    sample-design-review.md        # Filled design critique example
```

## How It Works

### Single Feature Workflow

Start with the requested outcome and relevant code. A task, issue or recorded
request that already defines the outcome and acceptance criteria starts at
task decomposition (Phase 2) unless the applicable workflow requires a PRD.
Otherwise record acceptance criteria in a PRD. Break the work into tasks, plan validation, implement and run the checks. Use
the existing independent review to verify the result against the criteria.
The default validation mode is `auto-proceed`. Use `required` for a checkpoint
the user or applicable policy explicitly calls for.

### Multi-Feature Project Workflow

Record the brief, phases, dependencies and exit criteria. Apply the feature
workflow within each phase. Use evidence and independent review to decide
whether the phase meets its exit criteria. Reopen a human decision only if
the scope, intended outcome or policy needs to change.

### Design Workflow

```text
Design Request
  → UX Brief (user, job, emotional goal, constraints)
  → IA + Journey Mapping
  → State Inventory
  → Screen Specs / Concept Direction
  → Trust + Feedback Review
  → Accessibility + Legibility Review
  → Design Critique with explicit tradeoffs
```

The core rule for design work is simple: **do not polish a screen before you
understand the flow and state model that screen belongs to.**

## Suggested Entry Points

| Work Type | Start Here |
|-----------|------------|
| Single feature needing a PRD | `rules/02-prd.md` |
| Single feature with criteria already defined | `rules/03-task-generation.md` |
| Multi-feature initiative | `rules/00-project-planning.md` |
| User-facing product or UX work | `rules/design/31-ux-brief-and-intent.md` |
| Critique of an existing app or screen set | `templates/design/visual-audit-template.md` |
| Structured design review | `rules/design/36-screen-review-and-critique.md` |

## Documentation

- [Overview](docs/overview.md)
- [How to Use](docs/how-to-use.md)
- [Rule Loading Order](docs/rule-loading-order.md)
- [Design Example](docs/examples/design-example.md)

## The Three Types of Criteria

| | Acceptance Criteria | Validation Criteria | Exit Criteria |
|---|---|---|---|
| **Owner** | Human sets the outcome | Implementer | Independent reviewer verifies the outcome |
| **Scope** | Feature-level | Task-level | Phase-level |
| **When defined** | PRD phase | Pre-implementation | Project planning |
| **What it answers** | "What does done mean?" | "How do we prove this task got us there?" | "What must be true to move to the next phase?" |
| **Evidence** | User request or approved scope | Recorded check results | Independent review of exit criteria |
| **Changes** | Ask before changing the outcome | Refine checks within scope | Ask before changing the exit criteria |

## Optional Rules

Some rules are opt-in. Whether each one is active is controlled by the
**Available** and **Enabled** lists under the Optional Rules section of
`AGENTS.md`. To turn a rule on, move it from Available to Enabled (or
vice versa to turn one off). This repo enables a couple by default;
forks can override.

| Rule | What It Does | Enable When |
|------|-------------|-------------|
| [TDD Enforcement](rules/08-tdd-enforcement.md) | Requires red-then-green test evidence | Your team practices TDD and has test infrastructure |
| [Branch, PR, and Commit Conventions](rules/10-branch-pr-commit-conventions.md) | Defines `{initials}/{type}/slug` branches, `type: Title Cased` PR titles, squash-merge default | You want consistent git naming across repos |
| [Styleguide Overlays](rules/11-styleguide-overlays.md) | Loads optional private writing-style guidance from `.ai-local/` | You have a private voice or work styleguide and want the agent to apply it to prose |
| [Human-Copyable Outputs](rules/12-human-copyable-outputs.md) | Writes draft-only PR descriptions, Slack posts, etc. to `/tmp/ai-*` files with a clipboard command; explicitly authorized publication follows Rule 09 | You want a tangible draft to review before it lands in GitHub, Slack, or email (enabled by default) |

Optional rules also come with supporting tooling in `scripts/`:
- `tdd-check.sh` — compares git timestamps to verify test-before-implementation ordering

## Forking

To run a fork of these rules for your organization (including a GitHub
Enterprise instance):

1. Fork on GitHub (or create the equivalent repo on your GHE host) and
   clone it locally.
2. Run `./claim-fork.sh` from the repo root. It detects your clone's
   git origin, walks you through replacing the host/owner/repo in
   `install.sh` and the README, and offers to commit the result.
3. Push.

`claim-fork.sh` is interactive, idempotent (re-running on an
already-claimed fork is a no-op), and supports both `github.com` and
GHE hosts. Use `--dry-run` to preview without writing files.

After step 3, the curl one-liner against your fork installs from your
fork — no further edits to `install.sh` needed.

To install from a fork *without* forking yourself, override at the call
site:

```bash
AI_RULES_HOST=github.com AI_RULES_OWNER=alice AI_RULES_REPO=ai-rules-fork \
  curl -fsSL https://raw.githubusercontent.com/alice/ai-rules-fork/main/install.sh | bash
```

For GHE, point `AI_RULES_HOST` at your enterprise host
(e.g., `github.acme.corp`) and use the equivalent `${HOST}/raw/...`
URL for the curl source.

## Extending for Your Organization

These rules are intentionally generic. Fork this repo to add:

- Organization-specific coding standards
- CI/CD pipeline validation steps
- Project management tool integration (Jira, Linear, etc.)
- Security and compliance checks
- Infrastructure-specific validation patterns
- Product design system conventions and review requirements

Keep extensions in a separate file or subtree of files and reference them from
your fork's `AGENTS.md`.

## Versioning

Releases are cut automatically on merge to `main`. The version bump is chosen
from the labels on the PRs merged since the last release tag (highest wins:
`major` > `minor` > `patch`):
- `major` (or `version: major`) → major bump
- `minor` (or `version: minor`) → minor bump
- `patch` (or `version: patch`) → patch bump

If a PR merges without a version label, the release falls back to scanning
commit messages: `BREAKING` or `major:` → major, `feat:` or `minor:` → minor,
everything else → patch.

The `.version` file tracks the installed version and origin, used by the
installer to detect updates.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) covers setup, the daily commands, how to add
a rule through the catalog and how to recover from drift.

## License

Apache-2.0
