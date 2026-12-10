# 0010. Replay mode: scripted words, real tool calls

Status: accepted

## Context

The demo runs on a free model tier with a daily cap, over a network I do not control. If the model is unavailable on the day, the demo still has to show the permissions, the docket and the audit trail. A video shows them but cannot answer a question from the room, and a fully recorded conversation would show the figures of the day it was recorded and skip the permission checks.

## Decision

Replay mode scripts only the model's side. `foreman/demo/data/replay.json` holds, for each demo prompt, a few phrasings, the tool calls to make and the words around the results, with placeholders that quote the tool result. The tools run for real as the signed-in user, so permission refusals, figures and dockets are today's, and sign-off goes through the same path. Matching is loose on wording but strict on numbers and codes, needs each prompt's own words, and never matches a negation; anything else gets a fallback answer.

The switch lives in site config (`foreman_replay`, set by `bench foreman-replay on|off|status`), not in Foreman Settings, so restoring the database snapshot never turns it on or off. While it is set, `load_config` returns provider `scripted` and model `replay`.

## Consequences

- The demo can run with no network and no quota, and still shows the supervisor being refused.
- Only the scripted prompts get real answers; off-script questions get the fallback.
- Nothing in the panel says an answer was replayed; the operator sees it in `foreman-replay status` and `logs/foreman.log`. When I use it in a demo, I say so.
- Switching ends an open conversation at its next message, so a new conversation is needed after switching. Making the switch take effect at once is open work (#39).
