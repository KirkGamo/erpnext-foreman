# 0002. An agent core free of Frappe imports

Status: accepted

## Context

The turn loop, model clients, limits and retries are the riskiest code and the hardest to test inside a running site. Frappe tests need a bench and a database, which makes them slow and keeps them out of CI.

## Decision

`foreman/agent/` imports nothing from `frappe`. It works against two protocols, `Store` and `LLMClient`, and a registry of plain handler callables. The Frappe side (`store.py`, `jobs.py`, `tools/`) implements them. A unit test scans the package and fails on any Frappe import, including lazy ones. The arithmetic of the domain tools lives in `tools/domain.py` under the same rule.

## Consequences

- The loop, both model clients and the domain arithmetic run under plain pytest in CI, in seconds.
- Every failure path (stop, timeout, limits, refusals, rate limits) is tested with a scripted client and an in-memory store.
- Some code is duplicated at the boundary, such as translating failure codes into messages on the Frappe side.
