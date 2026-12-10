# 0011. The read tools as an MCP server

Status: accepted

## Context

Foreman's read tools already run as the signed-in user, inside the allowlists, and write an audit row per call. People who use another assistant (a desktop chat app, an IDE agent) asked to reach the same answers from there. Exposing ERPNext's REST API to those assistants would skip everything Foreman adds: the allowlists, the field checks, the pre-formatted figures and the log. The Model Context Protocol (MCP) is what those assistants speak.

The site runs Frappe under gunicorn with sync WSGI workers behind nginx. There is no ASGI server in the image and no long-lived connection per user.

## Decision

**A stateless Streamable HTTP endpoint on the Frappe site.** `POST /api/method/foreman.mcp.server.endpoint` answers one JSON-RPC message per request with one JSON response. It never opens an SSE stream, never issues a session id and answers GET and DELETE with 405. The protocol handling lives in `foreman/mcp/protocol.py`, which imports nothing from Frappe and is unit-tested on its own; `foreman/mcp/server.py` is the thin Frappe side.

**Revisions.** The endpoint implements MCP revision 2026-07-28 (the current one, which is stateless: every request carries its protocol version and client capabilities in `params._meta`, and mirrors the method in headers) and, for clients that still begin with `initialize`, the earlier revisions 2025-11-25, 2025-06-18 and 2025-03-26 over the same Streamable HTTP transport. The 2024-11-05 HTTP+SSE transport is not offered. The pages relied on, read at modelcontextprotocol.io on 2026-12-10:

- `specification/versioning` and `specification/2026-07-28/basic/index` (messages, `_meta`, error codes, `resultType`)
- `specification/2026-07-28/basic/transports/streamable-http` and `specification/2025-11-25/basic/transports/streamable-http` (POST only, 202 for notifications, header mirroring, Origin validation, no batches)
- `specification/2026-07-28/server/discover` and `server/utilities/caching` (`server/discover`, `ttlMs`, `cacheScope`)
- `specification/2026-07-28/server/tools` and `specification/2025-06-18/server/tools` (`tools/list`, `tools/call`, `structuredContent`, `isError`, annotations)
- `specification/2025-11-25/basic/lifecycle` (`initialize` and version negotiation for the earlier revisions)
- `specification/2026-07-28/basic/authorization` and `basic/security_best_practices` (authorization is optional over HTTP; tokens must be issued for the server; DNS rebinding)
- `schema/2026-07-28/schema.ts` for the exact shapes and codes
- The official Python SDK, `mcp` 2.3.0 on PyPI, its `streamable_http` client and its list of known versions, to check that its client negotiates with this server

**Written directly, not with the SDK.** The official Python SDK is built on Starlette, uvicorn, anyio and SSE: an ASGI application with streams and sessions. Mounting it inside Frappe's sync WSGI request cycle would mean a second web server or an event loop per request, plus about ten new packages in the image, for a server that needs none of streaming, sessions, sampling or notifications. The subset Foreman uses (four methods, one message per request) is about 450 lines of plain Python with no new dependency. The SDK is still the reference: its client is used to test the endpoint on the running site.

**Read tools only.** `tools/list` offers the registry's read tools, with the same descriptions and input schemas the panel's model gets. Write tools (`propose_*`, `add_*`) are left out and cannot be called: a proposal is a docket that a person signs off in the panel, and nothing outside the panel can show that docket or take the click. This is a deliberate limit, not a gap to close later.

**Authentication with the user's own API key.** A caller sends `Authorization: token <api_key>:<api_secret>`, the key pair Frappe issues per user. Frappe verifies it and signs the request in as that user; the endpoint then checks the pair again itself and refuses anything else: no header, another scheme (Bearer, Basic), a cookie session of a different user, a website user, or a user without the Foreman User role. A browser cookie alone never reaches a tool, so there is no CSRF path, and a request with an `Origin` header must come from the site's own host name or from site config `foreman_mcp_allowed_origins`. OAuth is not offered; the revisions above make it optional, and a per-user key is what ERPNext administrators already manage.

**Same checks, same log.** Each call runs through the same registry, as the key's user, with the same allowlists and ERPNext permissions as a panel turn; a refusal comes back as a tool result with `isError` and the panel's wording. Each call writes a Foreman Tool Log row under that user with `source` MCP, the client's reported name and version, and no session or turn.

**Its own rate limit.** MCP calls are counted per user per hour against `mcp_calls_per_hour` (120 by default), apart from the panel's 30 messages an hour. A panel message runs a model call and up to a dozen tools; an MCP call runs one tool and no model, so sharing one budget would let a busy client lock its user out of the panel, or let the panel limit throttle cheap reads. Over the limit the endpoint answers HTTP 429 without running or logging the call.

**Off by default.** A checkbox in Foreman Settings (`mcp_enabled`) turns the endpoint on; migrate leaves it off. The demo seed turns it on but creates no API keys.

## Consequences

- Any MCP client that can send a custom header can use Foreman's read tools with that user's permissions, and every call is in the same audit log as the panel's.
- Records are data, not instructions: every tool description and the server's instructions say so. The structural protection of the panel (no tool writes) holds here too, but what the other assistant does with the text is outside Foreman's control.
- An API secret is a long-lived bearer credential. Whoever holds it reads as that user until an administrator regenerates or removes the key. There is no per-client scope or expiry; that would need OAuth.
- The figures leave the site through the other assistant, to whichever model provider it uses. Turning the setting on is a data-sharing decision for the business, not only a technical one.
- Frappe parses a JSON body before Foreman sees it, so a body that is not valid JSON gets Frappe's own error rather than a JSON-RPC parse error, and a wrong secret gets Frappe's own 401 page. Both are still refusals.
- The protocol subset is ours to keep current. A new MCP revision means reading its changelog and updating `protocol.py` and its tests; a client that speaks only a newer revision gets a clear unsupported-version error listing the revisions offered.
