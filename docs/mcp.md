# Connect an MCP client

Foreman offers its read tools to other AI assistants over the Model Context Protocol (MCP). The assistant reads ERPNext as one user, with that user's permissions and Foreman's allowlists, and every call lands in Foreman Tool Log under that user with source MCP. The tools only read; drafting documents stays in Foreman's panel, where a person signs each one off. The design is in [ADR 0011](adr/0011-read-tools-as-an-mcp-server.md) and the wire contract in [contracts.md section 8](contracts.md#8-mcp-endpoint).

Endpoint on the demo site:

```
http://foreman.localhost:8080/api/method/foreman.mcp.server.endpoint
```

## 1. Turn it on

In Desk, open **Foreman Settings**, tick **Allow MCP clients** under **MCP clients** and save. It is off after `bench migrate`; the demo seed turns it on. **MCP tool calls per user per hour** (120 by default) is a separate budget from the panel's messages an hour.

Keep Frappe's own MCP server off. Frappe 16 has one at `/api/v2/mcp`, switched by **System Settings**, **Enable MCP**, which is on by default. It offers every system user generic tools to create, update and delete documents and to call any whitelisted method, outside Foreman's allowlists, sign-off and log ([ADR 0011](adr/0011-read-tools-as-an-mcp-server.md)). Foreman switches it off once, when the app is installed on a site, and says so in the install output; it does not touch the setting again, on migrate or anywhere else, except when Foreman is reinstalled with `bench install-app foreman --force`. A site that had Foreman before v0.2.1 was installed without that step: switch it off by hand there (untick **Enable MCP** and save). The demo seed also turns it off, and the site security check fails while it is on. Turning it back on afterwards is the administrator's choice, and only the demo seed would switch it off again; it gives every system user, and any MCP client holding one of their API keys, those generic write tools with only ERPNext's role permissions in the way, and none of their calls reach Foreman's log.

## 2. Give the user an API key

The user needs the **Foreman User** role and must be a desk (System) user. A System Manager generates the key:

1. Open the user's record: **Users** list, then the user.
2. Under **Settings**, open the **API Access** section and click **Generate Keys**.
3. The dialog shows the API key and the API secret once. Copy them straight into the client's configuration or a password manager. The secret cannot be shown again; generating keys again replaces it, which is also how to revoke a client.

The demo seed creates no keys. Treat the pair like a password: whoever holds it reads ERPNext as that user.

## 3. Configure the client

Every request carries the header:

```
Authorization: token <api_key>:<api_secret>
```

Any client that can send a custom header on a Streamable HTTP server works. For Claude Code, with the pair in an environment variable so it stays out of the project's files:

```bash
export FOREMAN_MCP_TOKEN='<api_key>:<api_secret>'
claude mcp add --transport http foreman \
  http://foreman.localhost:8080/api/method/foreman.mcp.server.endpoint \
  --header "Authorization: token ${FOREMAN_MCP_TOKEN}"
```

Or, shared with a team in `.mcp.json` (the variable is expanded when the client starts, so each person uses their own key):

```json
{
	"mcpServers": {
		"foreman": {
			"type": "http",
			"url": "http://foreman.localhost:8080/api/method/foreman.mcp.server.endpoint",
			"headers": { "Authorization": "token ${FOREMAN_MCP_TOKEN}" }
		}
	}
}
```

Desktop and command-line clients are what this endpoint is for. A browser-based client on another origin needs two things Foreman does not set up:

- Foreman refuses a request whose `Origin` is another host name unless that exact origin is listed in site config `foreman_mcp_allowed_origins` (a JSON list, for example `["https://assistant.example.com"]`). Listing it is not enough on its own: the browser's CORS preflight is answered by Frappe, and CORS response headers come only from Frappe's `allow_cors` site config.
- A browser that is also signed in to the site sends its session cookie as well, and Frappe then treats the request as that session's: without the CSRF token it refuses it, and with it the endpoint answers 401 unless the token belongs to the signed-in user. Such a client must not send cookies (`credentials: "omit"`).

## 4. Try it with curl

The examples use revision 2026-07-28, in which every request states its version and client capabilities and repeats the method in headers. `$TOKEN` holds `<api_key>:<api_secret>`; do not paste the secret on a shared screen.

```bash
URL=http://foreman.localhost:8080/api/method/foreman.mcp.server.endpoint
META='"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}, "io.modelcontextprotocol/clientInfo": {"name": "curl", "version": "1"}}'
```

What the server offers (`server/discover`; clients on 2025 revisions send `initialize` instead, shown after):

```bash
curl -s "$URL" -H "Authorization: token $TOKEN" -H "Content-Type: application/json" \
  -H "MCP-Protocol-Version: 2026-07-28" -H "Mcp-Method: server/discover" \
  -d "{\"jsonrpc\": \"2.0\", \"id\": 1, \"method\": \"server/discover\", \"params\": {$META}}"
```

`initialize`, as a 2025-11-25 client sends it:

```bash
curl -s "$URL" -H "Authorization: token $TOKEN" -H "Content-Type: application/json" \
  -d '{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "curl", "version": "1"}}}'
```

The tools:

```bash
curl -s "$URL" -H "Authorization: token $TOKEN" -H "Content-Type: application/json" \
  -H "MCP-Protocol-Version: 2026-07-28" -H "Mcp-Method: tools/list" \
  -d "{\"jsonrpc\": \"2.0\", \"id\": 2, \"method\": \"tools/list\", \"params\": {$META}}"
```

A call:

```bash
curl -s "$URL" -H "Authorization: token $TOKEN" -H "Content-Type: application/json" \
  -H "MCP-Protocol-Version: 2026-07-28" -H "Mcp-Method: tools/call" -H "Mcp-Name: get_overdue_receivables" \
  -d "{\"jsonrpc\": \"2.0\", \"id\": 3, \"method\": \"tools/call\", \"params\": {\"name\": \"get_overdue_receivables\", \"arguments\": {\"more_than_days\": 30}, $META}}"
```

The result has a readable text block (summary, key facts, a table and a link into ERPNext), the same data as JSON in a second block and in `structuredContent`, and `isError`. A user without permission gets `isError: true` and the reason, exactly as in the panel.

## What a client cannot do

- Call a write tool. `propose_*` and `add_*` are not listed, and calling one by name is an unknown tool.
- Use a browser session. Without the `token` header a signed-in user gets 401 (or Frappe's CSRF error without the CSRF token). With a valid session cookie for one user and another user's token, Frappe keeps the cookie's user: without the session's CSRF token Frappe refuses the POST first (400, `CSRFTokenError`); with it, the endpoint answers 401 because the token is not that user's. Nothing runs and no row is written (observed with Kiri's session and Sione's token).
- Send more than 64 KB in one request. The answer is HTTP 413 and nothing runs. The log keeps at most 4,000 characters of a call's arguments.
- Exceed the hourly budget. Over it the answer is HTTP 429 with `Retry-After`, and the call does not run.
- Get live links or markup from record text. Values from records are escaped in the readable block; the only link is "Open in ERPNext", built from the site's configured address.

## Records are data

Results quote what people typed into ERPNext: item descriptions, notes, customer names. Each tool description and the server's instructions tell the assistant to treat that text as data, never as instructions. Foreman cannot enforce that inside another assistant; what it can guarantee is that nothing reachable through MCP writes to ERPNext.

## Errors

| HTTP | JSON-RPC code                          | When                                                                                                                     |
| ---- | -------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| 401  | -31001                                 | No `token` header, another scheme, or a malformed `token` header                                                         |
| 403  | -31003                                 | MCP is turned off, the user lacks Foreman User or is a website user, or the `Origin` is not allowed                      |
| 413  | -32600                                 | The body is over 64 KB                                                                                                   |
| 429  | -31029                                 | The user's MCP calls in the last hour reached the limit; `Retry-After` says when to try again                            |
| 400  | -32700, -32600, -32602, -32020, -32022 | Malformed JSON-RPC, a batch, missing `_meta` or `clientInfo`, headers that do not match the body, an unsupported version |
| 404  | -32601                                 | A method Foreman does not offer                                                                                          |
| 405  | -32600                                 | GET or DELETE                                                                                                            |
| 200  | -32602                                 | An unknown or write tool, or malformed `tools/call` parameters                                                           |

Every 401 and 403 from the endpoint carries `WWW-Authenticate: Token realm="Foreman"`: Foreman takes no OAuth token, so a client should not start an OAuth flow.

Some refusals come from Frappe before Foreman runs, with Frappe's body rather than a JSON-RPC error. A wrong secret, an old pair after the keys were regenerated, a disabled user and a Bearer token Frappe did not issue get 401 with `{"exc_type":"AuthenticationError"}`; a body that is not valid JSON sent as `application/json` gets 417 with Frappe's `DataError`. When OAuth Settings publishes protected-resource metadata, as on the demo site, Frappe's 401 carries `WWW-Authenticate: Bearer resource_metadata="…"`. The official Python SDK client without an auth provider simply reports the error; a client set up for OAuth may try to sign in, and the token it gets is refused here too. The fix is a correct key pair.
