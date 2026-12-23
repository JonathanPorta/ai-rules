# Contributing

This guide is for changing the rules, the catalog or the generator in this
repository. It explains the commands you run every day, how the pieces fit,
how to add a rule (with a rehearsal you can run without touching your
checkout), and how to recover when a check reports drift.

To use the rules in your own repository, start with the [README](README.md).

Every command here was run against this repository, and every quoted message
is real output. `tests/generator/test_contributor_guide.py` runs the
walkthrough below against a disposable copy of the package, so a step that
stops working fails a test.

## Prerequisites and Setup

You need Python 3.9 or newer, GNU Make, Bash, Git and `tar`. `shellcheck` is
used when installed.

```bash
make setup
```

`make setup` creates one isolated Python environment with two pinned,
hash-checked packages. It needs the network once. The environment lives
outside this repository and outside any repository that consumes the rules:

```text
${AI_RULES_GENERATOR_HOME:-${XDG_CACHE_HOME:-$HOME/.cache}/ai-rules-generator}/venv-py<version>-<hash>
```

Nothing is installed into your system Python, your project or a consumer's
environment. Running it again prints `Generator environment already present:`
followed by the path. If the environment is missing, `generator/run.sh` exits
3 and prints the command to create it. To use a specific interpreter, set
`AI_RULES_PYTHON`.

`generator/run.sh --python ARGS...` runs that environment's interpreter, and
`generator/run.sh ARGS...` runs the generator (`init`, `generate`). Both run
the code from the checkout that contains the script, never from the network.
`generator/run.sh ARGS...` starts Python in isolated mode through
`generator/launch.py`, so a file in the consumer repository (the working
directory), `PYTHONPATH` or `PYTHONSTARTUP` can never shadow the standard
library or the generator package; `--python` keeps the plain interpreter for
tests and tooling.
The legacy `install.sh` and `setup.sh` commands do not need the environment.

## The Daily Loop

The Makefile is the command surface. Run these from the repository root.

| Command | What it proves |
|---------|----------------|
| `make check` | Fast static checks, about 7 seconds: shell syntax, ShellCheck, hidden Unicode, and the static generator tests (compatibility baseline, catalog, schema, marker syntax, documentation coverage). |
| `make test` | `make check`, then every generator test under `tests/generator`. |
| `make install-test` | A real subtree install and upgrade against local repositories. No network. |
| `make docs` | Builds the settings reference into `_site/` from the catalog, the schema and generated fixtures. `_site/` is build output and is ignored by Git. |

The lower-level developer commands, which `make check` and `make docs` call,
are:

```bash
generator/run.sh --python -m ai_rules_generator.dev check
generator/run.sh --python -m ai_rules_generator.dev schema --write
generator/run.sh --python -m ai_rules_generator.dev schema --check
generator/run.sh --python -m ai_rules_generator.dev docs --out _site
generator/run.sh --python -m ai_rules_generator.dev docs --check --out _site
```

`dev check` validates the catalog against the files on disk, checks that the
committed schema is current, and validates the example configs against the
schema. `docs --check` with no `--out` builds the site in memory and checks
it. With `--out DIR` it first compares the tree already built there with a fresh
render, naming every missing, extra or differing file, and then checks it.

Run a single test module with
`generator/run.sh --python -m unittest tests.generator.test_render -v`.

## How the Pieces Fit

`generator/catalog.json` is the one list. It holds identifiers, defaults,
dependencies and short help strings. Prose stays in the Markdown files.
Everything else is derived from the catalog at run time, so adding or
changing an entry reaches every surface without a second list:

| Surface | Derived by |
|---------|------------|
| Config keys and `--set` values | `catalog.py`: `rules.<id>` exists for every selectable rule |
| JSON Schema, `schemas/ai-rules.v1.schema.json` | `schema.py`, written by `dev schema --write` |
| `init` prompts | `wizard.py` asks one question per config key, with the help text and effect from the catalog |
| `generate --help` settings reference and `--print-config` | `cli.py` and `resolve.py` |
| Rendered files and the route listing | `render.py` and `routes.py` read the catalog and the lists in `AGENTS.md` |
| Settings reference site | `docs.py`, one section and one anchor per key |

Two things the catalog does not own, and so you edit by hand:

- The rule file itself (`rules/NN-slug.md`), which is the canonical text.
- The list line in the root `AGENTS.md`, which is the text consumers see.
  The catalog decides whether the rule is selected, and the list line decides
  what the dispatcher says about it.

`dev check` fails when a rule file under `rules/`, `agents/`, `skills/`,
`templates/` or `.github/agents/` is not registered, or when a registered
source is missing. The rest of this guide shows each failure and its repair.

## Add a Rule

The walkthrough adds an optional rule with the config key
`rules.example-rule`. It happens in a disposable copy of the package, so you
can rehearse every step, see every surface change, and remove it again.
Nothing in your checkout changes. `example-rule` is never added to this
repository.

Run the commands in one terminal, starting from the repository root. The
blocks that begin `cd "$SANDBOX/package"` can be run again at any time.

### 1. Make the Copy

```bash guide-copy
export REPO="$PWD"
export SANDBOX="${SANDBOX:-$(mktemp -d)}"
mkdir -p "$SANDBOX/package" "$SANDBOX/consumer"
tar --exclude=.git --exclude=_site --exclude=__pycache__ -cf - . | tar -xf - -C "$SANDBOX/package"
git init -q "$SANDBOX/consumer"
```

Set `SANDBOX` first if you want the copy somewhere specific. It must be
outside the repository. `$SANDBOX/package` is the copy and
`$SANDBOX/consumer` is a throwaway repository that receives generated files.

`generator/run.sh` points the tools at its own checkout: it exports
`PYTHONPATH` (for `--python`) and `AI_RULES_PACKAGE_ROOT` from the location of the script. Run
`$SANDBOX/package/generator/run.sh` and every command uses the copy's catalog,
rules and code. You do not set anything else. The script overwrites
`AI_RULES_PACKAGE_ROOT` when it runs, so setting that variable yourself only
matters if you call a Python interpreter directly.

### 2. Confirm the Starting Point

```bash guide-start
cd "$SANDBOX/package"
generator/run.sh --python -m ai_rules_generator.dev check
```

```text guide-expect-start
catalog check: OK
```

### 3. Add the Three Pieces

A rule needs exactly three edits: a catalog entry, the rule file and a list
line in `AGENTS.md`. Make them in `$SANDBOX/package`.

Catalog entry. Add this object to the `rules` array in
`generator/catalog.json`, directly after the `human-copyable-outputs` entry.
Array order is loading order.

```json guide-catalog-entry
{
  "id": "example-rule",
  "number": "14",
  "source": "rules/14-example-rule.md",
  "section": "optional",
  "group": "optional",
  "selectable": true,
  "default": false,
  "invariant_reason": null,
  "applicability": "Loads only when selected, for a rehearsal of the contributor guide.",
  "requires": [],
  "conflicts": [],
  "outputs": [
    "rules/14-example-rule.md"
  ],
  "help": "Rehearsal rule used by the contributor guide. Off by default.",
  "example": "rules:\n  example-rule: true",
  "cli": "--set rules.example-rule=true",
  "deprecated": null,
  "id_pinned": false
}
```

Rule file. Save this as `rules/14-example-rule.md`.

```markdown guide-rule-file
# Example Rule

This rule exists only to rehearse the contributor guide in a disposable copy.
It is never shipped.

## When It Applies

Load this rule when a task says it is a rehearsal.

## What To Do

State in one sentence that the work is a rehearsal, then continue.
```

List line. Add this line to the root `AGENTS.md`, under `**Available:**` in
the Optional Rules section, after the Styleguide Overlays line. Available is
the list for rules that default to off.

```markdown guide-agents-line
- [Example Rule](rules/14-example-rule.md) — Rehearsal rule for the contributor guide
```

No marker is needed on this line. The Optional Rules lists sit between a
`region id="optional-rules"` marker pair, and the renderer keeps the line only
when the rule is selected. The two other list shapes in `AGENTS.md` work the
same way: a design rule goes inside `region id="domain-rules"`, and an
invariant rule goes in the plain Required Rules list. Use a
`<!-- ai-rules:line key="rules.example-rule" -->` marker only for a line that
sits outside those regions, as described under Rendering below.

### 4. See the Schema Go Stale, Then Regenerate It

The committed schema is derived from the catalog, so adding the entry makes it
stale. The check says so and names the repair:

```bash guide-stale-schema
cd "$SANDBOX/package"
generator/run.sh --python -m ai_rules_generator.dev check || echo "exit status $?"
```

```text guide-expect-stale-schema
catalog check: stale schema: schemas/ai-rules.v1.schema.json does not match generator/catalog.json; run: python -m ai_rules_generator.dev schema --write
```

The message shortens the command. Run it through `generator/run.sh`:

```bash guide-schema
cd "$SANDBOX/package"
generator/run.sh --python -m ai_rules_generator.dev schema --write
generator/run.sh --python -m ai_rules_generator.dev check
grep -n -A4 '"example-rule"' schemas/ai-rules.v1.schema.json
```

```text guide-expect-schema
wrote schemas/ai-rules.v1.schema.json
catalog check: OK
```

### 5. Run the Checks

`dev check` passes. `make check` in the copy does not, and that is correct.
Six tests pin the shipped inventory of rules, and the copy now has a rule the
shipped tree does not:

```bash
cd "$SANDBOX/package"
make check
```

The failures are `test_agents_md` and `test_rules` in
`tests/generator/static/test_baseline.py`, and
`test_config_keys_and_key_info_are_uniform`,
`test_default_config_is_the_independent_literal`,
`test_loading_order_matches_documentation` and `test_rule_inventory` in
`tests/generator/static/test_catalog.py`. They pass again after the example is
removed (step 10). For a real rule, see Tests and Compatibility below: the pins
are the point, and updating them is a deliberate, reviewed change.

### 6. See the Prompt

`init` asks one question per config key, taken from the catalog. It needs a
terminal, so run it yourself. Answer `n` to the first question, accept the
three workflow and domain questions with Enter, answer `y` to "Change
individual rules?", and keep pressing Enter until the example appears.
`--dry-run` shows what would be written and writes nothing.

```bash
cd "$SANDBOX/package"
generator/run.sh init --project-root "$SANDBOX/consumer" --dry-run
```

The prompt for the new rule reads:

```text
rules.example-rule   (current: false)
  Rehearsal rule used by the contributor guide. Off by default.
  Applies: Loads only when selected, for a rehearsal of the contributor guide.
    yes: Select example-rule.
  * no: Omit example-rule from the generated instructions.
  Enter keeps false. b back, q cancel, ? help.
```

Without a terminal, `--yes` skips the questions and takes flags. The preview
lists every file `init` would write, so this filters it to the new config line:

```bash guide-init
cd "$SANDBOX/package"
generator/run.sh init --project-root "$SANDBOX/consumer" --yes --dry-run --set rules.example-rule=true | grep -n 'example-rule: true'
```

```text guide-expect-init
+  example-rule: true
```

### 7. See the Key in the CLI

```bash guide-cli
cd "$SANDBOX/package"
generator/run.sh generate --project-root "$SANDBOX/consumer" --print-config | grep -n 'example-rule'
generator/run.sh generate --project-root "$SANDBOX/consumer" --print-config --set rules.example-rule=true | grep -n 'example-rule'
generator/run.sh generate --help | grep -n -A4 '^  rules.example-rule'
```

The first command shows `"example-rule": false` and its source, `default`. The
second shows `"example-rule": true` with the source `cli`. The third shows the
settings reference with the help text, the allowed values, the default and the
exact `--set` spelling, all from the catalog entry.

### 8. Render in the Throwaway Consumer

```bash guide-render-on
cd "$SANDBOX/package"
generator/run.sh generate --project-root "$SANDBOX/consumer" --set rules.example-rule=true
grep -rn 'example-rule\|Example Rule' "$SANDBOX/consumer/.ai-rules-generated" | cut -c1-200
```

With the rule on, the generated tree gains `rules/14-example-rule.md`, and the
rule is listed in the dispatcher (`.ai-rules-generated/AGENTS.md`), in
`routes/standard.md`, in `routes.json` and in `manifest.json`. Run `generate`
again without the flag and the default applies, so the rule goes away:

```bash guide-render-off
cd "$SANDBOX/package"
generator/run.sh generate --project-root "$SANDBOX/consumer"
test ! -e "$SANDBOX/consumer/.ai-rules-generated/rules/14-example-rule.md"
grep -rc 'example-rule\|Example Rule' "$SANDBOX/consumer/.ai-rules-generated" | grep -v ':0$' || echo "no mention of the example rule"
```

```text guide-expect-render-off
no mention of the example rule
```

### 9. See the Docs

```bash guide-docs
cd "$SANDBOX/package"
generator/run.sh --python -m ai_rules_generator.dev docs --out _site
generator/run.sh --python -m ai_rules_generator.dev docs --check --out _site
grep -o 'id="rules-example-rule"' _site/settings/index.html
```

```text guide-expect-docs
id="rules-example-rule"
```

The settings page has a section for `rules.example-rule`, anchored at
`settings/#rules-example-rule`, with the help text, the YAML and JSON examples
and the command from the catalog entry. The docs check also runs each
documented command and example, so a wrong `example` or `cli` string in the
catalog fails here.

### 10. Remove It and Prove the Defaults Are Unchanged

Delete the rule file, the catalog entry and the list line, then regenerate the
schema:

```bash guide-remove
cd "$SANDBOX/package"
rm rules/14-example-rule.md
grep -v 'rules/14-example-rule.md' AGENTS.md > AGENTS.md.new && mv AGENTS.md.new AGENTS.md
python3 - <<'PY'
import json
path = "generator/catalog.json"
catalog = json.load(open(path))
catalog["rules"] = [rule for rule in catalog["rules"] if rule["id"] != "example-rule"]
open(path, "w").write(json.dumps(catalog, indent=2) + "\n")
PY
generator/run.sh --python -m ai_rules_generator.dev schema --write
```

The site you built in step 9 still describes the removed rule, and the docs
check says so:

```bash guide-docs-stale
cd "$SANDBOX/package"
generator/run.sh --python -m ai_rules_generator.dev docs --check --out _site || echo "exit status $?"
```

```text guide-expect-docs-stale
docs check: data/settings.json has a record for rules.example-rule that is not a catalog key (stale)
```

Rebuild it, then compare the copy with your checkout. The comparison prints
nothing when every file is identical:

```bash guide-verify
cd "$SANDBOX/package"
generator/run.sh --python -m ai_rules_generator.dev docs --out _site
generator/run.sh --python -m ai_rules_generator.dev docs --check --out _site
make check
diff -r -x .git -x _site -x __pycache__ "$REPO" "$SANDBOX/package" && echo "identical to the checkout"
```

```text guide-expect-verify
make check: OK
identical to the checkout
```

`make check` passes again, including the six pinned tests from step 5. The
schema, the docs and the default render match the checkout. When you are done,
delete the copy:

```bash
rm -rf "$SANDBOX"
```

## Reference

### Naming

A rule id matches `^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`: lowercase words joined by
hyphens. The id becomes the public config key `rules.<id>`, so it is a
compatibility surface. The id must equal the slug of the source filename
(`rules/14-example-rule.md` gives `example-rule`). If you rename or renumber a
file and want to keep the old key, set `"id_pinned": true`; otherwise the
check fails with `id does not match source slug`. Removing or renaming a key
makes every config that sets it fail with `rules.<id>: unknown key` and exit
code 2, so treat that as a breaking change. The `cli` string must be exactly
`--set rules.<id>=true` or `=false`.

### Numbering

`number` is the two-digit prefix of the source filename, and the check fails
with `number '15' does not match source prefix '14'` when they differ.
Numbers are unique (`duplicate rule number '12'`). Loading order is the order
of the `rules` array in the catalog, not the number: rule 13 sits before rule
08 today. The ranges in use are 00 to 07, 09 and 13 for the required rules, 08
and 10 to 12 for optional rules, 14 to 29 reserved, and 30 to 38 for the design
domain. The comment under "Domain Rule Sets" in `AGENTS.md` records this. It
is prose that renders to nothing, so update it by hand when you take a number
from the reserved range.

### Source

`source` is a safe relative path to an existing file. Every file under
`rules/`, `agents/`, `skills/`, `templates/` and `.github/agents/` must be
registered exactly once, either as a rule source or as an asset source in the
catalog. Design rules live in `rules/design/`. `outputs` is validated for
safe, unique, non-empty paths. The renderer writes the rule to the same
relative path under `.ai-rules-generated/`.

### Applicability

`applicability` is a required sentence that says when the rule loads. It
appears in the `init` prompt as "Applies:" and in the docs. Keep it consistent
with the rule file's own "When It Applies" section. `section` is one of
`required`, `optional` or `domain`, and `group` is `core`, `optional` or
`design`. A rule in the `design` group follows the `domains.design` setting
(see Default) and is what turns the design material on or off.

### Default

A selectable rule has `"default": true`, `"default": false` or
`{"inherit": "<boolean key>"}`. The design rules use
`{"inherit": "domains.design"}`: they follow the group setting unless a
config sets the rule itself. `--print-config` shows that as
`inherited:domains.design`, and `generate --help` shows `(same as
domains.design unless set)`. The check rejects an inherit target that is not a
known boolean key, and any other default.

A rule that is not selectable is an invariant: it is always on, has no config
key and needs an `invariant_reason` instead of a default. Choosing the default
is a product decision. The default decides what existing consumers get on
their next `generate` (see Compatibility), and it decides which `AGENTS.md`
list the line belongs in: Available for `false`, Enabled for `true`.

### Dependencies

`requires` lists rule ids that must be on when this rule is on. The check
rejects unknown ids, a rule that requires itself, circular chains, and an
invariant that requires a selectable rule that defaults off. At run time,
selecting a rule while a selectable rule it requires is off stops before any
write:

```text
conflicting choices in the final selection
input: rules.example-rule, rules.human-copyable-outputs: conflicting choices: rules.example-rule=true (from cli) requires rules.human-copyable-outputs, but rules.human-copyable-outputs=false (from cli)
  fix:     set rules.human-copyable-outputs to true, or set rules.example-rule to false
```

This exits 2. Requiring an invariant, as `tdd-enforcement` does with
`validation-first`, never fails, because invariants are always on. Ordinary
Markdown links between rule files are not dependencies.

### Conflicts

`conflicts` lists rule ids that must not be on together. Selecting both stops
with `conflicting choices: rules.example-rule=true (from cli) cannot be
combined with rules.styleguide-overlays=true (from cli)` and exit code 2.
Conflicts are checked on the final selection, after the file, the answers and
`--set` are combined. No shipped rule uses `conflicts` today.

### Rendering and Conditional Markers

The renderer copies the rule file into the generated tree and filters the
`AGENTS.md` lists by the selection. Canonical Markdown stays readable by the
legacy flow because every marker is an HTML comment, and removing the markers
gives back the legacy text byte for byte. The markers are:

- `<!-- ai-rules:when key="K" -->` to `<!-- ai-rules:end -->` keeps a block
  only when condition `K` holds. `K` is `rules.<id>`, `skills`,
  `agents.implementer-cloud` or `any-design`, optionally negated with `!`.
- `<!-- ai-rules:line key="K" -->` at the end of a line keeps that line only
  when `K` holds.
- `<!-- ai-rules:region id="R" -->` to `<!-- ai-rules:endregion -->` replaces
  its body with computed text. The region ids are fixed in `render.py`.

Only four files carry markers: `AGENTS.md`, `agents/reviewer.md`,
`rules/09-git-and-publication-boundaries.md` and
`.github/agents/implementer-cloud.agent.md`. The static test
`test_marked_files_are_the_expected_ones` fails if another file gains one, and
every marker key must exist in the catalog. A `when` block cannot contain another
`when` or a region.

An optional rule's list line must agree with its catalog default. If it does
not, `generate` stops before writing. Putting the example line under
`**Enabled:**` while the catalog default is `false` gives:

```text
blocked: the legacy Optional Rules selection in .../AGENTS.md conflicts with the config; nothing was changed. Replacing the active route would silently change which optional rules apply:
  example-rule: the legacy Optional Rules list in AGENTS.md has it enabled, but the config (default) would make it off.
```

`dev check` does not catch this. Move the line to the list that matches the
default.

### Tests

For a rule, add or update:

- The pinned inventory in `tests/generator/static/test_catalog.py`: the lists
  of rule ids, the loading order, the rule and key counts and
  `EXPECTED_DEFAULTS`.
- The resolved-config fixtures in `tests/generator/fixtures/resolved/` and the
  scripted `init` sessions in `tests/generator/fixtures/wizard/`. A scripted
  session answers a fixed number of prompts, so a new selectable rule adds one.
- The golden rendered trees, only if the rendered output changes (below).
- The compatibility baseline (see Compatibility).

Run the full suite with `make test`. The Copy button tests in
`tests/generator/test_docs.py` drive a headless Chrome or Chromium with a
stubbed clipboard. Without a browser they skip locally and fail when `CI` is
set; `AI_RULES_TEST_BROWSER` selects the binary.

To regenerate the golden trees under
`tests/generator/fixtures/rendered/` after an intended change to generated
output:

```bash
generator/run.sh --python tests/generator/regen_rendered.py
git diff --stat tests/generator/fixtures/rendered
git diff tests/generator/fixtures/rendered
```

Review every changed line. Each one is a change to generated instructions that
consumers will see. The golden trees render the `default` and `vault` configs
only. An optional rule that defaults to off leaves them unchanged. A rule that
defaults to on, or any edit to a rule file, changes them.

### Docs

The settings reference is built from the catalog, so a new key needs no docs
edit. `make docs` builds it and the docs coverage tests in `make check`
require a section, an anchor, a data record and YAML, JSON and command
examples for every key. The built `_site/` is never committed. The Pages
workflow rebuilds it. Prose pages come from `generator/templates/docs/`.
Hand-written prose outside the catalog, such as the Optional Rules table in
the README and the file tree in the README, is not read by any tool, so update
it when you add a rule.

### Compatibility

The shipping defaults are pinned by the baseline fixtures in
`tests/generator/fixtures/baseline/` to the revision named in
`provenance.json`. Three constants in `tests/generator/baseline_extract.py`
hold the pin: `PINNED_REVISION` (the commit the fixtures are captured from),
`PINNED_TAG` (the release tag that resolves to that commit, or `None` when no
tag names it yet) and `PINNED_VERSION` (the version that commit's `.version`
carries). The pin started at release v0.13.7 and moves only with a visible
change the maintainers approved. Such a change takes two pull requests,
because its release tag does not exist until it merges:

1. In the pull request that makes the change: commit the change, then set
   `PINNED_REVISION` to that commit, `PINNED_TAG` to `None` and
   `PINNED_VERSION` to that commit's version. Run
   `python tests/generator/capture_baseline.py` after setting them: it
   captures `PINNED_REVISION` and copies `PINNED_TAG` into `provenance.json`.
   Say in the pull request that the baseline moved and why.
2. After the squash merge and its release: set `PINNED_REVISION` to the
   release commit, `PINNED_TAG` to the release tag and `PINNED_VERSION` to
   that version, and capture again. Until then the commit of step 1 is not in
   the history of `main`, and the tests that read the pinned revision skip
   there, as they do in any clone that lacks the commit.

The fixtures are captured from the pinned revision, independently of the
catalog, and `make check` compares them with the current tree: the rule list, the role prompts, the skills, the platform stubs and the
`AGENTS.md` lists. A change that moves them fails with:

```text
baseline fixture rules.json does not match the current checkout:
...
If this change to shipping defaults is intentional and approved, update the fixture and record the reason; otherwise revert.
```

Do not edit the fixtures to make the test pass. Changing a pinned default or
adding a rule to the baseline set is a decision for the maintainers.

The legacy `install.sh` and `setup.sh` commands keep their behavior and exit
codes, and `make install-test` exercises them. The generator never changes the
legacy flow, and the markers in canonical files keep the legacy text byte for
byte.

A default change is visible to existing consumers on their next `generate`: a
rule that turns on adds a file and a list line, and a rule that turns off
removes the previously generated, unmodified file. A consumer who wants to
keep the old behavior sets the key in `ai-rules.yaml`. For this reason, a new
optional rule defaults to off unless there is an approved reason.

### Deprecation

A rule can carry `"deprecated": {"since": "...", "replacement": "...", "note":
"..."}`. All three keys are required, and the check rejects anything else
that is not `null`. Today the field does three things and nothing more:

- The schema gets `"deprecated": true` on the key, which editors can show.
- The settings reference adds a `Deprecated:` sentence with the three values.
- The key keeps working. `--set rules.<id>=true` is accepted, the rule
  renders, and no warning is printed.

There is no removal timeline, no runtime warning and no migration helper. To
remove a deprecated rule, delete the entry; configs that still set it then
fail with `unknown key`.

### Migration

Every config file starts with `version: 1`. `version` is the config schema
version, set by `config_version` and the `version` setting in the catalog, and
it is independent of the release tag. A file with another value is rejected:

```text
ai-rules.yaml: version: unsupported version
  value:   2
  allowed: 1
  fix:     set 'version: 1'; this generator supports only that schema version
```

Adding a rule, a setting or a value does not need a new version, because an
omitted key takes its default. A new version is needed only for an
incompatible change to the config format: a removed or renamed key, a changed
meaning for an existing value, or a new required key. There is no migration
tool today. A version bump needs a catalog change, a new schema file name and
an upgrade path, and is a maintainer decision.

## Recover From Drift

Each check names the repair. These are the ones you will meet.

### Contributor Drift

| Symptom | Message | Repair |
|---------|---------|--------|
| Stale schema | `catalog check: stale schema: schemas/ai-rules.v1.schema.json does not match generator/catalog.json; run: python -m ai_rules_generator.dev schema --write` | `generator/run.sh --python -m ai_rules_generator.dev schema --write`, then commit the schema with the catalog change. |
| Unregistered rule file | `catalog check: unregistered source rules/15-stray.md: register it in generator/catalog.json` | Add a catalog entry for the file, or delete the file. |
| Stale golden tree | `default golden tree differs:` followed by a diff, then ``If the change is intended, run `generator/run.sh --python tests/generator/regen_rendered.py`, review the diff of tests/generator/fixtures/rendered/ and commit it; otherwise revert.`` | Run the command in the message, review `git diff tests/generator/fixtures/rendered`, commit it with the change. |
| Stale docs | `docs check: data/settings.json has a record for rules.example-rule that is not a catalog key (stale)`, plus one line for each section or example that no longer matches | `make docs`, then `generator/run.sh --python -m ai_rules_generator.dev docs --check --out _site`. |

For the golden tree, the reproduction is to add a line to
`rules/12-human-copyable-outputs.md` and run
`generator/run.sh --python -m unittest tests.generator.test_render`. For an
unregistered file, add `rules/15-stray.md` and run `dev check`. Do both in the
rehearsal copy.

After any repair, run `make check`, and `make test` before you open a pull
request.

### Consumer Drift

These apply to a repository that uses the generator, with `.ai-rules/` standing
in for the installed package.

Drift between the config and the files on disk. After a package update, a
config change or a hand edit:

```bash
.ai-rules/install.sh generate --check
```

It lists every difference, prints a `repair:` line, exits 1 and writes nothing.
Run `.ai-rules/install.sh generate --dry-run` to see the diffs, then
`.ai-rules/install.sh generate` to apply them. A clean check prints `ok:
generated files, managed blocks, links and manifest match the config`.

An edit to a generated file. The check reports:

```text
drift detected:
  .ai-rules-generated/rules/12-human-copyable-outputs.md: conflict - generated file was modified locally; edit outside managed content or delete it and rerun generate [blocked on apply]
```

`generate` refuses to overwrite it and exits 3 with `blocked: refusing to
write; nothing was changed.` Revert your edit, or delete the file, then run
`generate`. Put local guidance in your own files, not in the generated tree.

An edit inside a managed block. `CLAUDE.md`, the root `AGENTS.md` and
`.github/copilot-instructions.md` hold generated text between a pair of
markers:

```text
<!-- ai-rules:generated:begin id="claude" -->
...
<!-- ai-rules:generated:end id="claude" -->
```

Text outside the markers is preserved byte for byte, and text inside is
regenerated. An edit inside is reported as `edits within managed content in
CLAUDE.md: the region between the claude markers differs from what generate
wrote. Move your changes outside the markers (above the begin line or below
the end line), then rerun generate`, and `generate` exits 3 without writing.
Move the edit outside the markers and rerun it.

An interrupted run. `generate` journals its writes and applies them atomically
per file. If a run is killed, the next one finds `.ai-rules-generated/.apply-journal.json`.
`generate --check` reports `an interrupted generate left a journal`, and
`generate` finishes the job:

```text
notice: an interrupted generate was found; every path is in its before or after state, so it is being completed
```

If a path is in neither state, `generate` exits 3 and lists it. Inspect each
path with `git diff`, keep or discard the change by hand, delete the journal,
and rerun `generate`. A valid leftover journal is drift to `generate --check`
(exit 1) and is completed by `generate`; a journal that cannot be read or fails
validation makes `generate`, `generate --check` and `generate --dry-run` all exit
3 with instructions. To reproduce this in the rehearsal copy, run `generate`
against a throwaway consumer with the test hooks
`AI_RULES_FAIL_AFTER=3 AI_RULES_SKIP_ROLLBACK=1`, which are documented in
`generator/ai_rules_generator/apply.py`.

A missing environment. `generate` and `init` exit 3 and print the exact
command to create the environment. Run it once, with network access.
