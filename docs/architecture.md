# Architecture

This document describes Foreman as the code stands. The interfaces between the parts are specified in [contracts.md](contracts.md); this document explains how they fit together and why. The decisions behind the design are recorded in [adr/](adr/).

## Context and goals

Foreman is an assistant panel inside ERPNext Desk. A user asks a question in plain language; Foreman reads ERPNext records as that user and answers with figures it can trace to the records. When the user asks for a document, Foreman prepares it, ERPNext prices and validates it, and the user signs it off before anything is saved.

The goals, in order:

1. **Never go around ERPNext.** Every read and write runs as the signed-in user through the Frappe ORM, so ERPNext's roles, user permissions and validations decide what happens.
2. **No unattended writes.** The model can propose; only a person can sign off, and only drafts are created.
3. **Answers people can check.** Figures come from tool results, not from the model's memory, and every answer shows what was read.
4. **Run on a free model tier.** The build and the demo run on Google's free Gemini tier, so tools do the heavy lifting in one call and the model mostly phrases the result.
5. **Testable without a site.** The agent loop, the model clients and the arithmetic run under plain pytest.

## Components

```mermaid
flowchart TB
    subgraph browser["Browser: ERPNext Desk"]
        panel["Foreman panel<br/>Vue components, plain JS modules"]
    end
    subgraph backend["backend container: Frappe web worker"]
        api["foreman.api<br/>whitelisted endpoints"]
    end
    subgraph worker["queue-foreman container: RQ worker"]
        job["foreman.jobs.run_turn_job"]
        core["foreman.agent<br/>loop, registry, prompt<br/>no Frappe imports"]
        clients["Model clients<br/>Gemini, Anthropic, scripted"]
        tools["foreman.tools<br/>read, domain, write"]
        store["foreman.store<br/>FrappeStore"]
    end
    erp[("ERPNext doctypes<br/>MariaDB")]
    redis[("Redis<br/>queue, cache")]
    realtime["websocket container<br/>Socket.IO"]
    provider(["Model provider<br/>HTTPS, outbound only"])

    panel -- "POST send_message, confirm_action" --> api
    api -- "enqueue on queue 'foreman'" --> redis
    redis --> job
    job --> core
    core --> clients
    clients --> provider
    core --> tools
    core --> store
    tools -- "Frappe ORM, as the user" --> erp
    store --> erp
    store -- "live snapshot, stop flag" --> redis
    job -- "publish_realtime after commit" --> realtime
    realtime -- "foreman_event" --> panel
    api -- "confirm_action: rebuild, insert draft" --> erp
```

| Component        | Where                                                             | Responsibility                                                                                                                                                                                         |
| ---------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Panel            | `foreman/public/js/`                                              | Launcher row and `Ctrl+J`, drawer, streaming answer, activity line and trace, docket, receipt. Turn logic lives in plain modules (`turns.js`, `client.js`, `markdown.js`) so it can be tested in Node. |
| API              | `foreman/api.py`                                                  | Accepts a message, applies the limits, creates the session and turn rows, queues the turn. Signs off, discards and deletes drafts. Returns a session for display.                                      |
| Queue and worker | `foreman/jobs.py`, `docker/compose.yaml`                          | A dedicated RQ queue, `foreman`, served by its own worker container, so an answer never waits behind ERPNext's long jobs.                                                                              |
| Agent core       | `foreman/agent/`                                                  | The turn loop, limits, the provider-neutral client interface, the tool registry, the system prompt, event shapes and the pure sign-off rules. Imports nothing from Frappe.                             |
| Model clients    | `foreman/agent/openai_client.py`, `anthropic_client.py`, `llm.py` | Gemini through its OpenAI-compatible endpoint over `httpx`; Anthropic through the official SDK; a scripted client for tests and replay.                                                                |
| Tools            | `foreman/tools/`                                                  | Handlers that read and propose through the Frappe ORM. The arithmetic of the domain tools is in `domain.py`, which has no Frappe import.                                                               |
| Store            | `foreman/store.py`, `realtime.py`                                 | Writes sessions, turns, messages, actions and tool logs; keeps a live snapshot of a running turn in Redis; publishes events after commit.                                                              |
| Settings         | `foreman/settings.py`, Foreman Settings                           | Provider, model, key, limits, caps and the allowlists of record types and reports.                                                                                                                     |
| Site checks      | `foreman/checks/security.py`                                      | Permission and write-path checks run against the seeded site in one rolled-back transaction.                                                                                                           |

## The life of a question

```mermaid
sequenceDiagram
    autonumber
    participant P as Panel
    participant A as foreman.api
    participant Q as Worker (queue foreman)
    participant L as Agent loop
    participant M as Model
    participant T as Tool
    participant E as ERPNext ORM

    P->>A: send_message(client_ref, text, page)
    A->>A: role, length, hourly limit, session lock, busy check
    A->>E: insert session (first message) and turn, commit
    A-->>P: { session, turn }
    A->>Q: enqueue after commit
    Q->>L: run_turn as the user
    L->>L: context block: time, page, earlier outcomes
    L-->>P: turn_started
    L->>M: system prompt, tools, history, new message
    M-->>L: tool call get_project_health
    L-->>P: activity running "Checking project budgets and dates"
    L->>T: validate input, run handler
    T->>E: get_list Project, Task as the user
    E-->>T: rows the user may read
    T-->>L: display, key_facts, trace, refs
    L-->>P: activity done, with trace
    L->>M: tool result
    M-->>L: answer text (streamed)
    L-->>P: text_delta ...
    L->>E: store messages, finish turn, commit
    L-->>P: turn_completed (full text, refs, usage)
```

Points that are easy to miss:

- The system prompt is built once, when the session is created, and stored on it. Anything that changes between turns (the time, the page the user has open, what became of earlier proposals) goes into a `<foreman_context>` block at the start of that turn's message. The request prefix therefore stays byte-identical for the whole session, which keeps the provider's prompt cache warm.
- Events are published only after the rows they describe are committed, and each carries a sequence number. A panel that reconnects or misses an event calls `get_session`, draws the snapshot and applies only later events.
- Only completed turns are replayed to the model. A stopped or failed turn stays in the database for the audit trail but never reaches the model again, so a crashed worker or a half-streamed answer cannot corrupt the history. The next context block tells the model the previous turn ended early.

## The life of a write

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant P as Panel
    participant L as Agent loop
    participant W as Write tool
    participant A as foreman.api
    participant E as ERPNext

    U->>P: Order 2,000 M20 x 60 bolts from our usual supplier
    P->>L: (turn as above)
    L->>W: propose_purchase_order(lines, supplier?)
    W->>E: may this user create a Purchase Order? allowlist? hard list?
    W->>E: resolve item, supplier, rate, warehouse, dates, GST in code
    W->>E: insert in a savepoint under a throwaway name, then roll back
    E-->>W: validated lines, taxes, totals
    W->>E: store Foreman Action (Pending, payload, hash, preview)
    W-->>L: action_id, "waiting for sign-off"
    L-->>P: action_proposed (the docket)
    U->>P: Create draft purchase order
    P->>A: confirm_action(action, payload_hash)
    A->>A: lock the action row: pending, not expired, same user
    A->>E: rebuild from the stored input as the user, with today's data
    A->>A: hash must match; otherwise refuse as "changed", naming what moved
    A->>E: insert draft in a savepoint, compare with the validated digest
    A->>E: commit status Executed with the draft's name and creation time
    A-->>P: action_updated (receipt with document chip)
    U->>P: Discard draft (optional)
    P->>A: discard_draft(action)
    A->>E: delete only if still the same untouched draft and the user may delete
```

- **Propose.** A write tool checks the user's create permission first, then Foreman's allowlist, then a hard list in code (`CREATABLE` in `foreman/agent/actions.py`: Purchase Order, Quotation, Material Request, Task, Comment). It fills every default in code and lets ERPNext validate the document inside a savepoint that is always rolled back. The dry run inserts under a throwaway name, so no naming series moves.
- **Docket.** The panel shows what will be saved: party, dates, warehouse, lines, taxes and totals as ERPNext computed them, plus "Assumed" lines for every value the server filled in (the rate and where it came from, the required-by date and the lead time it came from). The model never supplies a total.
- **Sign-off and re-validation.** `confirm_action` takes a row lock, checks the action is pending, unexpired and the caller's own, and rebuilds the document from the stored input, as the user, with current prices and defaults. If the rebuilt payload's hash differs, nothing is written and the user is told what moved, for example a rate. After the insert it compares the saved document with the digest from the dry run and rolls back on any difference.
- **Draft.** The document is inserted as a draft with the user's own permissions; nothing is submitted. Tasks and comments, which ERPNext does not submit, are saved as ordinary records.
- **Receipt and undo.** The docket folds into a receipt with the document chip. "Discard draft" deletes it only while it is the same document Foreman created, unchanged since, still a draft, and only with the user's own delete permission.
- **Exactly once.** A second sign-off answers from the locked row and never creates a second document. A newer proposal in the same session supersedes a pending one; pending proposals expire after 30 minutes.

## The agent core

`foreman/agent/` imports nothing from `frappe`; a unit test scans every file for a Frappe import, including lazy ones. Everything the loop needs from the site arrives through two protocols, `Store` and `LLMClient`, and a tool registry whose handlers are plain callables.

- **Provider-neutral client.** `LLMClient.stream_turn` takes the system prompt, the messages, the tool schemas and callbacks for text, reset and stop, and returns an `AssistantTurn` with text, tool calls, a normalised stop reason, token usage and the provider's raw message. The raw message is stored byte for byte and replayed verbatim, which Gemini requires for its thought signatures on tool calls.
- **Tool registry.** Each tool has a name, a description written for the model, a Pydantic input model (with `extra="forbid"`), a kind (`read` or `write`) and a present-tense activity line. The registry validates input before the handler runs and turns validation failures and unknown names into error results the model can recover from. Every user gets the same tools in the same order; permissions are enforced inside the handlers, never by hiding tools, so the request prefix never varies. A fingerprint of the tool schemas is pinned on the session, and a changed tool set closes old sessions.
- **Limits.** Defaults from Foreman Settings: 12 tool rounds per turn, a 90-second deadline, 500,000 tokens per turn (cache reads excluded), 40 completed turns per session, 30 messages per user per hour and 4,000 characters per message. Proposals are capped at 20 lines, 100,000 per line, $500,000 per document and 10 per session, with one proposal per answer.
- **Retries.** Clients turn off their libraries' own retries and use `foreman/agent/retry.py`: at most two retries, only before any text has reached the user, never a wait over 60 seconds, and only when at least 10 seconds of the deadline would remain. A daily quota is not retried; the turn ends at once with the time the quota resets.
- **Stop.** `stop_turn` sets a flag in Redis that the loop and the client check between stream events and during waits. Every way a turn can end early has its own code (`stopped`, `timeout`, `tool_limit`, `token_limit`, `truncated`, `refused`, `model_unreachable`, `rate_limited`, `not_configured`, `internal`), and the Frappe side turns the code into a message that says what to do next.

## Tools

Sixteen tools, all registered for every user:

| Kind         | Tools                                                                                                                                                | Purpose                                                                                                           |
| ------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Generic read | `search_records`, `list_records`, `get_record`, `run_report`                                                                                         | The long tail: any allowlisted record type or report, at most 50 rows, declared fields only, with the total count |
| Stock        | `get_stock_levels`                                                                                                                                   | Stock of one item by warehouse                                                                                    |
| Domain       | `check_bom_shortage`, `get_project_health`, `get_overdue_receivables`, `get_purchase_orders_due`, `get_reorder_status`, `get_purchase_price_history` | One demo question answered in one call                                                                            |
| Write        | `propose_purchase_order`, `propose_quotation`, `propose_material_request`, `add_task`, `add_comment`                                                 | Proposals for sign-off; none writes                                                                               |

**Why domain tools exist.** The first version of Foreman had only the generic tools. Asked "Which projects are over budget or running late?", the free Gemini Flash-Lite model listed Project records and compared one cost field with the estimate. ERPNext keeps project cost in three fields (costing from timesheets, purchase cost and consumed material cost), so the answer was wrong, and confidently so. `get_project_health` now sums the three fields, compares the open projects' expected end dates with today in the site's time zone, counts overdue tasks and returns a four-column table and a few sentences with every figure written out. The model copies them. On the seeded site the answer is two flagged projects of four open: Coastal Distribution Centre $18,737 over its $226,000 estimate and 14 days late, Harbour Warehouse within budget but 6 days late. The same change made each demo question cost about two model requests instead of several.

The lesson generalises: a small model is good at choosing a tool and phrasing a result, and poor at joining records and doing sums. Domain tools return a `display` table (at most four columns and eight rows of pre-formatted strings) and up to eight `key_facts`, and keep raw rows out of the model's context. All of their arithmetic is in `foreman/tools/domain.py`, without Frappe, and is unit-tested. Each domain tool names what it left out and why: the user's ERPNext permission, or Foreman's settings.

## Permission model

- **Runs as the user.** A turn's job runs as the user who sent the message. Tools read through `frappe.get_list` and permission-checked document loads, and never set `ignore_permissions` on ERP data, so role permissions, permission levels on fields and user permissions (row-level restrictions such as "this user sees only project PROJ-0003") apply. Writes are inserted as the user, with ERPNext's validations.
- **Allowlists.** Foreman Settings lists the record types (25 by default) and reports (7) Foreman may read. Creating needs a separate flag on the record type's row and the type must be on the hard list in code. Writes are off after `bench migrate`; the demo seed turns them on for the five creatable types. Communication and Email Queue can never be allowlisted.
- **Field and query safety.** Fields and filters are checked against the record type's metadata and the user's permission level; anything that is not a plain field name (a dotted name, a backtick, a function, `*`) is refused.
- **Foreman User role.** Holding it lets a user open the panel and read their own sessions, turns, actions and tool logs. It grants no ERP access. A System Manager reads everyone's logs and the stored messages and edits Foreman Settings.
- **What Foreman can never do.** Submit, cancel, amend or delete a document (other than discarding its own untouched draft at the user's click), post a payment or journal, send email or messages, read Foreman's own message store or settings through its tools, or write anything without a sign-off.

On the seeded site this means the shop floor supervisor (Manufacturing User and Stock User) gets stock and buildability answers but is refused overdue receivables and project health, and gets price history without current price list rates.

## Data stored and audit

Eight doctypes in the Foreman module:

| Doctype                                         | Holds                                                                                                     |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| Foreman Settings                                | Provider, model, effort, key (a Password field), limits, caps                                             |
| Foreman Allowed DocType, Foreman Allowed Report | The allowlists (child tables of the settings)                                                             |
| Foreman Chat Session                            | One conversation: user, provider and model pinned for life, system prompt, tool fingerprint, token totals |
| Foreman Chat Turn                               | What the panel shows for one question: text, activity, refs, status, error, timings, tokens               |
| Foreman Chat Message                            | What the model was sent and returned, including the provider's raw form; System Manager only              |
| Foreman Action                                  | Each proposal: payload, hash, preview, status, who decided and when, the document written                 |
| Foreman Tool Log                                | Each tool call: user, input, summary, outcome, rows, duration                                             |

Foreman Action and Foreman Tool Log are the audit trail: every read, proposal, decision and write, with who and when. Only Foreman's own code writes these rows; inserting, editing or deleting them through Desk or the REST API is refused, for Administrator too. Unexpected errors also go to ERPNext's Error Log.

**Byte-exact storage, escaped display.** Every field holding text a user or the model wrote, or JSON, is of fieldtype Code with the XSS filter off. Code is stored as written, so a provider's raw message round-trips exactly, and Desk escapes Code on display in the form, list and report views. Long Text and JSON fields are not used for these, because Desk shows them as HTML in list and report views. In the panel, answers go through an escape-first Markdown renderer and then DOMPurify (see [ADR 0009](adr/0009-escape-first-markdown-renderer.md)).

## Security considerations

| Concern                              | How it is handled                                                                                                                                                                                                                                                                                                                     |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Prompt injection through ERP records | The system prompt states that tool results are data and that only the user's request may lead to a proposal. The real control is structural: no tool writes, sign-off needs the user's click, and the server rebuilds what is signed off. The worst an injected instruction can do is put a misleading proposal in front of the user. |
| Injection through the context block  | Values written into `<foreman_context>` have `<` and `>` removed so a record name cannot close the block.                                                                                                                                                                                                                             |
| Cross-site scripting                 | Model and user text is escaped by the renderer, sanitised by DOMPurify with the renderer's own allowlist, and links survive only when they point inside Desk. Stored text is escaped by Desk. The panel harness has a `hostile-text` scenario that puts raw HTML in every field.                                                      |
| Tampered or replayed sign-offs       | The panel sends back the docket's hash; the server checks it, rebuilds the document and compares again after the insert. Only the user the action was proposed to may decide it; anyone else gets `not_found`.                                                                                                                        |
| Keys                                 | The provider key lives in Foreman Settings (an encrypted Password field) or in an environment variable that Compose passes only to the web backend and the Foreman worker. Errors carry no key or request headers. `docker/.env` is ignored by git, and CI runs a secret scan.                                                        |
| Abuse and cost                       | 30 messages per user per hour, the per-turn token ceiling, the round limit and the session cap.                                                                                                                                                                                                                                       |
| Data leaving the site                | The system prompt, the user's messages and tool results go to the model provider. Nothing else does.                                                                                                                                                                                                                                  |

**The site security check.** `bench --site foreman.localhost execute foreman.checks.security.run` runs 81 checks against the seeded site in one transaction that is rolled back, with commits blocked. It covers: the supervisor refused sales invoices through every generic tool and the receivables report; each domain tool for the supervisor, the purchasing officer and the project manager; price list rates hidden from the supervisor; a user permission limiting the project manager to one project; a narrowed allowlist; unsafe field names in columns, filters and sorting; record types and reports outside the allowlists; another user's sessions, turns, actions and logs; Foreman User unable to read messages or settings; Administrator unable to insert, edit or delete log rows; and on the write path, refusals before any proposal, dry runs that save nothing and leave naming series alone, tampered and replayed hashes, double sign-off, expiry, supersession, one proposal per answer, submitted documents never deleted, and no tool that confirms, submits or deletes. It is part of verifying every change before merge.

## Model strategy

- **Today: Gemini on the free tier.** The default provider is `gemini` with `gemini-3.5-flash-lite` at low effort, through Google's OpenAI-compatible endpoint. The free tier allows 15 requests a minute and 500 a day for this model. A recorded purchase order turn on the seeded site took 4.2 seconds end to end: two tool calls, 9,538 uncached input tokens plus 4,033 read from cache, and 372 output tokens. Cost on the free tier is nothing.
- **Anthropic as a settings switch.** Setting the provider to `anthropic` uses the official SDK with streaming, adaptive thinking with summaries (so events keep arriving while the model thinks), prompt caching on the stable prefix and server-side fallback on a policy decline. The client is unit-tested against stubs; it has not been run against the live API in this project. At November 2026 list prices, a turn like the one above would cost roughly 5 US cents on Claude Opus 5.5 and about 2 cents on Claude Sonnet 5.5. That is a floor: tokenisers differ, and thinking is billed as output.
- **Scripted provider.** `scripted` plays recorded replies and calls no model. The unit tests use it, and on the site it serves as a replay mode. Without a script in the site config it answers a 310UB40 stock question with one tool call and anything else with a fixed note; a scripted replay of the whole demo is open work (#33).
- **Other endpoints.** `openai_compatible` with a base URL covers other hosted providers and a local model server.
- **What changes with a stronger model.** The design does not depend on the model being weak, but several choices exist because it is: the domain tools, the pre-formatted figures, the narrow prompt rules about tables and units. A stronger model would handle off-script questions through the generic tools far better, chain more steps in one turn and need fewer guard rails in the prompt. The permission model, the sign-off, the audit trail and the escaping stay exactly as they are, because they do not rely on the model behaving.

A session pins its provider and model when it starts; changing either in settings closes open sessions with a message to start a new one, because the stored history may not be valid for another provider.

## Testing

| Level                     | What it covers                                                                                                                                                                            | Count today               | Where it runs                     |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------- | --------------------------------- |
| Unit tests without Frappe | Agent loop, limits, retries, events, both model clients (against a fake server and stubs), prompt, registry, domain arithmetic, sign-off rules, demo data tables and seed plan            | 666 tests                 | Locally and in CI                 |
| Stubbed Frappe tests      | Tool and write handlers against a stand-in Frappe holding a small copy of the demo data: permission before any read, rollback, tampered hash, price change, totals mismatch, single write | Included in the 666       | Locally and in CI                 |
| JavaScript tests          | Turn state, server-call recovery, Markdown renderer (including a fuzz test and timing tests that keep rendering linear), routes, docket formatting                                        | 121 tests                 | Node 24, locally and in CI        |
| Panel harness             | The real built panel against recorded event sequences in 22 scenarios, including hostile text, failures and recovery                                                                      | Screenshot review         | Locally, in a throwaway container |
| Site checks               | `foreman.checks.security.run` against the seeded site                                                                                                                                     | 81 checks                 | Before every merge                |
| Live tests                | Four opt-in tests against the Gemini API, plus live rehearsal of the demo prompts as the right users                                                                                      | Rationed by the free tier | On demand                         |

Commands: `uv run --python 3.14 --with pytest==9.2.0 pytest -q` and `node --test "tests/js/*.test.mjs"`. CI also runs Ruff, Prettier on the panel code and a secret scan. There are no integration tests in CI against a real bench; the site checks and live rehearsal fill that role by hand.

## Deployment and what production would need

Today the whole stack runs on one machine with Docker Compose: MariaDB 11.8, two Redis instances, the Frappe web backend, the realtime server, nginx published on 127.0.0.1:8080, a scheduler and three workers (short, long, and Foreman's own). The `foreman` app and its built assets are baked into the image, and the first start creates the site and seeds the demo data.

A production rollout would need, at least:

- TLS, a real host name and single sign-on.
- Backups with tested restores, monitoring and tracing of turns and model calls, and alerting on failed turns.
- A paid model tier with a data-processing agreement, a decision on where prompts may be processed, and a fallback provider.
- Per-role tool policies and allowlists agreed with the business, not the demo's defaults.
- Load testing of the worker queue and a sizing of workers for concurrent turns.
- Server-side PDFs working (#27), and an upgrade path tested against each ERPNext minor release.
- A comparison with alternatives before owning this code long term: Frappe 16 ships its own agent framework (Flow) in the same image, and community projects expose ERPNext to assistants. I have confirmed Flow is present but have not evaluated it.

## Known limits

- The free model is weak outside the domain tools: questions that need several generic queries joined together are less reliable.
- "M20 bolts" matches two items, so a purchase order request worded that way needs a second turn (#33).
- No update or submit tools exist yet; the action shape supports them, but Foreman only creates.
- The demo data is dated from the day of the seed, so "overdue" and "late" figures drift by a day each day after it.
- The scripted replay covers one question until the demo replay lands (#33).
- PDF downloads fail on the Compose stack (#27).
- A session holds at most 40 answers, and history is never summarised: a long conversation has to be restarted.
