# 0006. Text stored byte-exact and escaped on display

Status: accepted

## Context

Foreman stores user messages, model answers, tool inputs and provider replies. Replies must replay exactly, or the provider rejects the next request. Frappe sanitises HTML on save for most text fields, which would alter stored bytes, and Desk renders Long Text and JSON fields as HTML in list and report views, where model or user text could inject markup.

## Decision

Every field holding text a user or the model wrote, or JSON, is of fieldtype Code with the XSS filter off. Code is stored as written and Desk escapes it on display in forms, lists and reports. Short identifiers stay Data, which Frappe sanitises and escapes. In the panel, text is escaped by the renderer (ADR 0009).

## Consequences

- Provider replies round-trip exactly, and the audit shows exactly what was said.
- Nothing stored can execute in Desk, whichever view shows it.
- Every new text field on these doctypes must follow the rule; review has to check it.
