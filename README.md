# Foreman for ERPNext

Foreman is an assistant inside ERPNext Desk that answers questions from the ERP's own records and prepares documents for a person to sign off. This repository holds the Frappe app and a Docker Compose stack that runs ERPNext v16.63.0 with six months of demo data for Tasman Ridge Structures Ltd, a fictional New Zealand steel fabrication and construction company. I built it to show what life on ERPNext could look like for a fabricator moving from Microsoft Dynamics 365 Finance and Operations, and how an AI assistant can sit inside an ERP without going around its permissions.

## What Foreman does

- **Answers from the records, with the trace.** Stock, projects, overdue invoices, purchase orders, reorder levels, prices, what a build is short of and where a heat of steel went, each read live as the signed-in user. Every answer can show what was read: the record type, the filters and the row count, with a link to the same list in Desk.
- **Prepares documents, never saves them on its own.** Purchase orders, quotations, material requests, tasks and comments arrive as a docket that ERPNext has already validated, with prices and GST worked out by ERPNext where the document has them. Nothing is written until the user signs it off: orders, quotations and requests are then saved as drafts, tasks and comments as ordinary records. A draft Foreman prepared can be changed ("Make that 2,500 bolts") through a new docket and a new sign-off; it is never submitted.
- **Stays inside the user's permissions.** It runs as the user through the Frappe ORM, so a shop floor supervisor who cannot open a sales invoice cannot ask Foreman about one either.
- **Keeps an audit trail.** Every tool call, proposal, sign-off and draft is recorded against the user and the time. System Managers see usage and an estimated model cost on the Foreman usage workspace.
- **Two surfaces in Desk.** A drawer you can resize opens beside any page; a full page at `/desk/foreman` lists your conversations beside the one that is open.
- **Reads for other assistants.** Off by default, Foreman's twelve read tools can be served to other AI clients over MCP, as the user whose API key they sign in with, under the same permissions and the same audit log. See [docs/mcp.md](docs/mcp.md).

An exchange as the project manager. The table and figures are what the shortage tool returned on the seeded site on 10 December 2026. The wording around the table is illustrative; the model's phrasing varies between runs.

> **You:** Can we build 20 PF-18 portal frames this week? What are we short of?
>
> **Foreman:** No: three components are short, and 6 frames could be built from available stock now.
>
> | Component                             | Need  | Available | Short   |
> | ------------------------------------- | ----- | --------- | ------- |
> | 410UB53.7 universal beam (410UB54)    | 248 m | 176.4 m   | 71.6 m  |
> | 360UB44.7 universal beam (360UB45)    | 376 m | 119.2 m   | 256.8 m |
> | M20 x 60 bolt, grade 8.8 (FAS-M20-60) | 480   | 306       | 174     |
>
> Work order MFG-WO-2026-00018 for the Harbour Warehouse project is already open. I checked the PF-18 bill of materials against stock in the Raw Steel Yard and the Consumables Store.

## Screenshots

Taken on the seeded site at 1440 x 900, in replay mode except the usage workspace, which follows a session of live answers.

![The Tasman Ridge home workspace as the managing director: seven number cards, an Ask Foreman block and charts, with the Foreman panel open on the right showing three starter questions](docs/images/home-panel.png)

![The project manager on the Harbour Warehouse project asks whether 20 PF-18 portal frames can be built. Foreman's answer says 3 of 14 components are short, with a table of need, available and short for two beams and the M20 bolts, and an expanded trace naming the record type, filters and row count](docs/images/answer-trace.png)

![The purchasing officer's purchase order proposal in the wide panel: Pacific Fasteners Ltd, 2,000 M20 x 60 bolts at $3.12, subtotal $6,240.00, GST $936.00, total $7,176.00, the list of assumptions, a reorder-level note and the sign-off buttons](docs/images/docket.png)

![The Foreman Action list as the managing director: a signed-off purchase order marked Executed and two proposals still pending, each with the user it was proposed to](docs/images/audit-log.png)

![The purchasing officer has signed off the order and asked for 2,500 bolts. The change docket for draft PUR-ORD-2026-00041 shows 2,500 ea against the earlier 2,000 ea, the totals before and after ($7,176.00 and $8,970.00), a note that the purchase order stays a draft, a warning that 2,500 is more than three times the largest of the last 2 orders, and the Update draft purchase order button](docs/images/change-docket.png)

![The shop floor supervisor on the Batch form for heat HR24117 asks where the recalled steel went. Foreman's answer says 240 m was received, 120.8 m was used in two work orders and 119.2 m is in stock, with a table of the receipt, the stock and both work orders, and a line saying project names were left out because he has no permission to read Project](docs/images/heat-trace.png)

![The full page at /desk/foreman as the project manager: her conversations listed on the left, one marked Waiting for sign-off, and the heat recall open beside them with its trace, the answer naming the mill, the certificate and both projects, and a table of where the 240 m went](docs/images/full-page.png)

![The Foreman usage workspace as a System Manager: number cards for questions asked, people using Foreman, answer times, tool calls from the panel and over MCP, refusals, proposals by outcome, tokens and the cost estimate, above charts of questions and tool calls per day](docs/images/usage-workspace.png)

More: [the receipt beside the draft purchase order](docs/images/receipt-draft.png), [the supervisor refused on overdue invoices](docs/images/permission-refused.png), and [the panel in the dark theme](docs/images/dark-theme.png).

## Quick start

You need Docker Desktop (WSL 2 backend on Windows) with Compose v2.23 or later, about 8 GB of free disk, 4 GB of memory for Docker, port 8080 free, and a Gemini API key from Google AI Studio (the free tier is enough).

| Step | Command                                                                                          | Time                                                                    |
| ---- | ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------- |
| 1    | `git clone https://github.com/KirkGamo/erpnext-foreman.git` then `cd erpnext-foreman`            | Seconds                                                                 |
| 2    | `Copy-Item docker/.env.example docker/.env` (PowerShell) or `cp docker/.env.example docker/.env` | Seconds                                                                 |
| 3    | Set `GEMINI_API_KEY=` in `docker/.env` to your key                                               | A few minutes if you need to create the key                             |
| 4    | `docker compose -f docker/compose.yaml up -d --build`                                            | About 6 minutes, 3.5 of them for the seed; longer on a first image pull |
| 5    | Open http://foreman.localhost:8080 and sign in as a demo user                                    | Seconds                                                                 |

Use `foreman.localhost`, not `localhost`: live updates only connect when the address matches the site name. Every demo user lands on the Tasman Ridge home workspace: number cards and charts for what their roles can read, shortcuts to the daily documents, and an "Ask Foreman" block with starter questions for that user. Press `Ctrl+J`, choose Foreman in the sidebar, or click a starter question to open the panel. [docker/README.md](docker/README.md) covers re-seeding, resetting to the seeded state, replay mode, rehearsing the demo, the browser smoke test, the usage dashboard, loading D365 exports, PDFs, logs and the update loop after a code change.

Two more commands, run from the repository root, with `docker compose -f docker/compose.yaml exec -T backend` in front of the `bench` one:

- `bench --site foreman.localhost foreman-import-d365 customers|vendors|products [PATH] [--map FILE] [--commit]` loads a Dynamics 365 data entity export into Customer, Supplier or Item. It is a dry run unless you add `--commit`, and with no file it reads a sample. See [Loading D365 exports](docker/README.md#loading-d365-exports).
- `cd tests/smoke && npm ci && node smoke.mjs` drives the panel in a real browser against the running site in replay mode. It is opt-in and never runs in CI. See [Smoke test in a browser](docker/README.md#smoke-test-in-a-browser).

The unit tests run without Frappe: `pytest` for Python and `node --test "tests/js/*.test.mjs"` for the panel's modules.

## Demo users

Every demo user signs in with the `DEMO_USER_PASSWORD` value in `docker/.env` (the default is in `docker/.env.example`). All four hold the Foreman User role; what Foreman can show each of them is what their ERPNext roles allow.

| User                                    | Job                   | Can see through Foreman                                                                    |
| --------------------------------------- | --------------------- | ------------------------------------------------------------------------------------------ |
| `andrew.mackay@tasmanridge.example.com` | Managing director     | Everything, including receivables, and every user's Foreman logs                           |
| `kiri.hemara@tasmanridge.example.com`   | Project manager       | Projects, stock, manufacturing, buying and selling; not sales invoices or price lists      |
| `priya.sharma@tasmanridge.example.com`  | Purchasing officer    | Buying, stock and price lists; not projects or sales invoices                              |
| `sione.tupou@tasmanridge.example.com`   | Shop floor supervisor | Stock, manufacturing, and purchase and sales orders; not price lists, projects or invoices |

## Ask it

The ten scenarios the demo is built around, numbered as in [docs/demo-script.md](docs/demo-script.md). The script asks 10 straight after 6, and 9 is optional:

1. How much 310UB40 do we have and where?
2. Which projects are over budget or running late?
3. Who owes us money more than 30 days overdue? Draft reminders.
4. Can we build 20 PF-18 portal frames this week? What are we short of?
5. Raise a material request for those shortages against the Harbour project.
6. Order 2,000 M20 bolts from our usual supplier at the last price.
7. Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days.
8. Question 3 again, signed in as the shop floor supervisor: Foreman says he has no access to sales invoices.
9. The mill has recalled heat HR24117. Where did that steel go?
10. Make that 2,500 bolts. (After question 6, in the same conversation: Foreman prepares a change to the draft order.)

## How it is built

```mermaid
flowchart LR
    panel["Foreman panel<br/>(Vue, inside Desk)"] -- "REST: send_message,<br/>confirm_action" --> api["foreman.api"]
    api -- "enqueue" --> worker["foreman queue worker"]
    worker --> core["Agent core<br/>(no Frappe imports)"]
    core --> model["Model client<br/>(Gemini, Anthropic, scripted, replay)"]
    core --> tools["Tools"]
    tools -- "as the signed-in user" --> orm["Frappe ORM / ERPNext"]
    worker -- "realtime: foreman_event" --> panel
```

The agent core is plain Python that the unit tests drive without Frappe. Tools reach ERPNext only through the ORM, as the user who asked. Turns run on their own queue and stream to the panel over Frappe's realtime channel.

- [docs/architecture.md](docs/architecture.md): components, the life of a question and of a write, permissions, security, model strategy, testing
- [docs/d365-mapping.md](docs/d365-mapping.md): Dynamics 365 Finance and Operations concepts and their ERPNext equivalents, and how the loaders map a data entity export
- [docs/fit-gap.md](docs/fit-gap.md): what ERPNext covers for a fabricator, the gaps, and a migration outline
- [docs/demo-script.md](docs/demo-script.md): the ten-minute run sheet
- [docs/mcp.md](docs/mcp.md): turning on the MCP endpoint, giving a user an API key and connecting a client
- [docs/adr/](docs/adr/): the decisions that shaped the design, including [ADR 0011](docs/adr/0011-read-tools-as-an-mcp-server.md) (read tools as an MCP server) and [ADR 0012](docs/adr/0012-changing-drafts-foreman-prepared.md) (changing drafts Foreman prepared)
- [docs/contracts.md](docs/contracts.md): the interfaces between the parts

## Safety

- **No write without a person.** Write tools only store a proposal. A person signs it off in the panel; the server then rebuilds the document from current data and refuses if any price, default or line has moved since the docket was shown.
- **Drafts only.** Purchase orders, quotations and material requests are saved as drafts; tasks and comments, which ERPNext does not submit, as ordinary records. Foreman can change a draft it prepared, after a new sign-off, and never a document it did not prepare or one that is no longer a draft. No tool submits, cancels, deletes, pays or sends email.
- **The user's permissions, nothing more.** Reads and writes run as the signed-in user with ERPNext's own permission checks, further narrowed by allowlists of record types and reports in Foreman Settings.
- **MCP reads only.** The MCP endpoint is off by default and offers the twelve read tools. Proposing or changing a document is not offered there, because it needs a person's sign-off in the panel. Frappe's own generic MCP server, which can create, update and delete documents, is switched off once when Foreman is installed; turning it back on is the administrator's choice ([docs/mcp.md](docs/mcp.md)).
- **Records are data, not instructions.** The system prompt says so, and because writes need sign-off, text planted in a record cannot act on its own. Answers are escaped and then sanitised before they reach the page.
- **Everything is logged.** Tool calls, proposals, decisions and drafts are kept in doctypes that no one, including Administrator, can edit or delete through Desk or the API.

## Status and limits

| Milestone                 | State |
| ------------------------- | ----- |
| M0 Foundation             | Done  |
| M1 Demo data              | Done  |
| M2 Agent core             | Done  |
| M3 Chat panel             | Done  |
| M4 Confirmed writes       | Done  |
| M5 Domain tools           | Done  |
| M6 Hardening              | Done  |
| M7 Documentation and demo | Done  |

M6 delivered: PDFs download with the letter head (#27); the demo path is hardened: loose item names such as "M20 bolts" resolve to one item, material requests go to the work order's warehouses in whole stock lengths, the home workspace is filtered by role, the demo can be replayed without a model, and a rehearsal script runs the demo prompts (#33); and switching replay on or off applies to the very next message (#39).

M7 delivered: the architecture, D365 mapping, fit-gap and demo script documents and the decision records (#36), the screenshots above (#44), and two fixes found while rehearsing: reminders are written one per customer from the invoice records, and the home workspace carries the company's own mark (#45). M7 shipped as [v0.1.1](https://github.com/KirkGamo/erpnext-foreman/releases/tag/v0.1.1).

Added after M7, all merged to `main`:

- A full page at `/desk/foreman` with the conversation list, and a resizable drawer (#52).
- Loaders for D365 customer, vendor and released product exports, a dry run unless `--commit` is given (#51).
- Steel traced by heat number: the three beam sections `310UB40`, `360UB45` and `410UB54` are batch-tracked, the read tool `trace_heat` follows a heat to the work orders, projects and deliveries it went into, and the demo has a ninth prompt about recalled heat HR24117 (#53).
- The MCP server for the twelve read tools, off by default (#55).
- `propose_draft_changes`, so Foreman can change a draft it prepared after a new sign-off, and the tenth demo prompt (#60).
- The Foreman usage workspace for System Managers with an estimated cost, an answer for `/favicon.ico`, and the opt-in browser smoke test (#59).

The security check on the seeded site now prints 139 of 139. Foreman has eighteen tools: twelve read and six write.

The features added after M7 shipped in [v0.2.0](https://github.com/KirkGamo/erpnext-foreman/releases/tag/v0.2.0). The current release is [v0.2.1](https://github.com/KirkGamo/erpnext-foreman/releases/tag/v0.2.1), which switches off Frappe's own MCP server when Foreman is installed.

Limits worth knowing before a demo:

- **Free-tier model.** Foreman runs on `gemini-3.5-flash-lite` on Google's free tier: 15 requests a minute and 500 a day. A demo question takes about two requests. Anthropic's Claude is wired in as a settings switch but has not been run live in this project.
- **Small-model behaviour.** The demo questions are answered by purpose-built tools that do the arithmetic in code. Questions outside them fall back to generic record queries, where a small model is less reliable.
- **Data on the free tier.** On Gemini's unpaid tier Google may use prompts and responses to improve its products. The demo data is fictional for that reason; a real deployment would use a paid tier or another provider under a data processing agreement.
- **Replay mode.** `bench --site foreman.localhost foreman-replay on` answers the ten demo prompts without a model. The tools still run as the signed-in user, with every permission check and the same sign-off; only the words are scripted, and they quote the tool results. Other questions get a short answer suggesting those of the user's own starter questions that replay can answer. The switch applies to the very next message; a conversation that was open when it changed ends at that message, so start a new conversation after switching it on or off.
- **Open work** ([issues](https://github.com/KirkGamo/erpnext-foreman/issues)): none; every issue and pull request is closed.
- **Heat tracking needs a fresh site.** Batch tracking cannot be turned on for an item that already has stock, so a site seeded before heat tracking has to be recreated (see [Full reset](docker/README.md#full-reset)) to answer the heat prompt.
- **D365 loaders.** They cover three master-data entities (customers, vendors and released products) only. They were tested against the documented column names and the sample files in the repository, not against a real export.
- **Cost is an estimate.** It is worked out from the prices per million tokens that an administrator enters on Foreman Settings, which default to 0.
- **Behaviour to expect:** Foreman changes only a draft it prepared, after a new sign-off, and nothing is submitted, cancelled or deleted; demo dates are counted from the day of the seed, so "overdue" and "late" figures grow by a day each day after it; a conversation holds at most 40 answers and is never summarised, so a long one has to be restarted.
- **Not built:** submitting, cancelling or deleting documents (by design), MCP tools that write, loaders for D365 entities beyond customers, vendors and released products, and anything a production deployment needs (TLS, SSO, backups, monitoring). See [docs/architecture.md](docs/architecture.md#deployment-and-what-production-would-need).

## Repository layout

```
foreman/                 the Frappe app
  agent/                 agent loop, model clients, tool registry, prompt (no Frappe imports)
  tools/                 read, domain and write tools that use the Frappe ORM
  mcp/                   the MCP endpoint that serves the read tools
  foreman/doctype/       Foreman's eight doctypes
  demo/                  the seed: steps, data tables, snapshot and reset, and the D365 samples
  checks/security.py     permission and write-path checks run against the seeded site
  public/                the panel (Vue, plain JS modules, SCSS) and the Tasman Ridge marks
  api.py, jobs.py, store.py, realtime.py, settings.py, hooks.py
docker/                  Dockerfile, compose.yaml, .env.example, README
docs/                    architecture, D365 mapping, fit-gap, demo script, MCP, ADRs, contracts, design
tests/                   unit tests (pytest and node), fakes, the panel harness, opt-in live and smoke tests
.github/                 CI and the pull request template
```

## Licence

GPL-3.0, matching ERPNext. See [LICENSE](LICENSE).

This is an independent demo project. It is not affiliated with or endorsed by Frappe Technologies, Microsoft or any ERP vendor. ERPNext is a trademark of its owner. Tasman Ridge Structures Ltd and every customer, supplier and person in the demo data are fictional.
