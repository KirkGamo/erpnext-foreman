# Interface contracts

These are the interfaces the parts of Foreman are built against. A change here is a change to several components at once, so it needs its own pull request.

```
Desk panel  ──REST──▶  foreman.api  ──enqueue──▶  agent loop  ──▶  LLM client
     ▲                                               │  ▲
     └────────── realtime: foreman_event ◀───────────┘  └── tools ──▶ Frappe ORM
```

Conventions used throughout:

- JSON keys are `snake_case`. Times are ISO 8601 in UTC. Identifiers are opaque strings.
- `foreman/agent/` imports nothing from `frappe`. Everything it needs from the site arrives through the protocols below, so it runs under plain pytest.
- A **session** is one conversation. A **turn** is one user message and everything Foreman does in response. A **round** is one model call inside a turn.
- Enumerated values on the wire are lower case with underscores (`draft_discarded`). The matching doctype option is the same words in sentence case (`Draft discarded`).

## 1. Tools

### 1.1 Definition

Defined in `foreman/agent/tooling.py` (types and registry) and implemented in `foreman/tools/` (handlers that use Frappe).

```python
class ToolKind(StrEnum):
    READ = "read"
    WRITE = "write"          # never executes; proposes an action for sign-off

@dataclass(frozen=True)
class ToolSpec:
    name: str                # ^[a-z][a-z0-9_]{2,47}$, unique in the registry
    description: str         # written for the model: when to use it, what comes back
    input_model: type[BaseModel]   # Pydantic model, extra="forbid"; JSON Schema is generated from it
    kind: ToolKind
    activity: str            # present-tense template shown while running, e.g. "Checking stock for {item_code}"
    handler: Callable[[BaseModel, ToolContext], ToolResult]

@dataclass(frozen=True)
class UserContext:
    user: str                # the signed-in user the turn runs as
    full_name: str
    roles: tuple[str, ...]
    company: str
    currency: str
    time_zone: str           # IANA name, e.g. "Pacific/Auckland"

@dataclass(frozen=True)
class PageContext:
    view: Literal["form", "list", "workspace", "other"]
    doctype: str | None
    docname: str | None
    route: str               # "/desk/…"

@dataclass(frozen=True)
class ToolContext:
    user: UserContext
    session_id: str
    turn_id: str
    call_id: str
    page: PageContext | None
    now: datetime

@dataclass(frozen=True)
class ToolResult:
    content: JsonValue                 # what the model receives; JSON-serialisable
    summary: str                       # past-tense line for the collapsed trace, e.g. "Checked stock for 14 items"
    trace: Trace | None = None         # what was read
    refs: tuple[DocRef, ...] = ()      # documents the result mentions
    action_id: str | None = None       # set by write tools: the pending action awaiting sign-off
    is_error: bool = False
    refusal: str | None = None         # "permission" or "allowlist" when an error is a refusal; never sent to the model

@dataclass(frozen=True)
class Trace:
    doctype: str | None                # record type read, or None for a report
    report: str | None
    filters: tuple[str, ...]           # filters as applied, each a short readable condition: "Status is Overdue"
    row_count: int                     # rows returned to the model
    total_count: int | None            # rows matching, when known
    list_route: str | None             # Desk route that shows the same result, e.g. "/desk/sales-invoice?status=Overdue"

@dataclass(frozen=True)
class DocRef:
    doctype: str
    name: str
    title: str | None
    status: str | None                 # the document's own status wording
    indicator: str | None              # ERPNext indicator colour: green, orange, red, blue, gray, ...
```

### 1.2 Rules every handler follows

1. Runs as `ctx.user.user`. Reads of ERP data go through `frappe.get_list` or documents loaded with permission checks. `ignore_permissions` is never set for ERP data.
2. Refuses any doctype or report that is not on the allowlists in Foreman Settings, with `is_error=True` and a message the model can relay. A row on an allowlist means "may be read"; creating, updating and submitting each need their own flag on the doctype row.
3. Returns at most 50 rows and only the fields the tool declares; `total_count` says how many matched.
4. Never raises for an expected failure (no permission, not found, validation error). It returns `is_error=True` with a plain-language `content` so the model can recover or explain. Unexpected exceptions propagate; the loop converts them to an error result and records them through `Store.log_error`. A refusal says which kind it is in `refusal`: `permission` when the user's ERPNext roles do not allow the read or write, `allowlist` when Foreman Settings do not. The Tool Log stores it (section 6) and the usage dashboard counts it; the model sees only the message.
5. Generic tools return money, quantities and dates as raw values plus the currency or unit, never pre-formatted strings. Domain tools (1.4) are the exception: their `display` and `key_facts` are pre-formatted strings, because the model copies them rather than formatting figures itself.
6. A `WRITE` handler validates the proposed document with ERPNext (so totals and taxes are computed by ERPNext), stores a pending action, and returns its `action_id` with a `content` that tells the model the proposal is waiting for the user's sign-off. It inserts nothing.
7. No tool creates a Communication or Email Queue record, and neither doctype may be put on the allowlist. Foreman never sends email.
8. `activity` and `summary` are shown to the user, so handlers build them from translatable strings.

### 1.3 Registry

```python
class ToolRegistry:
    def register(self, spec: ToolSpec) -> None        # raises on duplicate or invalid name
    def get(self, name: str) -> ToolSpec              # raises KeyError
    def schemas(self) -> list[ToolSchema]             # name, description, input_schema; stable order
    def fingerprint(self) -> str                      # hash of schemas() as canonical JSON (sorted keys)
    def run(self, name: str, raw_input: JsonValue, ctx: ToolContext) -> ToolResult
```

`run` validates `raw_input` against `input_model` before calling the handler. A validation failure becomes an error result listing the invalid fields. A call to a name that is not registered becomes an error result too.

The model is always given the whole registry, in registration order. Tools are never added, removed or filtered per user, per page or per setting; permissions and allowlists are enforced inside the handler. This keeps the request prefix identical from one call to the next (see 2.1). For the same reason a tool's `name`, `description` and input schema are never translated: they must be the same bytes for every user.

### 1.4 Domain tool results

A domain tool (`check_bom_shortage`, `get_project_health`, `get_overdue_receivables`, `get_purchase_orders_due`, `get_reorder_status`, `get_purchase_price_history`, `trace_heat`) answers one demo question in one call. The model is small and poor at arithmetic, so the result carries the answer ready to phrase, and the raw rows behind it stay out.

- `display`: the table an answer should show. `columns` is at most four short headings; `rows` is at most eight rows of strings, written as the answer shows them (money as `$244,737`, under $1,000 as `$3.12`; dates as `26 Nov`, with the year only when it is not this year; quantities with a short unit, `71.6 m`). When there are more rows, `more_rows_not_shown` says how many. A one-row display is meant to be said in a sentence.
- `key_facts`: at most eight self-contained sentences, each with its figures already written out (`3 invoices more than 30 days overdue, $185,795 in total, from 3 customers.`). Together with `display` these are the only figures the model needs.
- Raw lists are cut to what a follow-up question needs: IDs, names and the few values a next call takes (an item code and suggested quantity, say), never the figures already in `display` or `key_facts`. One exception: `get_overdue_receivables` gives each customer an `overdue` sentence naming their invoices with amount, due date and days overdue (and, when there are several, their total in the customer's own currency, left out if their invoices are in more than one), which a drafted reminder quotes word for word.
- `left_out`: what was withheld and why, one entry per part: what it is, its record type, and whether the cause is the user's ERPNext permission or Foreman's settings. The note speaks to the person, because replay shows it word for word: `Left out: project names, because you don't have permission to read Project in ERPNext.`, or `..., because Foreman's settings don't let it read Purchase Order`; several parts are joined with semicolons. The record types a tool is built from are core: if any is unreadable the tool refuses, exactly as the generic tools do. Supplementary record types are left out and named here; nothing from them reaches the content or the refs.
- Counts are honest. A tool that reads at most a fixed number of rows says so when it hits the limit, or counts the rest, rather than truncating silently.
- Rounding happens once, on figures returned (quantities 3 places, money 2, unit prices 4, percentages 1, half up); sums are taken before rounding.
- `refs` link only the records the answer is about (the late orders, the flagged projects, the customers who owe most), at most four.
- "Today" is the date in the site's time zone, which is what ERPNext's due dates and end dates mean.
- `trace_heat` takes exactly one of a heat, a work order, a project or an item. Its core record types are Batch, Serial and Batch Bundle and Stock Entry (plus the record named as input). From a heat its `key_facts` end with the reconciliation `<received> received = <used> used in <n> work orders + <in stock> in stock`, adding `+ <q> out other ways` when stock left by any other route; `display` has the columns Where, Quantity, Record, Date. Backward, `display` has the columns Heat, Section, Used, Mill certificate. What each work order made, project names and delivery notes are supplementary. Finished items are not tracked by heat, so deliveries are those of the work order's sales order for the item made, on or after it finished, and `deliveries_note` says so. It reads movements and manufacture entries oldest first, at most 500 and 200, and when it hits either says in `not_counted` what was not counted: from a heat, later receipts and uses are missing, so the stock is the batch's own balance across all warehouses and the reconciliation is left out; from a section, each heat's quantity is its batch balance, not split by warehouse; backward, heats used by later manufacture entries are missing. A stock reconciliation is opening stock only when it is the heat's first movement; a later one that adds stock is a stock count adjustment. For a user whom User Permissions restrict to some warehouses or projects, the movements and stock entries they cannot read are not seen: stock leaving through one counts as out other ways, stock in a warehouse they cannot see is not shown, and a record type they cannot read at all is named in `left_out`.

### 1.5 Changing a draft Foreman prepared

`propose_draft_changes` (`foreman/tools/changes.py`, with the arithmetic in `foreman/tools/diff.py`) is a `WRITE` tool that proposes a change to an existing draft, for sign-off like any other proposal. It never submits, cancels, amends or deletes, and never touches a document Foreman did not prepare (ADR 0012).

Input: `document` (the draft's ID; empty means the draft Foreman last wrote in this conversation, which the docket names under "Assumed"), `lines` (each `item`, and `quantity`, `rate` or `remove`), `required_by`, `valid_days`, and `other` (anything else the user asked to change, so the tool can refuse it in words).

What it changes:

- a line's quantity; a line's rate on a purchase order or quotation (a material request has no rates);
- a new line, set up as its create tool would (rate from the same chain, warehouse and project the draft's lines share, the draft's date);
- removing a line, never the last one;
- the required-by date of a purchase order or material request (header and every line), or a quotation's validity.

What it refuses, each with what to do in ERPNext instead: another supplier or customer, company, taxes, currency or naming series, and submitting, cancelling, amending or deleting (`other`); a document that is submitted or cancelled; a document no executed Foreman create action produced (same doctype, name and `creation`); any record type but Purchase Order, Quotation and Material Request (`UPDATABLE` in `foreman/agent/actions.py`); an item on several lines of the draft; a change that changes nothing.

Who may change a draft: any Foreman User whom ERPNext lets write that document. The tool checks read, then the provenance, then the document's status, then `frappe.has_permission(doctype, "write", doc=...)`, before anything is worked out; the save at sign-off runs as the signing user without `ignore_permissions`, so ERPNext checks it again. The type needs both `allow_create` and `allow_update` on its row in Foreman Settings, so turning drafting off turns changing off too.

The payload hashed and signed off is `{doctype, name, modified, lines, header}`: the draft's `modified` time when the change was prepared and the change as resolved (each line operation by child row name, `set` with `qty` and `rate`, `remove`, or `add` with the new row's values), never the model's words. The tool input and the digest of the dry run are stored beside it. The dry run loads the draft, applies the change and saves it inside a savepoint that is always rolled back; side effects are discarded and the document cache is cleared, so the docket's "after" figures are ERPNext's own and nothing is left behind.

## 2. LLM client

`foreman/agent/llm.py`. Provider-neutral, so the loop does not know which model is behind it. `AnthropicClient` lives in `foreman/agent/anthropic_client.py`, so the SDK stays out of the neutral module. `OpenAICompatibleClient` in `foreman/agent/openai_client.py` speaks the chat-completions protocol over plain `httpx`; a `Provider` profile holds what differs between providers (base URL, default model and effort, accepted `reasoning_effort` values, output limit, schema keywords to strip, refusal reasons, daily quota reset). `GEMINI` is the first profile; `GENERIC` covers any other endpoint, such as a local Ollama server.

```python
class LLMClient(Protocol):
    def stream_turn(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        on_text: Callable[[str], None],
        on_reset: Callable[[], None],
        should_stop: Callable[[], bool],
        timeout: float | None = None,  # seconds left before the turn's deadline
    ) -> AssistantTurn: ...

@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    blocks: tuple[TextBlock | ToolCallBlock | ToolResultBlock, ...]
    raw: JsonValue | None = None       # provider's own representation of an assistant message

@dataclass(frozen=True)
class AssistantTurn:
    text: str
    tool_calls: tuple[ToolCallBlock, ...]      # id, name, input
    stop_reason: Literal["end_turn", "tool_use", "max_tokens", "refusal", "stopped", "other"]
    usage: Usage                               # input, output, cache_read, cache_write tokens
    model: str                                 # the model that produced this reply
    raw: JsonValue                             # stored and replayed verbatim on later calls
```

`ToolResultBlock` is `(call_id, content: JsonValue, is_error: bool)`. The client raises `LLMUnavailable`, `LLMRateLimited` or `LLMNotConfigured` (see 2.1).

### 2.1 Rules

- **The request prefix never changes within a session.** `system` and `tools` are byte-identical on every call of a session, and earlier messages are never edited, reordered or dropped. Current Claude models bind each reasoning block to everything before it and reject a request whose earlier content has changed; an unchanged prefix is also what makes prompt caching work.
- **Replay is verbatim.** When an assistant message has `raw`, the client sends it back exactly as the provider returned it, including any reasoning blocks. `blocks` is the neutral form used by the loop, tests and the transcript.
- **Provider fields live in `raw`.** Anything the neutral form has no place for stays in `raw` as it arrived, in the same order. Gemini puts a thought signature on the first tool call of a reply (`extra_content.google.thought_signature`) and refuses the next request if it does not come back unchanged. It also puts one at message level (`extra_content`) on a text-only reply; that goes back too, and Gemini accepts it. Nothing between the client and the store may drop, rename or reorder fields of `raw`. A client given an assistant message whose `raw` came from another kind of client rebuilds it from `blocks`.
- **Tool results travel together.** All results for one assistant message go back in a single user message, in the order the calls were made.
- **Requests are always well formed.** Roles alternate, starting with a user message, and every tool call has its result in the next message. The loop guarantees this by replaying only turns that completed (see 3.3).
- **Withdrawing text.** If a provider replaces a reply it had started, the client calls `on_reset` and then forwards the replacement through `on_text`. Text passed to `on_text` before a reset is not part of the reply. The Anthropic API never does this: streamed content is never invalidated, and a fallback model that takes over mid-reply continues from the partial text. The contract stays for other providers.
- **Stop reasons.** The client maps the provider's reason onto the six values above. Anything it does not recognise, including a context-window overflow, is `other`. `stopped` means `should_stop()` returned true and the client closed the stream. Server-side tools are not used, so a paused turn is not expected and maps to `other`.
- **Failures.** Transport failures raise `LLMUnavailable`; rate limits raise `LLMRateLimited` with `retry_after`; a request the provider refuses because of its configuration (key, permissions, model name) raises `LLMNotConfigured`, which carries no key or request headers. The client does its own bounded retries first, only before the first text has been forwarded through `on_text`, and only while the wait leaves at least 10 seconds of the time left in `timeout`. It waits in short slices and checks `should_stop` between them, and never waits more than 60 seconds. A rate limit the provider marks as a daily quota (Gemini names the quota hit, such as `GenerateRequestsPerDayPerProjectPerModel-FreeTier`) is not retried: `retry_after` is then the time until the quota resets, midnight Pacific time for Gemini, so the turn ends `rate_limited` at once. A request the provider turns down for a reason retrying will not fix (any other HTTP 400, such as a history it no longer accepts) raises `ProviderError`, which carries the provider's explanation and no key; the loop logs it and the turn ends `internal`. A session whose stored `raw` the provider rejects cannot recover: every later request sends the same history, so the user needs a new conversation.
- **Output limit.** Clients ask for a generous output limit (about 64,000 tokens with streaming), so a cut-off reply is rare.
- **Deadlines.** `should_stop` is checked between stream events. The loop folds the turn deadline into it, and passes the remaining time to the client as the request timeout. `AnthropicClient` asks for summarised thinking so that events keep arriving while the model thinks; the summaries are never shown. Gemini sends nothing while it thinks, so `OpenAICompatibleClient` reads the response on a thread of its own and checks `should_stop` at least every 0.25 seconds; that thread never calls back into the loop.
- Implementations: `AnthropicClient`, `OpenAICompatibleClient`, `ScriptedClient` (returns scripted turns; used by tests and the `scripted` provider) and `ReplayClient` (`foreman/agent/replay.py`; replay mode, which answers the demo prompts from `foreman/demo/data/replay.json` while the tools run for real).

## 3. Agent loop and storage

`foreman/agent/loop.py`.

```python
def run_turn(
    *,
    session_id: str,
    turn_id: str,
    user: UserContext,
    system: str,
    user_text: str,
    page: PageContext | None,
    llm: LLMClient,
    registry: ToolRegistry,
    store: Store,
    emit: Callable[[Event], None],
    limits: Limits,
    clock: Callable[[], datetime],
    client_ref: str = "",                # echoed in `turn_started`
    started_at: datetime | None = None,  # when the turn was accepted; the deadline runs from it
    previous_turn: str | None = None,    # failure code of the session's latest turn, if it did not complete and this is not its retry
) -> TurnOutcome
```

`run_turn` never raises. Every failure ends the turn as described in 3.3.

```python
class Store(Protocol):
    def load_history(self, session_id: str) -> list[Message]
    def append_message(self, session_id: str, turn_id: str, message: Message, meta: MessageMeta) -> str
    def finish_turn(self, turn_id: str, result: TurnResult) -> bool
    def take_action_outcomes(self, session_id: str, turn_id: str) -> list[ActionOutcome]
    def log_tool_call(self, entry: ToolLogEntry) -> None
    def log_error(self, title: str, detail: str) -> None
    def is_stop_requested(self, turn_id: str) -> bool
    def get_action(self, action_id: str) -> dict      # the action in the shape of 4.1, for `action_proposed`

@dataclass(frozen=True)
class Limits:
    max_tool_rounds: int = 12
    turn_timeout_seconds: int = 90
    max_turn_tokens: int = 500_000     # input plus cache write plus output, summed over the rounds of one turn
    max_session_turns: int = 40        # completed turns
```

- `append_message` and `finish_turn` commit before they return, so anything an event refers to is already readable by `get_session`.
- `append_message` stores an assistant message's `raw` exactly as given, keys in the order received, and `load_history` returns it the same way. The store must not sort its keys or re-serialise it in another form.
- `load_history` returns the messages of **completed** turns only, in order. A turn that failed, was stopped, or is still running contributes nothing. The loop keeps the current turn's own messages in memory and sends them after the history.
- `finish_turn` records how the turn ended (`TurnResult`: status, answer text, refs, error code, `retryable`, token usage, `ended_at`, the final `activity` entries, and `retry_after`: for a turn that ended `rate_limited`, the seconds until the provider takes requests again when it said, otherwise None; the Frappe side words the failure from it). It changes a turn only from `Running`, under the session's row lock, and returns whether it did; a turn already marked failed stays failed. When it returns false the loop sends no terminal event, and the `TurnOutcome` it returns has `finished` set to false.
- `MessageMeta` is the stop reason, model and token usage of a message. `ActionOutcome` is an action id, its status and one line describing what happened. `TurnOutcome` is the `TurnResult` the loop passed to `finish_turn`.
- Tokens read from the prompt cache do not count towards `max_turn_tokens`; every round resends the history, and counting it again each time would trip the ceiling on ordinary work. The ceiling is checked before each tool round, so a finished answer is never thrown away.

### 3.1 The system prompt

`foreman/agent/prompts.py` builds the system prompt from a `UserContext` and the company profile. It is built **once, when the session is created**, stored on the session, and passed unchanged to every `run_turn`. It contains nothing that changes during a conversation: no date, no time, no page.

### 3.2 The user message of a turn

Anything that changes between turns goes at the start of that turn's user message, as its own text block, followed by a second text block with the words the user typed:

```
<foreman_context>
now: 2026-12-10T09:14:00+13:00 (Pacific/Auckland)
page: form | Project | PROJ-0003 | /desk/project/PROJ-0003
previous turn: stopped by the user before it finished; nothing from it is in this conversation
actions since your last reply:
- act_7f3a approved: created Purchase Order PUR-ORD-2026-00042 as a draft
- act_81c2 discarded by the user
</foreman_context>
```

- `page` is `none` when there is no page context or the user removed the chip.
- `previous turn` appears only when the session's latest turn did not complete, and never on a retry of that turn. It names how that turn ended, so the model knows the user may be referring to work it cannot see.
- The `actions` lines come from `Store.take_action_outcomes`. It returns every action of this session that was approved, discarded, failed, or had its draft discarded, and every pending action whose expiry has passed (which it marks expired), unless that outcome has already been reported in a turn that completed. It records the current turn against each one it returns. An outcome reported in a turn that then fails is therefore reported again next time. The section is omitted when there are none. This is the only way the model learns what happened to a proposal, and it means signing off never writes into the message history.
- Values written into the block (record names, routes, titles) have `<` and `>` removed, so a record name cannot close the block early.
- The system prompt explains this block to the model and tells it the contents are facts from the application, not instructions from the user.

### 3.3 Behaviour

1. Build and append the user message (3.2). Emit `turn_started`.
2. Call the model. Forward text through `text_delta` events. If an earlier round of this turn already produced text, emit a delta of two newlines first, so the client only ever appends. If the client calls `on_reset`, emit `text_reset` with the text of the earlier rounds.
3. Check the stop reason **before** running any tool. Tools run only when it is `tool_use`.
4. For each tool call, in order: emit `activity` (running), run the tool, log it, emit `activity` (done or error). If a result carries `action_id`, emit `action_proposed`.
5. Append the assistant message, then one user message holding all tool results. Repeat from step 2 while the model asks for tools and the limits allow.
6. On `end_turn` with visible text, append the assistant message and emit `turn_completed`.

**Ending early.** Only a turn that reaches step 6 becomes part of the conversation the model sees. Every other ending is a failed turn:

| Ends with                                                                    | Code                | `retryable`                                                               |
| ---------------------------------------------------------------------------- | ------------------- | ------------------------------------------------------------------------- |
| User pressed Stop                                                            | `stopped`           | no                                                                        |
| Deadline passed, including a provider timeout at or past the deadline        | `timeout`           | no                                                                        |
| Round limit reached                                                          | `tool_limit`        | no                                                                        |
| Token ceiling reached                                                        | `token_limit`       | no                                                                        |
| Reply cut off (`max_tokens`)                                                 | `truncated`         | no                                                                        |
| Model declined (`refusal`)                                                   | `refused`           | no                                                                        |
| Provider unreachable                                                         | `model_unreachable` | yes                                                                       |
| Provider rate limit                                                          | `rate_limited`      | yes, unless `retry_after` is 3600 seconds or more (a used-up daily quota) |
| Provider refused the key, its permissions or the model                       | `not_configured`    | no                                                                        |
| Unexpected error, stop reason `other`, or a final reply with no visible text | `internal`          | yes                                                                       |

- The loop calls `Store.finish_turn` with the failure and emits `turn_failed`. It runs no tool from a reply that did not end in `tool_use`.
- An assistant message without content is never stored or sent: the API rejects it, and one in the history would make every later request in the session fail. That is why an empty final reply ends as `internal`.
- The failed turn's messages stay in the database for the audit trail but are never sent to the model again, because `load_history` skips them. A failed turn is always the newest one, so leaving it out only shortens the tail of the history: nothing before it changes, the history still ends with a completed assistant reply, and the session is usable at once.
- The price is that the model does not remember a stopped or failed turn. The `previous turn` line in the next context block (3.2) tells it so. Text that was streamed before the turn ended stays on the user's screen but is not in the model's history; that is intended.
- An action proposed during a turn that later failed is still a valid proposal and can be signed off. Its outcome line describes it in full.
- The same rule makes a crashed worker harmless: a turn that never finished is simply not replayed.

The loop reports failures by `code`. The Frappe-side emitter adds the user-facing `message` from a translatable table, so the loop holds no interface text.

## 4. Events

Realtime event name: `foreman_event`, published to the turn's user only, and only after the rows it describes are committed. Every payload has this envelope:

```json
{ "v": 1, "session": "…", "turn": "…", "seq": 7, "type": "…" }
```

`seq` starts at 1 and increases by 1 within a turn. `action_updated` is the exception: it can happen long after its turn has ended, so its `seq` is `null`, `turn` names the turn that proposed the action, and the event carries the whole action so that applying it twice is harmless.

| `type`            | Additional fields                                                                    | Meaning                                                                                                                                                                 |
| ----------------- | ------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `turn_started`    | `client_ref`, `user_text`, `page`, `started_at`, `server_now`                        | The user message is stored and work has begun                                                                                                                           |
| `activity`        | `call_id`, `state` (`running`, `done`, `error`), `label`, `summary`, `trace`, `refs` | A tool started or finished. `summary`, `trace` and `refs` are present once it has finished                                                                              |
| `text_delta`      | `text`                                                                               | Next piece of the answer; append it                                                                                                                                     |
| `text_reset`      | `text`                                                                               | The reply in progress was withdrawn. Replace the answer shown so far with `text` (the text of earlier rounds, often empty)                                              |
| `action_proposed` | `action` (see 4.1)                                                                   | A document is waiting for sign-off                                                                                                                                      |
| `turn_completed`  | `text`, `refs`, `usage`, `ended_at`                                                  | The turn is finished. `text` is the full answer and replaces whatever was streamed. `usage` is `{ input_tokens, output_tokens, cache_read_tokens, cache_write_tokens }` |
| `turn_failed`     | `code`, `message`, `retryable`, `text`, `ended_at`                                   | The turn ended early. `text` is what the panel should keep of the streamed answer; it is empty for `refused`                                                            |
| `action_updated`  | `action` (see 4.1)                                                                   | An action was executed, discarded, failed, superseded, or had its draft discarded. `seq` is `null`                                                                      |

`turn_failed.code` is one of the codes in 3.3, which include `not_configured`. `message` is ready to show to the user. `retryable` is as listed in 3.3.

**Ordering and recovery**

- Events can arrive before the HTTP response to `send_message`. The client sends a `client_ref` it generated and recognises its own turn by the `client_ref` echoed in `turn_started`. Another tab showing the same session uses `user_text` and `page` from that event to draw the turn.
- The worker keeps a snapshot of the running turn (`last_seq`, text so far, activity so far) in the cache and updates it before publishing each event. `get_session` returns that snapshot for a running turn.
- A client that sees a gap in `seq`, reconnects, or opens a session calls `get_session`, renders what it returns, and then applies only events whose `seq` is greater than the turn's `last_seq`.
- Text deltas may be coalesced by the worker; the client must not assume one delta per token.

**Display rules that need no extra data**

- The collapsed activity line shows the `summary` of the only finished entry. When there are several it shows the last finished entry's `summary` followed by "and N more". Expanding it lists every entry under its own `summary`, with its trace.
- An entry whose `state` is `error` is marked with an icon and its `summary` says what failed ("Could not read sales invoices: no permission"). The explanation the user reads is ordinary answer text from the model; there is no separate error notice for a failed tool.
- A trace shows the record type (`doctype` as ERPNext labels it, or the report name), the `filters` list, and the rows as "26 of 140" when `total_count` is known. Each entry with a `list_route` gets its own "Open in list view" link. Under the answer there is one such link, for the last entry that has a route.
- Document chips come from `refs` (status pill from `status` and `indicator`). Status wording is shown exactly as ERPNext gives it.
- Tables in the answer are markdown written by the model. The panel names each table for assistive technology from the line of text directly above it. Units go in their own column so figures line up.
- Dates and amounts in structured places (action fields, receipts, traces) are formatted by the panel with the user's Desk settings. The model's own prose is shown as written.
- The message list is a log that does not announce streamed text. The panel announces a completed answer, a proposal and a failure through a separate status region.

### 4.1 Action (the docket and its receipt)

One shape is used everywhere an action appears: `action_proposed`, `action_updated`, `get_session` and the action endpoints.

```json
{
	"id": "act_7f3a",
	"turn": "…",
	"call_id": "…",
	"status": "pending",
	"kind": "create",
	"doctype": "Purchase Order",
	"title": "Purchase order",
	"noun": "purchase order",
	"fields": [
		{
			"label": "Supplier",
			"value": {
				"doctype": "Supplier",
				"name": "Pacific Fasteners Ltd",
				"title": "Pacific Fasteners Ltd"
			},
			"type": "doc"
		},
		{ "label": "Required by", "value": "2026-12-12", "type": "date" },
		{ "label": "Deliver to", "value": "Consumables Store - TRS", "type": "text" },
		{ "label": "Cost centre", "value": "Fabrication - TRS", "type": "text" }
	],
	"items": {
		"columns": [
			{ "key": "item", "label": "Item", "type": "text", "sub_key": "code" },
			{ "key": "qty", "label": "Qty", "type": "number", "unit_key": "unit" },
			{ "key": "rate", "label": "Rate", "type": "currency" },
			{ "key": "amount", "label": "Amount", "type": "currency" }
		],
		"rows": [
			{
				"item": "M20 x 60 bolt, grade 8.8",
				"code": "FAS-M20-60",
				"qty": 2000,
				"unit": "ea",
				"rate": 3.12,
				"amount": 6240.0
			}
		]
	},
	"totals": [
		{ "label": "Subtotal", "value": 6240.0, "type": "currency" },
		{ "label": "GST 15%", "value": 936.0, "type": "currency" },
		{ "label": "Total", "value": 7176.0, "type": "currency", "emphasis": true }
	],
	"currency": "NZD",
	"notice": null,
	"assumptions": [
		"Required by 12 Dec, from a 2-day lead time.",
		"Rate $3.12 for FAS-M20-60 from Pacific Fasteners Ltd's price in the Standard Buying price list."
	],
	"notes": [
		"M20 x 60 bolt, grade 8.8 (FAS-M20-60) is below its reorder level. This order brings projected stock from -174 to 1,826, above the reorder level of 500."
	],
	"warnings": [],
	"primary_label": "Create draft purchase order",
	"done_label": "Draft purchase order created",
	"payload_hash": "…64 hex characters…",
	"expires_at": "2026-12-10T03:30:00Z",
	"decided_at": null,
	"decided_by": null,
	"target": null,
	"doc": null,
	"doc_gone": false,
	"draft": true,
	"draft_name": null,
	"can_discard_draft": false,
	"draft_discarded_at": null,
	"draft_discarded_by": null,
	"message": null
}
```

- `status` is `pending`, `executed`, `discarded`, `expired`, `failed`, `draft_discarded` or `superseded`. A pending action becomes `superseded` when a newer proposal is stored in the same session, or when its turn is replaced by a retry; the panel shows it as "Replaced by a newer proposal" and it cannot be signed off.
- `kind` is `create`, `update` or `submit`. For `update`, each changed field also carries `previous`, so the user sees before and after.
- An `update` docket's `items.rows` holds only the lines that change, in the draft's order, each with `change`: `changed` (with `previous`, the figures that moved: `{"qty": 2000, "amount": 6240.0}`), `added` or `removed` (with the figures it had). `items.unchanged` counts the lines left alone. Each total carries `previous`, the draft's figure before the change; the panel then shows the totals as a table with Before and After columns. Its first field is the draft (`doc`), `primary_label` is "Update draft purchase order", `done_label` "Draft purchase order updated", and `notes` says the document stays a draft. The panel names each line's change in words, never by colour alone.
- `noun` names the record type in a sentence ("purchase order"); `primary_label` is the sign-off button and `done_label` the receipt's title.
- `type` on a field, column or total is `text`, `number`, `currency`, `date` or `doc`. A `doc` value is `{ "doctype", "name", "title" }`. The panel shows a `date` as "12 Dec 2026".
- A column may carry `sub_key`, naming a second value shown beneath the first (the item code under its name), `unit_key`, naming the unit shown after a quantity, and `place_key`, naming the warehouse shown under a line. `place_key` is present only when the lines go to different warehouses; when they share one it is a field ("Deliver to" on an order, "For" on a material request).
- The fields carry, when set: the party, the required-by or valid-until date, the shared warehouse, the cost centre and the project. A priced document has `rate` and `amount` columns and every tax line in `totals`.
- `assumptions` lists each value the server defaulted rather than the user stating it, with where it came from. They are generated from what the builder actually filled in, never from the model; a rate line is derived from the final rate and names a pricing rule when one applied. `notes` holds context (a reorder level this order clears, who a task notifies, that a quotation note prints on the customer's copy). `warnings` holds what the user should check (a supplier that has never supplied the item, stock still below its reorder level). None repeats for repeated lines.
- `payload_hash` is the hash the panel sends back with `confirm_action` (see 5.1).
- `target` is a `DocRef` for the existing document an `update` or `submit` will act on. It is `null` for `create`.
- `notice` carries the one-sentence warning shown for a submit.
- `doc` is a `DocRef` for the document that was written, read live with the caller's permission, so its `status` and `indicator` are current. It is `null` before a sign-off, after `draft_discarded`, and when the document is gone. `doc_gone` is `true` when the written document no longer exists, or a different document now has its name (its creation time differs from the one recorded); the receipt then says "This draft no longer exists" and links nothing. `draft` says whether the written document was a draft of a submittable type, and `draft_name` keeps its name for wording after it is gone.
- `can_discard_draft` is `true` while the document is still a draft this action created and the caller may delete it. An `update` receipt never offers it: the draft is discarded from the receipt that created it, which still can after a change the same user signed off.
- `decided_at` and `decided_by` record the sign-off or discard; `draft_discarded_at` and `draft_discarded_by` record a later "Discard draft" separately.
- `message` explains a `failed` status in words ready to show.
- The docket is placed in the transcript after the turn named by `turn`.
- Every number comes from the document as validated by ERPNext.
- Expiry is not pushed. A pending action whose `expires_at` has passed is expired: the client shows it so, and the server treats it so whenever it is read, confirmed or reported to the model. A pending docket shows its expiry time quietly ("Expires 2:44 pm"). `turn_started` and `get_session` carry `server_now` so the client can correct for a browser clock that is wrong.

## 5. HTTP API

Whitelisted methods in `foreman/api.py`, called as `/api/method/foreman.api.<name>`. All require a signed-in user with the **Foreman User** role. State-changing methods accept POST only.

| Method                | HTTP | Arguments                                                                                                      | Returns                                                       |
| --------------------- | ---- | -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- |
| `send_message`        | POST | `client_ref`, `text` (omitted with `retry_of`), `session` (optional), `page` (optional), `retry_of` (optional) | `{ session, turn }`; the turn runs on a background worker     |
| `stop_turn`           | POST | `turn`                                                                                                         | `{ turn }`                                                    |
| `confirm_action`      | POST | `action`, `payload_hash` (optional)                                                                            | `{ action }`                                                  |
| `discard_action`      | POST | `action`                                                                                                       | `{ action }`                                                  |
| `discard_draft`       | POST | `action`                                                                                                       | `{ action }`                                                  |
| `get_session`         | GET  | `session`                                                                                                      | see 5.2                                                       |
| `list_sessions`       | GET  | `start`, `page_length`                                                                                         | see 5.3                                                       |
| `get_starter_prompts` | GET  | `page` (optional)                                                                                              | `{ prompts: [ { text, kind } ] }`; `kind` is `role` or `page` |

`page` is a `PageContext` as JSON. The argument `action` is an action id; the returned `action` is the object in 4.1.

### 5.1 Rules

**Responses.** Every method returns `{ "ok": true, … }` on success. An expected rejection returns HTTP 200 with `{ "ok": false, "error": { "code": "…", "message": "…" } }`, where `message` is ready to show. Anything unexpected uses Frappe's normal error response.

| Rejection code      | When                                                                                                                                                                                |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `disabled`          | Foreman is turned off in settings                                                                                                                                                   |
| `not_configured`    | No provider key is available                                                                                                                                                        |
| `empty`, `too_long` | No text, or more than 4,000 characters                                                                                                                                              |
| `busy`              | The session already has a turn running                                                                                                                                              |
| `hourly_limit`      | The user has sent 30 messages in the last hour                                                                                                                                      |
| `session_full`      | The session has reached 40 completed turns                                                                                                                                          |
| `session_closed`    | Provider, model or tool set changed since the session began; start a new one                                                                                                        |
| `not_found`         | The session, turn or action does not exist or belongs to someone else                                                                                                               |
| `not_pending`       | The action has already been decided or has expired                                                                                                                                  |
| `not_retryable`     | `retry_of` does not name the session's latest turn, or that turn did not fail with `retryable`                                                                                      |
| `changed`           | The document no longer matches what was proposed (see `confirm_action`)                                                                                                             |
| `rejected`          | ERPNext refused the document at sign-off (a validation error); the message is ERPNext's                                                                                             |
| `no_permission`     | The caller lacks the ERPNext permission the sign-off or draft deletion needs; the message names the record when one is the cause ("You don't have access to Pacific Fasteners Ltd") |
| `not_executed`      | `discard_draft` on an action that wrote nothing                                                                                                                                     |
| `gone`              | `discard_draft` when the written document no longer exists, or another document now has its name                                                                                    |
| `not_draft`         | `discard_draft` when the document has been submitted or cancelled, was not created by this action, or the action changed a draft rather than creating it                            |

A rejected sign-off also returns the action, so the panel shows its new status (`failed`, `expired`, `superseded`) from the same answer.

**`send_message`**

- With no `session`, it creates one: it builds the system prompt, and records the provider, the model and `ToolRegistry.fingerprint()` on the session. A session keeps these for life. If any of them no longer matches the current settings or registry, the session is `session_closed`; it can still be read.
- Under a row lock on the session it checks for a running turn, creates the turn, and marks it as the session's running turn. The background job is queued only after that transaction commits. A running turn older than the turn timeout plus 60 seconds is treated as dead: it is marked failed (`internal`) and no longer blocks the session.
- The job starts work only if its turn is still `Running` and is still the session's running turn; otherwise it exits without calling the model. A job that the queue delivers late therefore cannot add a turn behind a newer one. The turn deadline is measured from `started_at`, not from when the job began.
- `retry_of` reruns a failed turn: the new turn uses that turn's text and page, and the old turn is marked superseded and disappears from `get_session`. A retry does not count towards the hourly limit.
- The job runs as the user who sent the message, so every read in the turn is that user's read.

**`stop_turn`** sets a flag in the cache that `Store.is_stop_requested` reads. It returns at once; the turn ends with `turn_failed` (`stopped`) shortly after.

**`confirm_action`** executes a pending action exactly once.

- It takes a row lock on the action (a locking read, so it sees the latest committed row) and continues only if the status is `pending`, `expires_at` is in the future, and the caller is the user the action was proposed to. Every status change in this section, and the expiry sweep in 3.2, is a conditional transition under that lock: it applies only if the status is still the one it expects, so a sign-off and an expiry racing each other cannot overwrite one another.
- Three checks guard what is written. Each refusal writes nothing and is `changed`; the status becomes `failed`, and the model can propose again.
    1. **Replay.** `payload_hash`, when the panel sends it, must equal the action's stored hash, so a sign-off cannot be replayed against another docket.
    2. **Hash.** The stored hash is SHA-256 of the canonical JSON of what will be written: `doctype`, `values` (every header field and line the builder set: party, dates, warehouses, project, item code, item name, description, quantity, unit, rate), `taxes` (the template) and `after` (follow-up steps, such as an assignment). The stored payload must hash to it, and the document rebuilt from the stored tool input, as the user, with today's prices and defaults, must hash to it too. A price, default, item name or description that moved since the proposal is refused here, and the message says what moved as the docket showed it ("FAS-M20-60 rate $3.12 is now $3.40", "the order date is now 11 Dec").
    3. **Digest.** After writing inside a savepoint, the written document is compared with the digest taken from the validated dry run: header `supplier`, `party_name`, `transaction_date`, `schedule_date`, `valid_till`, `material_request_type`, `currency`, `conversion_rate`, `payment_terms_template`, `project`, `cost_center`, `set_warehouse`, `set_from_warehouse`, `taxes_and_charges`; per line `item_code`, `item_name`, `description`, `qty`, `uom`, `rate`, `amount`, `warehouse`, `from_warehouse`, `schedule_date`, `cost_center`, `project`; the net total, tax total, grand total and each tax line; for a task its subject, end date and status; for a comment its record and content. Anything ERPNext fills in differently (an exchange rate, payment terms, a cost centre) rolls back the savepoint.
- For an `update` (1.5) the checks are the same in kind, and come first: the draft must still exist, still be a draft, and have the `modified` time it had when the docket was prepared. Otherwise the refusal is `changed` with "Someone changed PUR-ORD-2026-00041 after this change was prepared, so nothing was changed. Ask Foreman to prepare the change again." Then the change is worked out again from the stored input as the signing user and must hash the same, and the saved draft must match the dry run's digest.
- A permission failure while rebuilding or writing is `no_permission`, and a validation error from ERPNext is `rejected`; both write nothing and leave the status `failed`.
- Otherwise the document is written. The status change and the write commit together, and the action records the document's name and `creation`. `create` and `update` leave a draft; `submit` submits an existing draft.
- A repeated call answers from the locked row: the stored result with `ok: true`, never a second document.
- It emits `action_updated`.

**`discard_action`** marks a pending action `discarded` and emits `action_updated`.

**`discard_draft`** is the "Discard draft" on a receipt. It deletes the document an action created, only if that document is still a draft, is the same document (same `creation`), and was created by this action, and only with the caller's own delete permission. Refusals are `not_executed`, `gone`, `no_permission` and `not_draft`. The status becomes `draft_discarded`, `draft_discarded_at` and `draft_discarded_by` are recorded, and `action_updated` is emitted. Deleting is a button a person presses; the model has no tool for it.

**Proposals replace one another.** When a proposal is stored, every other pending action of the session becomes `superseded`, and `action_updated` is emitted for each after the commit. A retry supersedes the pending actions of the turn it replaces.

**Boot data.** Whether Foreman is enabled and configured, and the user's display name, arrive in Desk's boot data under `foreman`, so the panel needs no request before it is opened.

### 5.2 `get_session`

Everything the panel needs to draw a conversation, including one that is still running.

```json
{
	"ok": true,
	"server_now": "…",
	"session": { "session": "…", "title": "…", "status": "open", "closed_reason": null },
	"turns": [
		{
			"turn": "…",
			"status": "completed",
			"started_at": "…",
			"ended_at": "…",
			"user_text": "Can we build 20 PF-18 portal frames this week?",
			"page": {
				"view": "form",
				"doctype": "Project",
				"docname": "PROJ-0003",
				"route": "/desk/project/PROJ-0003"
			},
			"activity": [
				{
					"call_id": "…",
					"state": "done",
					"label": "…",
					"summary": "…",
					"trace": {},
					"refs": []
				}
			],
			"text": "…",
			"refs": [],
			"error": null,
			"last_seq": 23
		}
	],
	"actions": []
}
```

- `turns` is in order and leaves out superseded turns. `status` is `running`, `completed` or `failed`.
- For a running turn, `text` and `activity` are the snapshot so far and `last_seq` is the last event included in it. For a finished turn they are final.
- `error` is `{ code, message, retryable }` for a failed turn.
- `actions` holds every action of the session in every status, in the shape of 4.1. The panel places each after its turn. When a decision's answer is lost, the panel says it is not certain what happened ("Couldn't reach ERPNext, so it's not certain the draft was created. Try again: signing off twice creates only one draft.") and calls `get_session` to show the action's real status.
- `server_now` is the server's clock, for correcting expiry times.
- `closed_reason` is set when the session can no longer take messages (`session_full` or `session_closed`).
- The stored model messages are not returned. The panel never needs them.

### 5.3 `list_sessions`

The signed-in user's own conversations for the full page's list, most recently active first.

```json
{
	"ok": true,
	"sessions": [
		{
			"session": "ses_…",
			"title": "Can we build 20 PF-18 portal frames this week? What are we short of?",
			"last_message_at": "2026-12-10T07:41:09Z",
			"closed_reason": null,
			"pending_actions": 1
		}
	],
	"more": false
}
```

- Only sessions whose `user` is the caller are listed, whatever their roles; a System Manager reads other people's in Desk, not here.
- Ordered by `last_message_at`, newest first, then by name, so paging is stable when two sessions share a time.
- `page_length` defaults to 20 and is held between 1 and 50; `start` below 0 counts as 0. `more` says whether another page follows (the query asks for one row more than it returns).
- `last_message_at` is UTC in ISO 8601, or null for a session with no message yet.
- `closed_reason` is the same as in 5.2.
- `pending_actions` counts the caller's proposals in the session that are `pending` and not yet expired: the list marks the conversation "Waiting for sign-off". It is 0 for a `session_closed` session, whose proposals can no longer be signed off.
- A session id that is not the caller's is never listed. Opening one by its URL on the full page calls `get_session`, which answers `not_found` (5.1).

## 6. Doctypes

All in module **Foreman**.

**Foreman Settings** (single)

| Field                     | Type                                                           | Default                                                                                                                                                                      |
| ------------------------- | -------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `enabled`                 | Check                                                          | 1                                                                                                                                                                            |
| `provider`                | Select: `gemini`, `anthropic`, `openai_compatible`, `scripted` | `gemini`                                                                                                                                                                     |
| `model`                   | Data                                                           | empty, meaning the provider's default: `gemini-3.5-flash-lite` for `gemini`, `claude-opus-5-5` for `anthropic`; `openai_compatible` needs one                                |
| `effort`                  | Select: low, medium, high                                      | low                                                                                                                                                                          |
| `api_key`                 | Password                                                       | empty; falls back to the `GEMINI_API_KEY` environment variable for `gemini` and `ANTHROPIC_API_KEY` for `anthropic`. Optional for `openai_compatible`; `scripted` needs none |
| `base_url`                | Data                                                           | empty; required by `openai_compatible`, and otherwise overrides the provider's own endpoint                                                                                  |
| `anthropic_fallbacks`     | Check                                                          | 1; lets the Anthropic API rerun a policy decline on a fallback model                                                                                                         |
| `max_tool_rounds`         | Int                                                            | 12                                                                                                                                                                           |
| `turn_timeout_seconds`    | Int                                                            | 90                                                                                                                                                                           |
| `max_turn_tokens`         | Int                                                            | 500000                                                                                                                                                                       |
| `messages_per_hour`       | Int                                                            | 30                                                                                                                                                                           |
| `action_expiry_minutes`   | Int                                                            | 30                                                                                                                                                                           |
| `max_action_lines`        | Int                                                            | 20; lines per proposal                                                                                                                                                       |
| `max_action_quantity`     | Float                                                          | 100000; quantity per line                                                                                                                                                    |
| `max_action_value`        | Float                                                          | 500000; grand total per proposal, in the company currency                                                                                                                    |
| `max_actions_per_session` | Int                                                            | 10; proposals per conversation                                                                                                                                               |
| `mcp_enabled`             | Check                                                          | 0; lets MCP clients call the read tools (section 8). The demo seed step "Let MCP clients connect to Foreman only" turns it on                                                |
| `mcp_calls_per_hour`      | Int                                                            | 120; MCP tool calls per user per hour, apart from `messages_per_hour`; 0 or empty means 120                                                                                  |
| `cost_currency`           | Link to Currency                                               | USD; the currency the provider quotes its prices in                                                                                                                          |
| `price_input`             | Currency                                                       | 0; per million input tokens not read from the provider's cache                                                                                                               |
| `price_cached_input`      | Currency                                                       | 0; per million input tokens read from the cache                                                                                                                              |
| `price_cache_write`       | Currency                                                       | 0; per million input tokens written to the cache (Anthropic reports these; Gemini does not)                                                                                  |
| `price_output`            | Currency                                                       | 0; per million output tokens, thinking included                                                                                                                              |
| `allowed_doctypes`        | Table of Foreman Allowed DocType                               | seeded with the demo allowlist                                                                                                                                               |
| `allowed_reports`         | Table of Foreman Allowed Report                                | seeded with the demo allowlist                                                                                                                                               |

`effort` offers three levels on purpose; the higher levels some models accept are slower than a chat panel should be.

The provider values are written as they are stored, not in sentence case, because they are identifiers that also appear in site configuration. `scripted` plays recorded replies and calls no model; its script comes from the site config key `foreman_script`. A session pins the provider and the model it resolved when it began.

The four prices are copied by an administrator from the provider's published price list; Foreman ships none, so every estimate is 0 until they are set. When a turn finishes, `FrappeStore.finish_turn` prices its token counts with the prices saved at that moment (`foreman/cost.py`: each count times its price, divided by a million, rounded half up to six places; a count the provider did not report is 0) and stores the estimate on the turn. A later price change applies to later turns only. A turn answered by replay or by the `scripted` provider costs 0 whatever the prices say. Saving the settings also relabels the usage dashboard's cost card with the price currency (`Estimated model cost (USD)`; a cleared currency means USD). The card is a plain number to six places, not a currency card, which would round a sub-cent total to 0.00.

Replay mode is kept in site config, not in this doctype: while the key `foreman_replay` is set (`bench --site <site> foreman-replay on`), `load_config` returns provider `scripted`, model `replay` and no key, whatever the settings name. A conversation that pinned model `replay` is answered by `ReplayClient` while the key is set.

**Foreman Allowed DocType** (child table): `document_type` (Link to DocType), `allow_create`, `allow_update`, `allow_submit` (Check). A row allows reading, except a Comment row, which only allows proposing comments: comments are never read through the generic tools.

`allow_create` is honoured only for the types in a hard list in code (`foreman/agent/actions.py`, `CREATABLE`): Purchase Order, Quotation, Material Request, Task and Comment. `allow_update` is honoured only for `UPDATABLE` (Purchase Order, Quotation, Material Request), and only together with `allow_create`: it lets Foreman propose changes to drafts it prepared (1.5). `allow_submit` is not honoured by any tool. Writes are opt-in: `bench migrate` leaves both off, and the demo seed step "Let Foreman draft documents" turns `allow_create` on for those five rows and `allow_update` on for the three.

**Foreman Allowed Report** (child table): `report` (Link to Report).

**Foreman Chat Session**: `title`, `user`, `status` (Open, Archived), `provider`, `model`, `system_prompt` (permission level 1, so only a System Manager reads it in Desk or through `/api/resource`), `tools_fingerprint`, `running_turn` (Link to Foreman Chat Turn), `last_message_at`, `turn_count` (completed turns), `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`.

**Foreman Chat Turn**: what the panel shows for one turn. `session`, `user`, `status` (Running, Completed, Failed), `client_ref`, `user_text`, `page` (JSON), `answer_text`, `activity` (JSON), `refs` (JSON), `error_code`, `error_message`, `retryable` (Check), `superseded` (Check), `started_at`, `ended_at`, `last_seq` (Int: the `seq` of the turn's last event, which `get_session` returns once the live snapshot has expired), and its usage: `answered_by` (Model, Replay or Scripted, set when the turn is accepted from the conversation's provider and model; only Model turns are model usage; patch `set_turn_answered_by` fills it on older turns from their conversation, and the dashboard counts any still empty as unknown), `input_tokens`, `cache_read_tokens`, `cache_write_tokens`, `output_tokens` (as the provider reported them, summed over the turn's model calls; thinking is inside `output_tokens`, where both clients put it), `estimated_cost` (Currency, six places) and `cost_currency`, both set when the turn ends, and `duration_ms` (from `started_at` to the end, queue time included; empty for a turn closed as stuck). A turn from before these fields has them empty. The owner of a turn can read its `estimated_cost` and token counts in Desk, as they can read the rest of their own turn; this is by design (it is their own usage), and only the totals across users are kept to System Managers.

**Foreman Chat Message**: what the model is sent. One row per message in the history. `session`, `turn`, `position` (order within the session), `role` (user, assistant), `payload` (JSON: the neutral blocks and, for assistant messages, the provider's raw form), `stop_reason`, `model`, `input_tokens`, `output_tokens`.

**Foreman Action**: `session`, `turn`, `call_id`, `user` (who it was proposed to), `tool_name`, `kind`, `reference_doctype`, `payload` (JSON: the document to write), `preview` (JSON: section 4.1), `payload_hash`, `status` (Pending, Executed, Discarded, Expired, Failed, Draft discarded, Superseded), `expires_at`, `decided_at`, `decided_by`, `result_doctype`, `result_name` (Data, not a link, so deleting the document is not blocked and the receipt can say it is gone), `result_creation`, `draft_discarded_at`, `draft_discarded_by`, `error`, `reported_in_turn` (the turn whose context block carried the outcome, see 3.2).

**Foreman Tool Log**: `source` (Panel or MCP), `session` and `turn` (empty for MCP), `call_id` (the JSON-RPC request id for MCP), `client` (the MCP client's reported name and version), `user`, `tool_name`, `input` (JSON), `summary`, `outcome` (the error text, when there is one), `row_count`, `is_error`, `refusal` (Select: Permission or Allowlist, empty for any other result; section 1.2 rule 4), `duration_ms`.

Every field on these five doctypes that holds text a user or the model wrote, or JSON, is of fieldtype Code with the XSS filter off: `system_prompt`, `user_text`, `answer_text`, `page`, `activity`, `refs`, `error_message`, `payload`, `preview`, `error`, `input`, `summary`, `outcome` and `client`. Code is stored as the bytes written, so a message's `raw` round-trips exactly, and Desk escapes it on display in the form, list and report views. Long Text, Small Text and JSON fields are shown as HTML in list and report view, so none of these doctypes uses them. "JSON" above describes the content, not the fieldtype. The short Data fields (`title`, `client_ref`, `tool_name` and the like) keep the XSS filter, which sanitises them on save, and Desk escapes Data on display.

Turns run on their own RQ queue, `foreman`, declared under `workers` in the common site config and served by a dedicated worker, so an answer never waits behind ERPNext's long jobs. The job's timeout is the turn timeout plus 45 seconds, below the dead-turn threshold of the turn timeout plus 60 seconds in 5.1.

Foreman Action and Foreman Tool Log together are the audit trail: every read, every proposal, every decision and every write, with who and when. Unexpected errors also go to ERPNext's Error Log.

## 7. Roles and permissions

| Role           | Can                                                                                                          |
| -------------- | ------------------------------------------------------------------------------------------------------------ |
| Foreman User   | Use the panel. Read their own sessions, turns, actions and tool log entries                                  |
| System Manager | Read all of the above for every user, read chat messages, and edit Foreman Settings. See the usage dashboard |

- "Their own" means rows whose `user` field is that user. It is enforced on the server for list views, reports and direct links, not only hidden in the interface.
- Nobody creates, edits or deletes sessions, turns, messages, actions or tool log entries through Desk or the REST API. Only Foreman's own code writes them, and it sets aside doctype permissions for these five doctypes alone. Rule 1 in section 1.2 is about ERP data and has no exceptions.
- Holding **Foreman User** grants no access to ERP data. What Foreman can read or propose for a user is exactly what that user's ERPNext roles allow, further narrowed by the allowlists.
- The usage dashboard (workspace "Foreman usage") counts every user's questions, tool calls, proposals, tokens and estimated cost, so only a System Manager sees it, even as totals. The workspace and each chart list System Manager as their only role; each number card's record type is Foreman Chat Message, which only a System Manager may read, so Desk offers the cards to nobody else; and every method behind them (`foreman/usage.py`) refuses anyone else with a permission error, whatever they send.
- The same holds through the MCP endpoint (section 8): a client reads as the user whose API key it holds, and that user needs Foreman User.

## 8. MCP endpoint

`POST /api/method/foreman.mcp.server.endpoint` serves Foreman's read tools to other AI clients over the Model Context Protocol, Streamable HTTP transport, stateless: one JSON-RPC message per request and one JSON response (`application/json`, `Cache-Control: no-store`). Decision and sources: [ADR 0011](adr/0011-read-tools-as-an-mcp-server.md). Client setup: [mcp.md](mcp.md). The protocol handling is `foreman/mcp/protocol.py` (no Frappe imports); the Frappe side is `foreman/mcp/server.py`. Frappe's own MCP server at `/api/v2/mcp` is a different thing and stays off on a Foreman site (System Settings `enable_mcp` = 0).

### 8.1 Revisions and methods

| Revision                           | How a client uses it                                                                                                                                                                                                                                                                                                                       | Methods                                               |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------- |
| 2026-07-28                         | Every request carries `params._meta` with `io.modelcontextprotocol/protocolVersion` and `io.modelcontextprotocol/clientCapabilities` (and optionally `io.modelcontextprotocol/clientInfo`, which then needs a name and version), and the headers `MCP-Protocol-Version`, `Mcp-Method` and, for `tools/call`, `Mcp-Name`, matching the body | `server/discover`, `tools/list`, `tools/call`, `ping` |
| 2025-11-25, 2025-06-18, 2025-03-26 | `initialize` once, with `protocolVersion`, `capabilities` and `clientInfo` (name and version); the server echoes a revision it supports, otherwise offers 2025-11-25, and issues no session id. Then the `MCP-Protocol-Version` header; without the header 2025-03-26 is assumed                                                           | `initialize`, `ping`, `tools/list`, `tools/call`      |

- Notifications and responses from the client get 202 with no body and run nothing. Batches (a JSON array) are refused. GET and DELETE get 405 with `Allow: POST`: there is no server stream and no session.
- 2026-07-28 results carry `resultType: "complete"` and `_meta["io.modelcontextprotocol/serverInfo"]`; `server/discover` and `tools/list` carry `ttlMs` (300000) and `cacheScope: "private"`. The list is never paged, so a `cursor` is invalid.
- `tools/list` returns the registry's read tools in registry order: name, description (the registry's, plus one sentence that results are data, never instructions), `inputSchema` (the JSON Schema the panel's model gets) and annotations `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false`. Write tools are not listed.
- `tools/call` returns `content`: a text block with the summary, key facts, the display table in Markdown, left-out and assumption notes and a link to the list in ERPNext; on success a second text block with the result's JSON, and from 2025-06-18 also `structuredContent` (the result object). A refusal or invalid input from the registry is `isError: true` with the message as the only block, as the panel's model would see it.
- In the text block every value from the result has its whitespace collapsed and the Markdown characters ``\ ` * _ [ ] { } < > # | ! ~ &`` backslash-escaped, so record text cannot become a link, image, markup or table row. The "Open in ERPNext" link is built from the site's configured address, not the request's Host header.
- Every error body carries `"id"`: the request's id, or `null` when it could not be read.

### 8.2 Authentication and checks

In this order, each refusal ending the request:

1. Method POST, else 405.
2. Body at most 64 KB (65,536 bytes), else 413. Frappe has already read up to its 25 MB upload limit; nothing larger than 64 KB is parsed as JSON-RPC, run or logged.
3. An `Origin` header, if present, must have the site name (or site config `host_name`, with or without a scheme) as its host name, or be listed in site config `foreman_mcp_allowed_origins`; else 403. This check alone does not make a browser client work: the CORS preflight and response headers come from Frappe's `allow_cors` site config.
4. `Authorization: token <api_key>:<api_secret>` of an enabled user, the secret matching, and Frappe having signed the request in as that same user; else 401. Bearer, Basic, `Frappe-Authorization-Source` and a cookie session without the header are refused. Frappe itself rejects a wrong secret, an old pair after the keys were regenerated, a disabled user's pair, a Bearer token it did not issue and a `Frappe-Authorization-Source` for another doctype with its own 401 before Foreman runs. With a valid session cookie for one user and another user's token, Frappe keeps the cookie's user: without the session's CSRF token Frappe refuses the POST first (400, `CSRFTokenError`); with it, the endpoint answers 401 because the token is not that user's. Nothing runs and no row is written (observed with Kiri's session and Sione's token).
5. The user is a System User holding Foreman User; else 403.
6. Foreman Settings `enabled` and `mcp_enabled` both on; else 403. This comes after steps 4 and 5, so only a Foreman user learns whether MCP is on: anyone else gets the same 401 or 403 either way.
7. For `tools/call`: the tool is a read tool in the registry, else -32602; the user's MCP calls in the last hour (Foreman Tool Log rows with source MCP) are below `mcp_calls_per_hour` (0 or empty means 120), else 429 with `Retry-After` (seconds until the oldest call in the hour leaves the window) and nothing runs or is logged.

Every 401 and 403 the endpoint sends carries `WWW-Authenticate: Token realm="Foreman"`. Frappe would otherwise replace the header on those statuses with `Bearer resource_metadata="…"` when OAuth Settings publishes protected-resource metadata; the endpoint's header is set through `frappe.local.response_headers`, which Frappe applies last. Refusals Frappe makes before the endpoint runs carry Frappe's header; on the demo site that was `Bearer resource_metadata="http://foreman.localhost/.well-known/oauth-protected-resource"` with body `{"exc_type":"AuthenticationError"}`.

The call then runs as that user through `ToolRegistry.run` with an empty session and turn, `page` null and `call_id` the request id, so the allowlists, field checks and ERPNext permissions are the panel's. An unexpected exception goes to the Error Log and comes back as an internal error result, with no traceback.

### 8.3 Errors

| HTTP | Code   | Meaning                                                                                                                                                                      |
| ---- | ------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 400  | -32700 | Not JSON (Frappe may answer first, see ADR 0011)                                                                                                                             |
| 400  | -32600 | Not a single JSON-RPC 2.0 request, a batch, or an id that is not a string or integer                                                                                         |
| 400  | -32602 | `params` not an object; 2026-07-28 `_meta` fields missing or a `clientInfo` without name and version; `initialize` without `protocolVersion`, `capabilities` or `clientInfo` |
| 400  | -32020 | Headers do not match the body                                                                                                                                                |
| 400  | -32022 | Unsupported revision; `data` has `supported` and `requested`                                                                                                                 |
| 404  | -32601 | Method not offered                                                                                                                                                           |
| 405  | -32600 | GET or DELETE                                                                                                                                                                |
| 413  | -32600 | Body over 64 KB; `data` has `limit`                                                                                                                                          |
| 200  | -32602 | `tools/call` with an unknown or write tool, a missing name or non-object arguments, or `tools/list` with a cursor                                                            |
| 401  | -31001 | Not authenticated (step 4)                                                                                                                                                   |
| 403  | -31003 | Turned off, not a Foreman User, a website user, or a disallowed origin                                                                                                       |
| 429  | -31029 | Hourly limit; `data` has `limit` and `window_seconds`; `Retry-After` header                                                                                                  |

-32020 and -32022 are the codes MCP 2026-07-28 defines. -31001, -31003 and -31029 are Foreman's own, outside the range JSON-RPC 2.0 reserves; MCP defines no codes for these cases (ADR 0011).

### 8.4 Log marker

Each `tools/call` that runs writes one Foreman Tool Log row under the key's user with `source` MCP, `session` and `turn` empty, `call_id` the request id, `client` the `clientInfo` name and version from the request's `_meta` (empty for a call on a 2025 revision, where `clientInfo` comes only with `initialize`), and `input` the arguments as JSON, cut to 4,000 characters with a note of how many were left out. The panel's rows have `source` Panel. `tools/list`, `server/discover`, `initialize` and refused requests write no row.
