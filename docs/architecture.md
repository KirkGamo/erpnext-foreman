# Architecture

This document describes Foreman as the code stands. The interfaces between the parts are specified in [contracts.md](contracts.md); this document explains how they fit together and why. The decisions behind the design are recorded in [adr/](adr/).

## Context and goals

Foreman is an assistant panel inside ERPNext Desk. A user asks a question in plain language; Foreman reads ERPNext records as that user and answers with figures it can trace to the records. When the user asks for a document, Foreman prepares it, ERPNext prices and validates it, and the user signs it off before anything is saved.

The goals, in order:

1. **Never go around ERPNext.** Every read and write runs as the signed-in user through the Frappe ORM, so ERPNext's roles, user permissions and validations decide what happens.
2. **No unattended writes.** The model can propose; only a person can sign off. Orders, quotations and requests are created as drafts; tasks and comments, which ERPNext does not submit, as ordinary records.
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
        clients["Model clients<br/>Gemini, Anthropic, scripted, replay"]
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

| Component        | Where                                                                          | Responsibility                                                                                                                                                                                                                                                                               |
| ---------------- | ------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Panel            | `foreman/public/js/`, `foreman/foreman/page/foreman/`                          | Launcher row and `Ctrl+J`, a resizable drawer and a full page with the user's conversations, streaming answer, activity line and trace, docket, receipt. Turn logic lives in plain modules (`turns.js`, `client.js`, `sessions.js`, `layout.js`, `markdown.js`) so it can be tested in Node. |
| API              | `foreman/api.py`                                                               | Accepts a message, applies the limits, creates the session and turn rows, queues the turn. Signs off, discards and deletes drafts. Returns a session for display.                                                                                                                            |
| Queue and worker | `foreman/jobs.py`, `docker/compose.yaml`                                       | A dedicated RQ queue, `foreman`, served by its own worker container, so an answer never waits behind ERPNext's long jobs.                                                                                                                                                                    |
| Agent core       | `foreman/agent/`                                                               | The turn loop, limits, the provider-neutral client interface, the tool registry, the system prompt, event shapes and the pure sign-off rules. Imports nothing from Frappe.                                                                                                                   |
| Model clients    | `foreman/agent/openai_client.py`, `anthropic_client.py`, `llm.py`, `replay.py` | Gemini through its OpenAI-compatible endpoint over `httpx`; Anthropic through the official SDK; a scripted client for tests; a replay client that answers the demo prompts from a script.                                                                                                    |
| Tools            | `foreman/tools/`                                                               | Handlers that read and propose through the Frappe ORM. The arithmetic of the domain tools is in `domain.py`, which has no Frappe import.                                                                                                                                                     |
| Store            | `foreman/store.py`, `realtime.py`                                              | Writes sessions, turns, messages, actions and tool logs; keeps a live snapshot of a running turn in Redis; publishes events after commit.                                                                                                                                                    |
| Settings         | `foreman/settings.py`, Foreman Settings                                        | Provider, model, key, limits, caps and the allowlists of record types and reports.                                                                                                                                                                                                           |
| Site checks      | `foreman/checks/security.py`                                                   | Permission and write-path checks run against the seeded site in one rolled-back transaction.                                                                                                                                                                                                 |

### Drawer and full page

Foreman has two surfaces in Desk: the drawer, which opens beside any page, and the full page at `/desk/foreman`, which lists the user's conversations (`list_sessions`, contracts 5.3) beside the one open. Each conversation has its own address, `/desk/foreman/<session>`, so it can be bookmarked, reloaded or opened from Back and Forward.

- **One Desk page.** The full page is a standard Page doctype shipped in the app (`foreman/foreman/page/foreman/`), restricted to Foreman User, so Desk's own page permission check, sidebar and breadcrumbs apply. Its script only calls into the panel bundle, because Desk caches page scripts in the browser. A separate Frappe UI app was rejected because it could not share the drawer's store and would carry its own bundle; a page registered only in JavaScript has no role check; a website page loses Desk around it.
- **One conversation, one surface.** The drawer and the page share one store and one client, so there is only ever one copy of a conversation and one stream of its events. While the full page is shown, the drawer is closed and its contents are not rendered, so there is one composer and no duplicate element ids. `Ctrl+J` and the launcher focus the page's composer instead of opening the drawer. The drawer's expand control opens the page on the drawer's conversation; the page's "Open in side panel" goes back to the last Desk page the user was on (kept for the browser tab in session storage) with the drawer open on the same conversation.
- **No page context on the full page.** The full page is not "looking at" a record, so it shows no context chip and sends no page with a message. A question about a record is asked from the drawer on that record.
- **Switching conversations** opens the chosen one from `get_session`. A turn still running in the conversation left behind keeps running on the server and is shown when that conversation is opened again; "New conversation" still stops it, as in the drawer. A conversation id that is not the user's shows "That conversation isn't available" and nothing of it. Text typed but not sent is kept per conversation in the shared store, so it survives the switch between the drawer and the page and between conversations. While the page is not shown it makes no requests: its list is refreshed when it is shown again.
- **Other tabs.** A drawer that opens with nothing loaded takes up the conversation the user's other tab last used, so two tabs do not start two conversations by accident. After "New conversation", and on the full page at any time, another tab's conversation is never joined: the page shows the conversation its URL names, or a new one.
- **Drawer width.** A handle on the drawer's edge (a WAI-ARIA window splitter) sets the width from 360 to 640 pixels by dragging or with the arrow keys, Home and End; Enter or a double-click returns to the default. The width is remembered per user in the browser's local storage, not on the server, because the right width depends on the screen it was chosen on. Below 768 pixels the drawer is a full-width sheet and the handle is hidden. While dragging, transitions are off and text selection is suspended, and the page beside a docked drawer narrows with it.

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

    U->>P: Order 2,000 M20 bolts from our usual supplier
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
    A->>A: hash must match, or refuse as "changed", naming what moved
    A->>E: insert draft in a savepoint, compare with the validated digest
    A->>E: commit status Executed with the draft's name and creation time
    A-->>P: action_updated (receipt with document chip)
    U->>P: Discard draft (optional)
    P->>A: discard_draft(action)
    A->>E: delete only if still the same untouched draft and the user may delete
```

- **Propose.** A write tool checks the user's create permission first, then Foreman's allowlist, then a hard list in code (`CREATABLE` in `foreman/agent/actions.py`: Purchase Order, Quotation, Material Request, Task, Comment). It fills every default in code and lets ERPNext validate the document inside a savepoint that is always rolled back. The dry run inserts under a throwaway name, so no naming series moves.
- **Docket.** The panel shows what will be saved: party, dates, warehouse, lines, taxes and totals as ERPNext computed them, plus "Assumed" lines for every value the server filled in: the item a loose name was taken as, the supplier and why it was chosen, the rate and where it came from, the required-by date and its lead time, the warehouse and why, and any quantity rounded up to whole purchase units. The model never supplies a total.
- **Sign-off and re-validation.** `confirm_action` takes a row lock, checks the action is pending, unexpired and the caller's own, and rebuilds the document from the stored input, as the user, with current prices and defaults. If the rebuilt payload's hash differs, nothing is written and the user is told what moved, for example a rate. After the insert it compares the saved document with the digest from the dry run and rolls back on any difference.
- **Draft.** The document is inserted as a draft with the user's own permissions; nothing is submitted. Tasks and comments, which ERPNext does not submit, are saved as ordinary records.
- **Receipt and undo.** The docket folds into a receipt with the document chip. "Discard draft" deletes it only while it is the same document Foreman created, unchanged since, still a draft, and only with the user's own delete permission.
- **Exactly once.** A second sign-off answers from the locked row and never creates a second document. A newer proposal in the same session supersedes a pending one; pending proposals expire after 30 minutes.
- **Corrections.** "Make that 2,500 bolts" after a sign-off is a change to the draft, not a second draft: `propose_draft_changes` ([ADR 0012](adr/0012-changing-drafts-foreman-prepared.md), [contracts.md section 1.5](contracts.md#15-changing-a-draft-foreman-prepared)). It works only on a draft purchase order, quotation or material request that an executed Foreman create action produced, and only for a user whom ERPNext lets write it. It changes quantities, rates, lines and the dates the create tools set; it refuses the party, company, taxes, currency and naming series with what to do in ERPNext instead. The dry run saves the change in a savepoint that is rolled back, so the docket shows each changed line and the totals before and after as ERPNext works them out. The pending action keeps the draft's `modified` time; at sign-off a draft that has been edited, submitted or deleted since is refused as "changed" and nothing is saved. The save runs as the signing user, makes ERPNext's own version entry on the draft's timeline, and leaves the document a draft.

## The agent core

`foreman/agent/` imports nothing from `frappe`; a unit test scans every file for a Frappe import, including lazy ones. Everything the loop needs from the site arrives through two protocols, `Store` and `LLMClient`, and a tool registry whose handlers are plain callables.

- **Provider-neutral client.** `LLMClient.stream_turn` takes the system prompt, the messages, the tool schemas and callbacks for text, reset and stop, and returns an `AssistantTurn` with text, tool calls, a normalised stop reason, token usage and the provider's raw message. The raw message is stored byte for byte and replayed verbatim, which Gemini requires for its thought signatures on tool calls.
- **Tool registry.** Each tool has a name, a description written for the model, a Pydantic input model (with `extra="forbid"`), a kind (`read` or `write`) and a present-tense activity line. The registry validates input before the handler runs and turns validation failures and unknown names into error results the model can recover from. Every user gets the same tools in the same order; permissions are enforced inside the handlers, never by hiding tools, so the request prefix never varies. A fingerprint of the tool schemas is pinned on the session, and a changed tool set closes old sessions.
- **Limits.** Defaults from Foreman Settings: 12 tool rounds per turn, a 90-second deadline, 500,000 tokens per turn (cache reads excluded), 40 completed turns per session, 30 messages per user per hour and 4,000 characters per message. Proposals are capped at 20 lines, a quantity of 100,000 per line, $500,000 per document and 10 per session, with one proposal per answer.
- **Retries.** Clients turn off their libraries' own retries and use `foreman/agent/retry.py`: at most two retries, only before any text has reached the user, never a wait over 60 seconds, and only when at least 10 seconds of the deadline would remain. A daily quota is not retried; the turn ends at once with the time the quota resets.
- **Stop.** `stop_turn` sets a flag in Redis that the loop and the client check between stream events and during waits. Every way a turn can end early has its own code (`stopped`, `timeout`, `tool_limit`, `token_limit`, `truncated`, `refused`, `model_unreachable`, `rate_limited`, `not_configured`, `internal`), and the Frappe side turns the code into a message that says what to do next.

## Tools

Eighteen tools, all registered for every user:

| Kind         | Tools                                                                                                                                                              | Purpose                                                                                                           |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| Generic read | `search_records`, `list_records`, `get_record`, `run_report`                                                                                                       | The long tail: any allowlisted record type or report, at most 50 rows, declared fields only, with the total count |
| Stock        | `get_stock_levels`                                                                                                                                                 | Stock of one item by warehouse                                                                                    |
| Domain       | `check_bom_shortage`, `get_project_health`, `get_overdue_receivables`, `get_purchase_orders_due`, `get_reorder_status`, `get_purchase_price_history`, `trace_heat` | One demo question answered in one call                                                                            |
| Write        | `propose_purchase_order`, `propose_quotation`, `propose_material_request`, `propose_draft_changes`, `add_task`, `add_comment`                                      | Proposals for sign-off; none writes                                                                               |

**Why domain tools exist.** The first version of Foreman had only the generic tools. Asked "Which projects are over budget or running late?", the free Gemini Flash-Lite model listed Project records and compared one cost field with the estimate. ERPNext keeps project cost in three fields (costing from timesheets, purchase cost and consumed material cost), so the answer was wrong. `get_project_health` now sums the three fields, compares the open projects' expected end dates with today in the site's time zone, counts overdue tasks and returns a four-column table and a few sentences with every figure written out. The model copies them. On the site seeded on 10 December 2026 the answer was two flagged projects of four open: Coastal Distribution Centre $18,737 over its $226,000 estimate and 14 days late, Harbour Warehouse within budget but 6 days late (the day counts grow after the seed date). The same change made each demo question cost about two model requests instead of several.

A small model is good at choosing a tool and phrasing a result, and poor at joining records and doing sums. Domain tools return a `display` table (at most four columns and eight rows of pre-formatted strings) and up to eight `key_facts`, and keep raw rows out of the model's context. All of their arithmetic is in `foreman/tools/domain.py`, without Frappe, and is unit-tested. Each domain tool names what it left out and why: the user's ERPNext permission, or Foreman's settings.

**Item names.** People say "M20 bolts", not `FAS-M20-60`. `foreman/tools/matching.py`, which has no Frappe import, ranks items by exact code, exact name, a code or name that starts with the words, then all the words anywhere; a size or code such as "M20" must match a whole word. Among equally good matches, fewer extra words in the name wins, so "M20 bolts" finds the plain M20 x 60 bolt before the M20 holding-down bolt set. Remaining ties are broken by the page the user is on, the supplier's own items, past purchases and reorder need; if several items are still equally good, the tool names up to three and the model asks. Bare "bolts" asks which bolt is meant. Whichever item is taken appears under "Assumed" on the docket.

## Other assistants over MCP

The read tools are also served to other AI clients over the Model Context Protocol, at `POST /api/method/foreman.mcp.server.endpoint` ([ADR 0011](adr/0011-read-tools-as-an-mcp-server.md), [contracts.md section 8](contracts.md#8-mcp-endpoint), setup in [mcp.md](mcp.md)).

- **Stateless and synchronous.** One JSON-RPC message per POST and one JSON reply, inside an ordinary Frappe request: no stream, no session, no queue. It speaks revision 2026-07-28 and, through `initialize`, 2025-11-25, 2025-06-18 and 2025-03-26. The protocol is written directly in `foreman/mcp/protocol.py` (no Frappe imports, unit-tested); the official SDK is an ASGI server and would not fit Frappe's WSGI workers.
- **The user's own key.** A client sends `Authorization: token <api_key>:<api_secret>`, generated per user in Desk. It reads as that user, who must hold Foreman User; a browser session alone is refused, and a browser `Origin` must be the site's.
- **The same tools, minus writes.** `tools/list` is the registry's twelve read tools (all eighteen but the six write tools, `trace_heat` included) with the panel's descriptions and schemas; each call goes through `ToolRegistry.run` with the user's allowlists and ERPNext permissions. Proposals need the panel's docket and a person's click, so `propose_*` and `add_*` are neither listed nor callable.
- **Logged and limited.** Each call is a Foreman Tool Log row under the user with source MCP and the client's name. MCP calls have their own hourly budget per user (`mcp_calls_per_hour`, 120), because a call is one tool and no model.
- **Off by default.** Foreman Settings, **Allow MCP clients**. The demo seed turns it on and creates no keys.
- **Small and inert.** Bodies over 64 KB are refused with 413, the log keeps at most 4,000 characters of arguments, and record text in the readable block is escaped so it cannot become a link or markup.
- **Frappe's own MCP server stays off.** Frappe 16 serves generic create, update, delete and method tools at `/api/v2/mcp`, on by default, outside Foreman's allowlists and log. Foreman switches System Settings **Enable MCP** off once, when it is installed (`foreman.install`, an `after_install` hook only), and not again unless Foreman is reinstalled with `install-app --force`: an administrator may turn it back on. The demo seed also turns it off, and the site security check fails while it is on.

## Permission model

- **Runs as the user.** A turn's job runs as the user who sent the message. Tools read through `frappe.get_list` and permission-checked document loads, and never set `ignore_permissions` on ERP data, so role permissions, permission levels on fields and user permissions (row-level restrictions such as "this user sees only project PROJ-0003") apply. Writes are inserted as the user, with ERPNext's validations.
- **Allowlists.** Foreman Settings lists the record types (25 by default) and reports (7) Foreman may read. Creating needs a separate flag on the record type's row and the type must be on the hard list in code; changing a draft Foreman prepared needs that flag and an update flag, on a second hard list (purchase order, quotation, material request). Writes are off after `bench migrate`; the demo seed turns them on for the five creatable types and changes on for the three. Communication and Email Queue can never be allowlisted.
- **Field and query safety.** Fields and filters are checked against the record type's metadata and the user's permission level; anything that is not a plain field name (a dotted name, a backtick, a function, `*`) is refused.
- **Foreman User role.** Holding it lets a user open the panel and read their own sessions, turns, actions and tool logs. It grants no ERP access. A System Manager reads everyone's logs and the stored messages and edits Foreman Settings.
- **What Foreman can never do.** Submit, cancel, amend or delete a document (other than discarding its own untouched draft at the user's click), change a document it did not prepare or one that is no longer a draft, post a payment or journal, send email or messages, read Foreman's own message store or settings through its tools, or write anything without a sign-off.

On the seeded site this means the shop floor supervisor (Manufacturing User and Stock User) gets stock and buildability answers but is refused overdue receivables and project health, and gets price history without current price list rates.

## Data stored and audit

Eight doctypes in the Foreman module:

| Doctype                                         | Holds                                                                                                     |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| Foreman Settings                                | Provider, model, effort, key (a Password field), limits, caps, token prices for cost estimates            |
| Foreman Allowed DocType, Foreman Allowed Report | The allowlists (child tables of the settings)                                                             |
| Foreman Chat Session                            | One conversation: user, provider and model pinned for life, system prompt, tool fingerprint, token totals |
| Foreman Chat Turn                               | One question: text, activity, refs, status, error, timings, tokens, who answered, estimated cost          |
| Foreman Chat Message                            | What the model was sent and returned, including the provider's raw form; System Manager only              |
| Foreman Action                                  | Each proposal: payload, hash, preview, status, who decided and when, the document written                 |
| Foreman Tool Log                                | Each tool call: user, source (Panel or MCP), input, summary, outcome, refusal kind, rows, duration        |

Foreman Action and Foreman Tool Log are the audit trail: every read, proposal, decision and write, with who and when. Only Foreman's own code writes these rows; inserting, editing or deleting them through Desk or the REST API is refused, for Administrator too. Unexpected errors also go to ERPNext's Error Log.

**Byte-exact storage, escaped display.** Every field holding text a user or the model wrote, or JSON, is of fieldtype Code with the XSS filter off. Code is stored as written, so a provider's raw message round-trips exactly, and Desk escapes Code on display in the form, list and report views. Long Text and JSON fields are not used for these, because Desk shows them as HTML in list and report views. In the panel, answers go through an escape-first Markdown renderer and then DOMPurify (see [ADR 0009](adr/0009-escape-first-markdown-renderer.md)).

## Usage and cost

A System Manager sees how Foreman is used on the **Foreman usage** workspace, linked from the Tasman Ridge sidebar under Assistant records. Every card and chart covers the same window, today and the 29 days before it. It shows questions asked (a question asked again with Retry counts once) and by how many people (everyone who asked in the panel or called a tool over MCP), the median and slowest answer time, tool calls from the panel and over MCP, refusals (the user's ERPNext permissions, or Foreman's settings), proposals prepared (new drafts and changes to drafts alike), signed off (including those whose write then failed), discarded and expired (including pending proposals past their expiry that nothing has marked yet), input and output tokens, and the estimated model cost; charts of questions, tool calls and tokens per day and of the most used tools; and links to the log lists and Foreman Settings. Each card opens the list filtered as the card counted it.

Answer times run from sending the question to the end of the answer, queue time included, and cover completed answers only: a failed answer, and one closed as stuck (which has no end time), are left out. The median is taken over the latest 5,000 completed answers in the window, so the database never returns more rows than that for it.

The cards read a few grouped counts and sums (`COUNT(*)` and `SUM` grouped by status, source, user and who answered, through `frappe.get_list`), one median query and one `MAX`; the result is cached for a minute and shared by all fifteen cards, so a page load costs a handful of queries rather than one full read per card. The per-day charts read only the creation time and the columns they plot, as Frappe's own time-series charts do. The demo seed creates it (step "Create the usage dashboard"); an existing site gets it from `bench --site foreman.localhost foreman-seed`.

Only a System Manager sees it, even as totals, because it counts every user's activity: the workspace and the charts carry the System Manager role, the cards' record type is Foreman Chat Message (System Manager only), and every method behind them refuses anyone else. A Foreman User still reads only their own log rows.

**Cost is an estimate.** Foreman Settings holds four prices per million tokens (input, cached input, cache writes, output) and their currency, copied by an administrator from the provider's price list; they default to 0, which is right for the free Gemini tier. When a turn finishes, its token counts as the provider reported them are priced with the settings of that moment and the estimate is stored on the turn (`foreman/cost.py`), so changing a price never rewrites history. Thinking tokens are already in the output count, as both providers bill them. A count the provider did not report is taken as 0, never guessed. Replayed and scripted answers call no model: they are marked as such on the turn, cost nothing and are left out of the token and cost figures, though they still count as questions. Turns from before this was recorded take it from their conversation's provider and model (a migration patch); any still without one count as unknown, never as the model's. The cost card names its currency in its label ("Cost estimate (USD)") and shows six decimal places: a currency card would round a total under half a cent to nothing (the card shows the full number, not a shortened one), and NZD and USD share the "$" sign. Saving Foreman Settings relabels it; a cleared currency means USD. Turns priced in another currency, before the setting changed, are left out of the total rather than converted. The provider's invoice remains the record of what was charged.

## Security considerations

| Concern                              | How it is handled                                                                                                                                                                                                                                                                                                                             |
| ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Prompt injection through ERP records | The system prompt states that tool results are data and that only the user's request may lead to a proposal. The control that matters is structural: no tool writes, sign-off needs the user's click, and the server rebuilds what is signed off. The worst an injected instruction can do is put a misleading proposal in front of the user. |
| Injection through the context block  | Values written into `<foreman_context>` have `<` and `>` removed so a record name cannot close the block.                                                                                                                                                                                                                                     |
| Cross-site scripting                 | Model and user text is escaped by the renderer, sanitised by DOMPurify with the renderer's own allowlist, and links survive only when they point inside Desk. Stored text is escaped by Desk. The panel harness has a `hostile-text` scenario that puts raw HTML in every field.                                                              |
| Tampered or replayed sign-offs       | The panel sends back the docket's hash; the server checks it, rebuilds the document and compares again after the insert. Only the user the action was proposed to may decide it; anyone else gets `not_found`.                                                                                                                                |
| PDFs                                 | Print and "Download PDF" render through the headless Chrome shell Frappe pins, baked into the image. It runs with Frappe's upstream flags, including `--no-sandbox`, on print HTML that Frappe has already sanitised; the shell reads assets from disk and needs no network.                                                                  |
| Keys                                 | The provider key lives in Foreman Settings (an encrypted Password field) or in an environment variable that Compose passes only to the web backend and the Foreman worker. Errors carry no key or request headers. `docker/.env` is ignored by git, and CI runs a secret scan.                                                                |
| Abuse and cost                       | 30 messages per user per hour, the per-turn token ceiling, the round limit and the session cap. MCP clients have their own 120 tool calls per user per hour.                                                                                                                                                                                  |
| Other assistants (MCP)               | Off by default. Only the `token` key pair counts, so a browser cookie cannot reach a tool, and a foreign `Origin` is refused. Only read tools are offered. Tool descriptions say records are data, but what the other assistant does with the text, and where it sends it, is outside Foreman; turning MCP on is a data-sharing decision.     |
| Data leaving the site                | The system prompt, the user's messages and tool results go to the model provider. Nothing else does. On Gemini's unpaid tier Google may use prompts and responses to improve its products, which is why the demo uses fictional data; production would use a paid tier or another provider under a data processing agreement.                 |

**The site security check.** `bench --site foreman.localhost execute foreman.checks.security.run` runs more than 100 checks against the seeded site in one transaction that is rolled back, with commits blocked. They cover what each demo user may read through every tool, unsafe field names, the allowlists, other users' sessions and logs, the immutability of the logs, the home workspace's number cards for each role, the write path from proposal to sign-off, and the MCP endpoint. It is part of verifying every change before merge.

## Model strategy

- **Today: Gemini on the free tier.** The default provider is `gemini` with `gemini-3.5-flash-lite` at low effort, through Google's OpenAI-compatible endpoint. The free tier allows 15 requests a minute and 500 a day for this model; `gemini-3.1-flash-lite` has a separate daily allowance of the same size. On the unpaid tier Google may use prompts and responses to improve its products, so the demo runs on fictional data only. A recorded purchase order turn on the seeded site took 4.2 seconds end to end: two tool calls, 9,538 uncached input tokens plus 4,033 read from cache, and 372 output tokens. Cost on the free tier is nothing; with prices set in Foreman Settings, the usage dashboard shows an estimate for a paid tier.
- **Anthropic as a settings switch.** Setting the provider to `anthropic` uses the official SDK with streaming, adaptive thinking with summaries (so events keep arriving while the model thinks), prompt caching on the stable prefix and server-side fallback on a policy decline. The client is unit-tested against stubs; it has not been run against the live API in this project. At November 2026 list prices, the same token counts would cost a few cents a turn: on Claude Opus 5.5, 9,538 × $4 + 4,033 × $0.20 + 372 × $20 per million tokens is about $0.046; on Claude Sonnet 5.5, 9,538 × $2 + 4,033 × $0.10 + 372 × $10 per million is about $0.023 (US dollars). Treat that as a floor: tokenisers differ, and thinking is billed as output.
- **Replay mode.** `bench --site foreman.localhost foreman-replay on|off|status` sets or clears the site config key `foreman_replay`; Foreman Settings is not changed. While it is set, new conversations use the `scripted` provider with model `replay`, and `foreman/agent/replay.py` answers the nine demo prompts from `foreman/demo/data/replay.json`. Only the model's side is scripted: the tool calls run for real as the signed-in user, with every permission check and the same sign-off path, and the words quote the tool results through placeholders, so the figures are always today's. A question is matched loosely (case, punctuation and small wording changes do not matter), but its numbers and codes must be the script's, each prompt names words that must be present (the customer, the Harbour project, "owes us"), and a question with a negation or an undo ("don't", "cancel", "instead of") is never matched. Anything else gets a fallback answer that suggests those of the signed-in user's own starter prompts that the script answers. Prompt 5 takes its lines from prompt 4's result in the same conversation, and without one says it needs the shortages first. The switch applies to the very next message in every process: the key is read from `site_config.json` on each message, and the provider and model are decided once, when the message is accepted, and passed to the worker. An open conversation ends at that message, so start a new conversation after switching. Each replayed question is logged to `logs/foreman.log` with the user and the first 120 characters; nothing in the panel says the answer was replayed.
- **Scripted provider.** `scripted` with any other model plays recorded replies from the site config key `foreman_script`, or a built-in stock answer. The unit tests use the same client.
- **Other endpoints.** `openai_compatible` with a base URL covers other hosted providers and a local model server.
- **What changes with a stronger model.** The design does not depend on the model being weak, but several choices exist because it is: the domain tools, the pre-formatted figures, the narrow prompt rules about tables and units. A stronger model would handle off-script questions through the generic tools far better, chain more steps in one turn and need fewer guardrails in the prompt. The permission checks, the sign-off, the audit trail and the escaping would not change, because none of them relies on the model behaving.

A session pins its provider and model when it starts; changing either in settings closes open sessions with a message to start a new one, because the stored history may not be valid for another provider.

## Testing

| Level                     | What it covers                                                                                                                                                                                                                                               | Count today                            | Where it runs                     |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------- | --------------------------------- |
| Unit tests without Frappe | Agent loop, limits, retries, events, both model clients (against a fake server and stubs), prompt, registry, domain arithmetic, item matching, the replay matcher and script, sign-off rules, demo data tables and seed plan                                 | More than 750 tests                    | Locally and in CI                 |
| Stubbed Frappe tests      | Tool and write handlers against a stand-in Frappe holding a small copy of the demo data: permission before any read, rollback, tampered hash, price change, totals mismatch, single write, material request warehouses and stock lengths, the replay command | Included above                         | Locally and in CI                 |
| JavaScript tests          | Turn state, server-call recovery, Markdown renderer (including a fuzz test and timing tests that keep rendering linear), routes, docket formatting                                                                                                           | More than 120 tests                    | Node 24, locally and in CI        |
| Panel harness             | The real built panel against recorded event sequences in more than 30 scenarios, including hostile text, every docket state, failures and recovery                                                                                                           | Screenshot review                      | Locally, in a throwaway container |
| Site checks               | `foreman.checks.security.run` against the seeded site                                                                                                                                                                                                        | More than 100 checks                   | Before every merge                |
| Live tests                | Four opt-in tests against the Gemini API                                                                                                                                                                                                                     | Rationed by the free tier              | On demand                         |
| Rehearsal                 | `tests/live/rehearse.py` asks the nine demo prompts over HTTP as the right users, signs off each proposal and discards the draft, and writes a Markdown transcript with answers, tool calls, model requests, latency and a pass or fail per prompt           | About 18 requests live; none in replay | On demand, never in CI            |
| Smoke test                | `tests/smoke/smoke.mjs` drives a real browser through the panel in replay mode: sign-in, Ctrl+J, demo prompt 1 and a record chip, a discarded material request, the full page, the supervisor's refusal, and no console errors                               | None (replay)                          | On demand, never in CI            |

Commands: `uv run --python 3.14 --with pytest==9.2.0 pytest -q` and `node --test "tests/js/*.test.mjs"`. CI also runs Ruff, Prettier on the panel code and a secret scan. There are no integration tests in CI against a real bench; the site checks and the rehearsal script fill that role by hand.

## Deployment and what production would need

Today the whole stack runs on one machine with Docker Compose: MariaDB 11.8, two Redis instances, the Frappe web backend, the realtime server, nginx published on 127.0.0.1:8080, a scheduler and three workers (short, long, and Foreman's own). The `foreman` app, its built assets and the headless Chrome shell for PDFs (about 255 MB) are baked into the image, and the first start creates the site and seeds the demo data. Inside the Compose network the site name resolves to the `frontend` service, so the older wkhtmltopdf engine, which report PDFs still use, can fetch styles and images from the site address.

A production rollout would need, at least:

- TLS, a real host name and single sign-on.
- Backups with tested restores, monitoring and tracing of turns and model calls, and alerting on failed turns.
- A paid model tier with a data-processing agreement, a decision on where prompts may be processed, and a fallback provider.
- Per-role tool policies and allowlists agreed with the business, not the demo's defaults.
- Load testing of the worker queue and a sizing of workers for concurrent turns.
- An upgrade path tested against each ERPNext minor release.
- A comparison with alternatives before owning this code long term: Frappe 16 ships its own agent framework (Flow) in the same image, and community projects expose ERPNext to assistants. I have confirmed Flow is present but have not evaluated it.

## Known limits

The current limits, including the open issues, are listed once in the README under [Status and limits](../README.md#status-and-limits).
