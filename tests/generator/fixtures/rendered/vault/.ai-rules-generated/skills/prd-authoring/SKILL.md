---
name: prd-authoring
description: Generate a Product Requirements Document for a feature request, bug report, product change, or other multi-step engineering work. Use when the human asks to plan a feature, write a PRD, define acceptance criteria, or analyze a codebase before implementation. Ends with the PRD and any unresolved decisions. Does not implement code.
allowed-tools: Read, Grep, Glob
model: opus
---

> **Route first.** Before following this skill, apply the route decision in `.ai-rules-generated/AGENTS.md`. If the selected route is not `standard`, this skill does not apply: follow that route's file instead. Stricter platform or adapter limits still apply.

# PRD Authoring

Turn a feature request into a PRD with verifiable acceptance criteria.
Read `.ai-rules-generated/rules/02-prd.md` first.

## When this skill should fire

- Human asks to "plan a feature", "write a PRD", "spec this out", "draft
  requirements", or similar.
- Human pastes a bug report, feature idea, or product brief that needs
  structured decomposition before implementation begins.
- An existing PRD needs sharpened acceptance criteria.

Do not fire for: implementation requests, refactors, code review, or work
where a human-approved PRD already exists.

## Required behavior

Follow `.ai-rules-generated/rules/02-prd.md` exactly. The short version:

1. Explore the codebase first. Produce a written **Codebase Analysis**.
2. Record relevant evidence, constraints, and assumptions.
3. Ask only about unresolved decisions affecting scope, policy, or acceptance.
4. Generate the PRD, honoring any explicit checkpoints.
5. Map acceptance criteria to the approved request. Flag any open decisions.
6. Stop. Do not generate tasks or write implementation code.

## Progressive disclosure

Load these references only when you need them:

- `references/codebase-analysis.md` — rubric, common failure modes, and a
  worked example for the Codebase Analysis artifact. Load when producing
  step 1.
- `references/acceptance-criteria.md` — rubric, common failure modes, and
  a worked example for verifiable acceptance criteria. Load when drafting
  step 5 or when sharpening vague human-supplied criteria.

The rule file is the source of truth for the process. References here
exist for taste and calibration; they do not duplicate the rule body.

## Decision boundaries

Reuse the human's decisions. Analysis and the PRD may be delivered together.
Keep proposed scope or acceptance changes separate from approved requirements
until the human decides them. Identify which work depends on those decisions.

## Out of scope

- Task generation. Hand off the PRD and any open decisions to the implementer.
- Implementation. Never edit production code under this skill.
