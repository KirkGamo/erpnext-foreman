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
- A **session** is one conversation. A **turn** is one user message and everything Foreman does in response.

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
class ToolContext:
    user: str                # the signed-in user the turn runs as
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

@dataclass(frozen=True)
class Trace:
    doctype: str | None                # record type read, or None for a report
    report: str | None
    filters: JsonValue                 # filters as applied
    row_count: int                     # rows returned to the model
    total_count: int | None            # rows matching, when known
    list_route: str | None             # Desk route that shows the same result, e.g. "/app/sales-invoice?status=Overdue"

@dataclass(frozen=True)
class DocRef:
    doctype: str
    name: str
    title: str | None
    status: str | None                 # the document's own status wording
    indicator: str | None              # ERPNext indicator colour: green, orange, red, blue, gray, ...
```

### 1.2 Rules every handler follows

1. Runs as `ctx.user`. Reads go through `frappe.get_list` or documents loaded with permission checks. `ignore_permissions` is never set.
2. Refuses any doctype or report that is not on the allowlist in Foreman Settings, with `is_error=True` and a message the model can relay.
3. Returns at most 50 rows and only the fields the tool declares; `total_count` says how many matched.
4. Never raises for an expected failure (no permission, not found, validation error). It returns `is_error=True` with a plain-language `content` so the model can recover or explain. Unexpected exceptions propagate; the loop converts them to an error result and logs them.
5. Money, quantities and dates are returned as raw values plus the currency or unit, never pre-formatted strings.
6. A `WRITE` handler validates the proposed document with ERPNext (so totals and taxes are computed by ERPNext), stores a pending action, and returns its `action_id` with a `content` that tells the model the proposal is waiting for the user's sign-off. It inserts nothing.

### 1.3 Registry

```python
class ToolRegistry:
    def register(self, spec: ToolSpec) -> None        # raises on duplicate or invalid name
    def get(self, name: str) -> ToolSpec              # raises KeyError
    def schemas(self) -> list[ToolSchema]             # name, description, input_schema; stable order
    def run(self, name: str, raw_input: JsonValue, ctx: ToolContext) -> ToolResult
```

`run` validates `raw_input` against `input_model` before calling the handler. A validation failure becomes an error result listing the invalid fields. `schemas()` returns tools in registration order so the request prefix stays identical between calls.

## 2. LLM client

`foreman/agent/llm.py`. Provider-neutral, so the loop does not know which model is behind it.

```python
class LLMClient(Protocol):
    def stream_turn(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        on_text: Callable[[str], None],
        should_stop: Callable[[], bool],
    ) -> AssistantTurn: ...

@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    blocks: tuple[TextBlock | ToolCallBlock | ToolResultBlock, ...]
    raw: JsonValue | None = None       # provider's own representation of an assistant turn

@dataclass(frozen=True)
class AssistantTurn:
    text: str
    tool_calls: tuple[ToolCallBlock, ...]      # id, name, input
    stop_reason: Literal["end_turn", "tool_use", "max_tokens", "refusal", "stopped"]
    usage: Usage                               # input, output, cache_read, cache_write tokens
    raw: JsonValue                             # stored and replayed verbatim on later calls
```

Rules:

- **History is append-only.** When an assistant message has `raw`, the client replays it exactly as the provider returned it, including any reasoning blocks. Earlier messages are never edited, reordered or dropped.
- All tool results for one assistant turn go back in a single user message, in the order the calls were made.
- Transport failures raise `LLMUnavailable`; rate limits raise `LLMRateLimited` with `retry_after`. The client does its own bounded retries first.
- Implementations: `AnthropicClient`, `ScriptedClient` (returns scripted turns; used by tests and replay mode). A client for OpenAI-compatible endpoints can be added without touching the loop.

## 3. Agent loop and storage

`foreman/agent/loop.py`.

```python
def run_turn(
    *,
    session_id: str,
    turn_id: str,
    user_text: str,
    page: PageContext | None,
    llm: LLMClient,
    registry: ToolRegistry,
    store: Store,
    emit: Callable[[Event], None],
    limits: Limits,
    clock: Callable[[], datetime],
) -> TurnOutcome
```

```python
class Store(Protocol):
    def load_history(self, session_id: str) -> list[Message]
    def append_message(self, session_id: str, turn_id: str, message: Message, meta: MessageMeta) -> str
    def log_tool_call(self, entry: ToolLogEntry) -> None
    def is_stop_requested(self, session_id: str, turn_id: str) -> bool

@dataclass(frozen=True)
class Limits:
    max_tool_rounds: int = 12
    turn_timeout_seconds: int = 90
    max_session_turns: int = 40
```

Behaviour:

1. Append the user message, emit `turn_started`.
2. Call the model. Forward text through `text_delta` events.
3. For each tool call: emit `activity` (running), run the tool, log it, emit `activity` (done or error). If a result carries `action_id`, emit `action_proposed`.
4. Append the assistant message and one user message holding all tool results; repeat from step 2 while the model asks for tools and limits allow.
5. On `end_turn`, emit `turn_completed`. On a limit, timeout, refusal, stop request or provider failure, emit `turn_failed` with the matching code. What was already stored stays stored.

A signed-off action is recorded in history as a new user-role note (`Action <id> approved: created Purchase Order PUR-ORD-2026-00012 as a draft.`), so later turns know about it without any earlier message changing.

## 4. Events

Realtime event name: `foreman_event`, published to the turn's user only. Every payload has this envelope:

```json
{ "v": 1, "session": "…", "turn": "…", "seq": 7, "type": "…" }
```

`seq` starts at 1 and increases by 1 within a turn. A client that sees a gap, or reconnects, calls `get_session` and re-renders from stored state.

| `type` | Additional fields | Meaning |
|---|---|---|
| `turn_started` | `message_id` | The user message is stored and work has begun |
| `activity` | `call_id`, `state` (`running`, `done`, `error`), `label`, `summary`, `trace`, `refs` | A tool started or finished. `summary`, `trace`, `refs` are present once it has finished |
| `text_delta` | `text` | Next piece of the answer |
| `action_proposed` | `action` (see 4.1) | A document is waiting for sign-off |
| `turn_completed` | `message_id`, `text`, `refs`, `stop_reason`, `usage` | The turn is finished; `text` is the full answer |
| `turn_failed` | `code`, `message`, `retryable` | The turn ended without an answer |
| `action_updated` | `action_id`, `status`, `doc`, `message` | A pending action was executed, discarded, expired or failed |

`turn_failed.code` is one of `model_unreachable`, `rate_limited`, `timeout`, `tool_limit`, `session_full`, `refused`, `stopped`, `not_configured`, `internal`. `message` is ready to show to the user.

### 4.1 Action preview (the docket)

```json
{
  "id": "…",
  "kind": "create",
  "doctype": "Purchase Order",
  "title": "Purchase order",
  "fields": [ { "label": "Supplier", "value": "Pacific Fasteners Ltd" } ],
  "items": {
    "columns": [ { "key": "item", "label": "Item", "type": "text" },
                 { "key": "qty", "label": "Qty", "type": "number" },
                 { "key": "rate", "label": "Rate", "type": "currency" } ],
    "rows": [ { "item": "M20 x 60 bolt, gr 8.8", "qty": 2000, "rate": 0.84 } ]
  },
  "totals": [ { "label": "Subtotal", "value": 1680.0, "type": "currency" },
              { "label": "GST 15%", "value": 252.0, "type": "currency" },
              { "label": "Total", "value": 1932.0, "type": "currency", "emphasis": true } ],
  "currency": "NZD",
  "notice": null,
  "primary_label": "Create draft purchase order",
  "expires_at": "2026-12-10T03:30:00Z"
}
```

`kind` is `create`, `update` or `submit`. Column and total `type` is `text`, `number`, `currency`, `date` or `doc`. `notice` carries the one-sentence warning shown for a submit. Every number in the preview comes from the validated ERPNext document.

## 5. HTTP API

Whitelisted methods in `foreman/api.py`, called as `/api/method/foreman.api.<name>`. All require a signed-in user with the **Foreman User** role. State-changing methods accept POST only.

| Method | HTTP | Arguments | Returns |
|---|---|---|---|
| `send_message` | POST | `text`, `session` (optional), `page` (optional) | `{ session, turn, message_id }`; the turn runs on a background worker |
| `stop_turn` | POST | `session`, `turn` | `{ stopped: true }` |
| `confirm_action` | POST | `action` | `{ action_id, status, doc, message }` |
| `discard_action` | POST | `action` | `{ action_id, status }` |
| `get_session` | GET | `session` | `{ session, messages, pending_actions, running_turn }` |
| `list_sessions` | GET | `start`, `page_length` | `{ sessions: [ { name, title, last_message_at } ] }` |
| `get_starter_prompts` | GET | `page` (optional) | `{ prompts: [ "…" ] }` |

`page` is `{ "view": "form" | "list" | "workspace" | "other", "doctype": "…", "docname": "…", "route": "/app/…" }`.

Rules:

- `send_message` rejects empty text, text over 4,000 characters, a session that belongs to another user, a session with a turn already running, and a user over the hourly limit. Each rejection has a clear message.
- `confirm_action` executes a pending action exactly once. Repeating the call returns the first result. Only the user who was asked can confirm, and only before `expires_at`.
- Whether Foreman is enabled, and the user's display name, arrive in Desk's boot data under `foreman`, so the panel needs no request before it is opened.

## 6. Doctypes

All in module **Foreman**. Users see only their own sessions, messages and actions; System Manager sees everything.

**Foreman Settings** (single)

| Field | Type | Default |
|---|---|---|
| `enabled` | Check | 1 |
| `provider` | Select: Anthropic, OpenAI-compatible, Scripted | Anthropic |
| `model` | Data | `claude-opus-5-5` |
| `effort` | Select: low, medium, high | medium |
| `api_key` | Password | empty; falls back to the `ANTHROPIC_API_KEY` environment variable |
| `base_url` | Data | empty; used by the OpenAI-compatible provider |
| `max_tool_rounds` | Int | 12 |
| `turn_timeout_seconds` | Int | 90 |
| `messages_per_hour` | Int | 30 |
| `action_expiry_minutes` | Int | 30 |
| `allowed_doctypes` | Table of Foreman Allowed DocType | seeded with the demo allowlist |

**Foreman Allowed DocType** (child table): `document_type` (Link to DocType), `allow_create`, `allow_update`, `allow_submit` (Check).

**Foreman Chat Session**: `title`, `user`, `status` (Open, Archived), `last_message_at`, `turn_count`, `input_tokens`, `output_tokens`, `cache_read_tokens`.

**Foreman Chat Message**: `session`, `turn`, `seq`, `role` (user, assistant, note), `text`, `payload` (JSON: the message as replayed to the model), `activity` (JSON: finished activity entries, for re-rendering), `refs` (JSON), `stop_reason`, `input_tokens`, `output_tokens`.

**Foreman Action**: `session`, `turn`, `tool_name`, `kind`, `reference_doctype`, `payload` (JSON: the document to write), `preview` (JSON: section 4.1), `status` (Pending, Executed, Discarded, Expired, Failed), `requested_for` (user), `expires_at`, `decided_at`, `result_doctype`, `result_name`, `error`.

**Foreman Tool Log**: `session`, `turn`, `call_id`, `user`, `tool_name`, `input` (JSON), `summary`, `row_count`, `is_error`, `duration_ms`.

Foreman Action and Foreman Tool Log together are the audit trail: every read, every proposal, every decision and every write, with who and when.

## 7. Roles

| Role | Can |
|---|---|
| Foreman User | Use the panel; read own sessions, messages, actions and tool log entries |
| System Manager | Everything above for all users, plus Foreman Settings |

Holding **Foreman User** grants no access to ERP data. What Foreman can read or propose for a user is exactly what that user's ERPNext roles allow, further narrowed by the allowlist.
