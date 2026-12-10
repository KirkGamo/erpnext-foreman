# Architecture decision records

Short records of the decisions that shaped Foreman. Each gives the context, the decision and its consequences.

| Record                                             | Decision                                                                      |
| -------------------------------------------------- | ----------------------------------------------------------------------------- |
| [0001](0001-frappe-app-inside-desk.md)             | A Frappe app inside Desk rather than a separate service                       |
| [0002](0002-agent-core-without-frappe.md)          | An agent core free of Frappe imports                                          |
| [0003](0003-provider-neutral-model-client.md)      | A provider-neutral model client, Gemini on a free tier, Anthropic as a switch |
| [0004](0004-domain-tools-for-a-small-model.md)     | Domain tools over generic queries for a small model                           |
| [0005](0005-confirmed-writes-as-drafts.md)         | Confirmed writes as drafts only, re-validated at sign-off                     |
| [0006](0006-byte-exact-storage-escaped-display.md) | Text stored byte-exact and escaped on display                                 |
| [0007](0007-own-queue-and-worker.md)               | An own queue and worker for turns                                             |
| [0008](0008-idempotent-seed-with-snapshot.md)      | Demo data as an idempotent seed with snapshot and reset                       |
| [0009](0009-escape-first-markdown-renderer.md)     | An escape-first Markdown renderer with DOMPurify behind it                    |
| [0010](0010-replay-mode-with-real-tools.md)        | Replay mode: scripted words, real tool calls                                  |
| [0011](0011-read-tools-as-an-mcp-server.md)        | The read tools as a stateless MCP server, authenticated by the user's API key |
| [0012](0012-changing-drafts-foreman-prepared.md)   | Changing drafts Foreman prepared, with the draft's modified time signed off   |
