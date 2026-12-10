# 0007. An own queue and worker for turns

Status: accepted

## Context

A turn can take tens of seconds. Running it in a web request would hold a web worker for that long. ERPNext's own long queue carries reposts, imports and reports that can run for minutes, and an answer queued behind them would look broken.

## Decision

`send_message` stores the turn and enqueues it, after commit, on an RQ queue named `foreman`, served by a dedicated `queue-foreman` worker container. The job runs as the sending user, re-checks that its turn is still the session's running turn, and streams events over Frappe's realtime channel after each commit. The job times out 45 seconds after the turn's deadline, which is before `send_message` would treat a turn still marked as running as dead (60 seconds after the deadline).

## Consequences

- Answers never wait behind ERPNext's jobs, and web workers stay free.
- Compose can give the model key to the web backend and this worker only; ERPNext's other workers never see it.
- One more container to run and size; concurrent turns are limited by the worker count.
