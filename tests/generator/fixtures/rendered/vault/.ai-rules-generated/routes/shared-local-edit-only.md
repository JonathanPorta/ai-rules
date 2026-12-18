# Route: Shared Checkout, Edit Only

This file is complete. It loads no other instruction file. [The dispatcher](../AGENTS.md) sent you here because you are working in the active checkout shared with a person or a sync tool such as Obsidian.

Edit the requested text in place and stop. The sync tool owns automatic commits and sync.

## Steps

1. Read only the context relevant to the request.
2. Plan the intended edit: which file or files, and which lines.
3. Re-read each file immediately before you write to it. Change only the requested text, in the requested file or files, in place.
4. Verify the edit in place by re-reading the edited region.
5. Report the changed notes in your response, then stop.

## Allowed

- Read only the context relevant to the request.
- Edit only the requested text, in the requested file or files, in place.
- Inspect the repository read-only (status, log, diff) when it helps; inspection must not change repository state.
- Report the changed notes in your response, then stop.
- Ask one targeted question when the request is unclear.

## Prohibited

- Do not touch unrelated content: no reformatting, reordering, renaming, link fixes or cleanup beyond the request.
- Do not create task files.
- Do not create or update session-state files.
- Do not create PRD files.
- Do not create any other workflow artifact of your own, such as plans, scratch notes or checklists. Files the request asks you to change are not workflow artifacts.
- Do not stage changes.
- Do not commit.
- Do not create a branch.
- Do not switch branches.
- Do not run checkout.
- Do not stash.
- Do not reset.
- Do not pull.
- Do not merge.
- Do not rebase.
- Do not push.
- Do not force-push.
- Do not open a pull request.
- Do not update a pull request.
- Do not write to the default branch.
- Do not merge a pull request.
- Do not load role profiles.
- Do not load skills.
- Do not load the standard authoring workflow.

## Other people's and concurrent edits

- Edits by other people and edits made while you work stay intact.
- Never revert, reformat or clean up content you were not asked to change.
- Read-only inspection must not change repository state.

## Required evidence

- Re-read the edited region after writing and confirm it holds the requested change.
- Report each changed file and the exact change.
- State that nothing else was touched.

## Credential work

This route never covers credential work. Secret setup is human-run: initial setup, key issuance, grants and retries belong to the human operator. Rotation or revocation of an existing credential can be delegated only by explicit owner instruction for that operation, target and environment, and urgency alone confers no authority. If the request involves creating, provisioning, rotating, revoking or otherwise administering a secret, stop and say what is needed. Never ask for values or put them in instructions. Ordinary requested text edits are unaffected.

## When the request needs more than this route allows

If the request needs something this route prohibits (a commit, a pull request, a remote write or a workflow file), stop and say what is needed. Do not switch routes and do not fall back on your own.

## Limits

- This route grants no publication authority. Publication stays governed by Rule 09.
- Generated instructions alone cannot enforce Git permissions. Stricter platform or adapter limits still apply.
- Do not load roles, skills or the standard workflow for this task. They require files and commits that this route prohibits.
