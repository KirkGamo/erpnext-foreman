# 0011. The read tools as an MCP server

Status: accepted

## Context

Foreman's read tools already run as the signed-in user, inside the allowlists, and write an audit row per call. People who use another assistant (a desktop chat app, an IDE agent) asked to reach the same answers from there. Exposing ERPNext's REST API to those assistants would skip everything Foreman adds: the allowlists, the field checks, the pre-formatted figures and the log. The Model Context Protocol (MCP) is what those assistants speak.

The site runs Frappe under gunicorn with sync WSGI workers behind nginx. There is no ASGI server in the image and no long-lived connection per user.

Frappe 16 ships its own MCP server, read in the installed source (`frappe/mcp/`, Frappe 16.65):

- It is served at `POST /api/v2/mcp` and switched by System Settings `enable_mcp`, which **defaults to on**. Every System User may connect, plus the roles in `additional_mcp_roles`. It accepts the same `token` key pair, a session cookie or an OAuth bearer token; with OAuth Settings publishing protected-resource metadata it advertises an `mcp` scope.
- Its tools are a fixed tuple in `frappe/mcp/tools/__init__.py`: search and describe doctypes and methods, list, get and count documents, **create, update and delete documents**, and **call any whitelisted method** or document method (submit, cancel). Each runs through the REST API v2 handlers, so ERPNext permissions apply. There is no hook for an app to add a tool.
- It speaks 2026-07-28 and 2025-11-25 statelessly, much as this endpoint does.

## Decision

**A stateless Streamable HTTP endpoint on the Frappe site.** `POST /api/method/foreman.mcp.server.endpoint` answers one JSON-RPC message per request with one JSON response. It never opens an SSE stream, never issues a session id and answers GET and DELETE with 405. The protocol handling lives in `foreman/mcp/protocol.py`, which imports nothing from Frappe and is unit-tested on its own; `foreman/mcp/server.py` is the thin Frappe side.

**Not Frappe's built-in server, which must stay off.** Foreman cannot register its tools with Frappe's server, short of patching core. The nearest alternative, a whitelisted Foreman method called through Frappe's `call_method` tool, would put Foreman's reads behind a server that offers the same client generic create, update, delete, submit and cancel. ERPNext permissions would still apply, but Foreman's allowlists, its read-only promise, its sign-off and its audit log would not. Frappe's server is the REST API in MCP form; the reason for this endpoint is to offer less than that. On a Foreman site `enable_mcp` should be off: the demo seed turns it off, the site security check fails while it is on, and [mcp.md](../mcp.md) tells administrators to keep it off. Turning it off on an installed production site is an administrator's step, not something the app forces on migrate.

**Revisions.** The endpoint implements MCP revision 2026-07-28 (the current one, which is stateless: every request carries its protocol version and client capabilities in `params._meta`, and mirrors the method in headers) and, for clients that still begin with `initialize`, the earlier revisions 2025-11-25, 2025-06-18 and 2025-03-26 over the same Streamable HTTP transport. The 2024-11-05 HTTP+SSE transport is not offered. The pages relied on, read at modelcontextprotocol.io on 2026-12-10:

- `specification/versioning` and `specification/2026-07-28/basic/index` (messages, `_meta`, error codes, `resultType`)
- `specification/2026-07-28/basic/transports/streamable-http` and `specification/2025-11-25/basic/transports/streamable-http` (POST only, 202 for notifications, header mirroring, Origin validation, no batches)
- `specification/2026-07-28/server/discover` and `server/utilities/caching` (`server/discover`, `ttlMs`, `cacheScope`)
- `specification/2026-07-28/server/tools` and `specification/2025-06-18/server/tools` (`tools/list`, `tools/call`, `structuredContent`, `isError`, annotations)
- `specification/2025-11-25/basic/lifecycle` (`initialize` and version negotiation for the earlier revisions)
- `specification/2026-07-28/basic/authorization` and `basic/security_best_practices` (authorization is optional over HTTP; tokens must be issued for the server; DNS rebinding)
- `schema/2026-07-28/schema.ts` for the exact shapes and codes
- The official Python SDK, `mcp` 2.3.0 on PyPI, its `streamable_http` client and its list of known versions, to check that its client negotiates with this server

**Where this endpoint differs from Frappe's, and why.**

- _No version header._ Frappe assumes 2025-11-25, the one earlier revision it supports. This endpoint assumes 2025-03-26, which the 2025-06-18 and 2025-11-25 transports tell a server to assume when nothing else identifies the version. Without a session there is nothing else, and the only effect is that such a reply carries no `structuredContent`.
- _Cache scope._ `server/discover` and `tools/list` say `cacheScope: "private"`, as Frappe's do. The list is the same for every user today, but it is served only to an authenticated caller, and "public" would let a shared cache reuse it across credentials if that ever changed.
- _`ping`_ is answered on every revision, as Frappe does. 2026-07-28 no longer defines it, but an empty result costs nothing and a client that still pings keeps working.
- _`clientInfo`_ is required on `initialize` (2025-11-25's `Implementation` has a required name and version) and, when present in 2026-07-28 `_meta`, must have both; otherwise -32602.
- _Error codes._ -32020 (header mismatch) and -32022 (unsupported protocol version) are the codes 2026-07-28 defines, used as defined. The schema gives MCP -32020 to -32099, leaves -32000 to -32019 to implementations (and SDKs already use them), and defines no code for authentication, authorisation or rate limits, which the transport signals by HTTP status. Frappe sends -32600 with 401 and 403. This endpoint uses its own -31001, -31003 and -31029 alongside 401, 403 and 429. Those codes sit outside the range JSON-RPC 2.0 reserves, where application codes belong, and they let a client that reads only the body tell the cases apart. Neither choice is wrong by the specification.

**Written directly, not with the SDK.** PLAN.md section 6a pinned the official Python SDK, `mcp` 2.3, for this item; this is a deliberate deviation from that plan. The SDK is built on Starlette, uvicorn, anyio and SSE: an ASGI application with streams and sessions. Mounting it inside Frappe's sync WSGI request cycle would mean a second web server or an event loop per request, plus about ten new packages in the image, for a server that needs none of streaming, sessions, sampling or notifications. The subset Foreman uses (five methods, one message per request) is about 550 lines of plain Python with no new dependency. Frappe reached the same conclusion for its own server. The SDK is still the reference: its client is used to test the endpoint on the running site.

**Read tools only.** `tools/list` offers the registry's read tools, with the same descriptions and input schemas the panel's model gets. Write tools (`propose_*`, `add_*`) are left out and cannot be called: a proposal is a docket that a person signs off in the panel, and nothing outside the panel can show that docket or take the click. This is a deliberate limit, not a gap to close later.

**Authentication with the user's own API key.** A caller sends `Authorization: token <api_key>:<api_secret>`, the key pair Frappe issues per user. Frappe verifies it and signs the request in as that user. The endpoint then checks the pair again itself, before it reads any setting, and refuses anything else: no header, another scheme (Bearer, Basic), a cookie session of a different user, a website user, or a user without the Foreman User role. A browser cookie alone never reaches a tool, and a request with an `Origin` header must come from the site's own host name or from site config `foreman_mcp_allowed_origins`. OAuth is not offered; the revisions above make it optional, and a per-user key is what ERPNext administrators already manage.

**The 401 challenge.** When OAuth Settings publishes protected-resource metadata (`show_protected_resource_metadata`, on for this site), Frappe's `process_response` replaces `WWW-Authenticate` on every 401 and 403 with `Bearer resource_metadata="…"`. That would send an MCP client into an OAuth flow for a token this endpoint then refuses. The endpoint sets `WWW-Authenticate: Token realm="Foreman"` through `frappe.local.response_headers`, which Frappe applies after its own, so its 401 and 403 replies carry the Token challenge. Frappe's own refusals that happen before the endpoint runs (a wrong secret, a CSRF failure) keep Frappe's header. OAuth Settings are not changed: the setting serves the rest of the site, and what MCP clients do on these replies is recorded in the site verification, not assumed.

**Same checks, same log.** Each call runs through the same registry, as the key's user, with the same allowlists and ERPNext permissions as a panel turn; a refusal comes back as a tool result with `isError` and the panel's wording. Each call writes a Foreman Tool Log row under that user with `source` MCP, the client's reported name and version, and no session or turn. A body over 64 KB is refused with 413 before it is read, and the log keeps at most 4,000 characters of a call's arguments.

**Its own rate limit.** MCP calls are counted per user per hour against `mcp_calls_per_hour` (120 by default), apart from the panel's 30 messages an hour. A panel message runs a model call and up to a dozen tools; an MCP call runs one tool and no model, so sharing one budget would let a busy client lock its user out of the panel, or let the panel limit throttle cheap reads. Over the limit the endpoint answers HTTP 429 with `Retry-After`, without running or logging the call.

**Readable text is inert.** The text block renders the result as Markdown for a person, but every value taken from a record (summary, key facts, table cells, notes) has its Markdown control characters escaped and its whitespace collapsed. A description such as `[Pay here](https://…)` cannot become a link in a client that renders Markdown. The one live link, "Open in ERPNext", is built from the site's configured address (`get_url(allow_header_override=False)`), never from the request's Host header.

**Off by default.** A checkbox in Foreman Settings (`mcp_enabled`) turns the endpoint on; migrate leaves it off. The demo seed turns it on but creates no API keys.

## Consequences

- Any MCP client that can send a custom header can use Foreman's read tools with that user's permissions, and every call is in the same audit log as the panel's.
- Records are data, not instructions: every tool description and the server's instructions say so. The structural protection of the panel (no tool writes) holds here too, but what the other assistant does with the text is outside Foreman's control. A bare URL in a record is still text a client may choose to link.
- An API secret is a long-lived bearer credential. Whoever holds it reads as that user until an administrator regenerates or removes the key. There is no per-client scope or expiry; that would need OAuth.
- The same key also works against Frappe's REST API, and against Frappe's MCP server if that is on. This endpoint narrows what an MCP client is offered; it does not narrow what the key can do elsewhere.
- The figures leave the site through the other assistant, to whichever model provider it uses. Turning the setting on is a data-sharing decision for the business, not only a technical one.
- Frappe handles some requests before Foreman sees them. A body that is not valid JSON gets Frappe's own error rather than a JSON-RPC parse error. A wrong secret gets Frappe's own 401, with Frappe's Bearer challenge when OAuth metadata is published. A POST carrying a session cookie without a CSRF token gets Frappe's CSRF error. Frappe reads bodies up to its 25 MB upload limit before the 64 KB check. All of these are still refusals.
- Browser-based clients on another origin need more than `foreman_mcp_allowed_origins`: the CORS preflight and the CORS response headers come from Frappe's `allow_cors` site config, which this endpoint does not set.
- The protocol subset is ours to keep current. A new MCP revision means reading its changelog and updating `protocol.py` and its tests; a client that speaks only a newer revision gets a clear unsupported-version error listing the revisions offered.
