# 0007. An own queue and worker for turns

Status: accepted

## Context

A turn can take tens of seconds. Running it in a web request would hold a web worker for that long. ERPNext's own long queue carries reposts, imports and reports that can run for minutes, and an answer queued behind them would look broken.

## Decision

`send_message` stores the turn and enqueues it, after commit, on an RQ queue named `foreman`, served by a dedicated `queue-foreman` worker container. The job runs as the sending user, re-checks that its turn is still the session's running turn, and streams events over Frappe's realtime channel after each commit. The job timeout is the turn deadline plus 45 seconds, below the 60 seconds after which a stuck turn is treated as dead.

## Consequences

- Answers never wait behind ERPNext's jobs, and web workers stay free.
- Only the web backend and this worker receive the model key.
- One more container to run and size; concurrent turns are limited by the worker count.
