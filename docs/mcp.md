# Connect an MCP client

Foreman offers its read tools to other AI assistants over the Model Context Protocol (MCP). The assistant reads ERPNext as one user, with that user's permissions and Foreman's allowlists, and every call lands in Foreman Tool Log under that user with source MCP. The tools only read; drafting documents stays in Foreman's panel, where a person signs each one off. The design is in [ADR 0011](adr/0011-read-tools-as-an-mcp-server.md) and the wire contract in [contracts.md section 8](contracts.md#8-mcp-endpoint).

Endpoint on the demo site:

```
http://foreman.localhost:8080/api/method/foreman.mcp.server.endpoint
```

## 1. Turn it on

In Desk, open **Foreman Settings**, tick **Allow MCP clients** under **MCP clients** and save. It is off after `bench migrate`; the demo seed turns it on. **MCP tool calls per user per hour** (120 by default) is a separate budget from the panel's messages an hour.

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

A browser-based client that sends an `Origin` header from another host name is refused unless that exact origin is listed in site config `foreman_mcp_allowed_origins` (a JSON list, for example `["https://assistant.example.com"]`).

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
- Use a browser session. Without the `token` header the endpoint answers 401, even for a signed-in user.
- Exceed the hourly budget. Over it the answer is HTTP 429 and the call does not run.

## Records are data

Results quote what people typed into ERPNext: item descriptions, notes, customer names. Each tool description and the server's instructions tell the assistant to treat that text as data, never as instructions. Foreman cannot enforce that inside another assistant; what it can guarantee is that nothing reachable through MCP writes to ERPNext.

## Errors

| HTTP | JSON-RPC code                          | When                                                                                                     |
| ---- | -------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| 401  | -31001                                 | No `token` header, a wrong pair, or a pair for another user than the session                             |
| 403  | -31003                                 | MCP is turned off, the user lacks Foreman User or is a website user, or the `Origin` is not allowed      |
| 429  | -31029                                 | The user's MCP calls in the last hour reached the limit                                                  |
| 400  | -32700, -32600, -32602, -32020, -32022 | Malformed JSON-RPC, a batch, missing `_meta`, headers that do not match the body, an unsupported version |
| 404  | -32601                                 | A method Foreman does not offer                                                                          |
| 405  | -32600                                 | GET or DELETE                                                                                            |
| 200  | -32602                                 | An unknown or write tool, or malformed `tools/call` parameters                                           |

A body that is not valid JSON, or a wrong secret, can also get Frappe's own error page instead of a JSON-RPC error; it is still a refusal.
