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

{{allowed}}

## Prohibited

{{prohibited}}

## Other people's and concurrent edits

- Edits by other people and edits made while you work stay intact.
- Never revert, reformat or clean up content you were not asked to change.
- Read-only inspection must not change repository state.

## Required evidence

{{evidence}}

## Credential work

This route never covers credential work. Secret setup is human-run: initial setup, key issuance, grants and retries belong to the human operator. Rotation or revocation of an existing credential can be delegated only by explicit owner instruction for that operation, target and environment, and urgency alone confers no authority. If the request involves creating, provisioning, rotating, revoking or otherwise administering a secret, stop and say what is needed. Never ask for values or put them in instructions. Ordinary requested text edits are unaffected.

## When the request needs more than this route allows

If the request needs something this route prohibits (a commit, a pull request, a remote write or a workflow file), stop and say what is needed. Do not switch routes and do not fall back on your own.

## Limits

- This route grants no publication authority. Publication stays governed by Rule 09.
- Generated instructions alone cannot enforce Git permissions. Stricter platform or adapter limits still apply.
- Do not load roles, skills or the standard workflow for this task. They require files and commits that this route prohibits.
