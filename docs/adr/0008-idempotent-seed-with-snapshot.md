# 0008. Demo data as an idempotent seed with snapshot and reset

Status: accepted

## Context

The demo needs a lived-in site: six months of trading, projects in trouble, a shortage, overdue invoices. Building it takes several minutes, and rehearsals change the data.

## Decision

The seed is a list of steps, each of which creates only what is missing, with history dated back from the day it runs and fixed random seeds. A final step checks the story the demo relies on and fails the seed if any part is missing. After a seed that changed something, a database snapshot is saved on the sites volume; `foreman-reset` restores it in about 30 seconds and refuses on any site not marked as the demo site.

## Consequences

- A fresh stack seeds itself once; rehearsals reset in seconds instead of re-seeding.
- Dates such as "overdue by more than 30 days" are fixed on the seed day, so the figures drift after it and the reset warns when the snapshot is a week old.
- Seed steps added later only run on an existing site when `foreman-seed` is run by hand.
