## Locate the ai-rules installation

Before planning or editing, determine the rule root:

1. If `.ai-rules-generated/AGENTS.md` exists, set `AI_RULES_ROOT` to `.ai-rules-generated`. This is the generated consumer-repository layout. Read that dispatcher first. Its route decision applies before this profile.
2. Otherwise, stop before editing and report that the required ai-rules
   installation cannot be found.

Apply the route the dispatcher selects.{{pr_sentence}} On the standard route, read every required rule that `${AI_RULES_ROOT}/routes/standard.md` references. Resolve
ai-rules paths such as `rules/...`, `agents/...`, and `templates/...` relative
to `AI_RULES_ROOT`, not automatically relative to the consuming repository
root. The full-workflow contract therefore resolves
to `.ai-rules-generated/agents/implementer.md`.

