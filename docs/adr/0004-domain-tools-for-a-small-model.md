# 0004. Domain tools over generic queries for a small model

Status: accepted

## Context

With only generic tools (search, list, get, report), the free Flash-Lite model answered "which projects are over budget" by comparing one cost field with the estimate. ERPNext keeps project cost in three fields, so the answer was wrong. It also spent several requests per question on a tight daily allowance.

## Decision

Each headline question has a domain tool that answers it in one call: stock shortage for a build, project health, overdue receivables, purchase orders due, reorder status and purchase price history. The tools do every join and sum in code and return a `display` table of pre-formatted strings and a few `key_facts`; raw rows stay out of the model's context. The generic tools remain for the long tail.

## Consequences

- The demo questions cost about two requests each and the figures are computed and unit-tested, not generated.
- Each new kind of question needs a tool; off-script questions fall back to generic queries, where the small model is weaker.
- A stronger model could use the generic tools more, but the domain tools would still be cheaper and easier to audit.
