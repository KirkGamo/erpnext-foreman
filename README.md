# Foreman for ERPNext

Foreman is an assistant inside ERPNext Desk that answers questions from the ERP's own records and prepares documents for a person to sign off. This repository holds the Frappe app and a Docker Compose stack that runs ERPNext v16.63.0 with six months of demo data for Tasman Ridge Structures Ltd, a fictional New Zealand steel fabrication and construction company. I built it to show what life on ERPNext could look like for a fabricator moving from Microsoft Dynamics 365 Finance and Operations, and how an AI assistant can sit inside an ERP without going around its permissions.

## What Foreman does

- **Answers from the records, with the trace.** Stock, projects, overdue invoices, purchase orders, reorder levels, prices and what a build is short of, each read live as the signed-in user. Every answer can show what was read: the record type, the filters and the row count, with a link to the same list in Desk.
- **Prepares documents, never saves them on its own.** Purchase orders, quotations, material requests, tasks and comments arrive as a docket that ERPNext has already priced and validated. Nothing is written until the user signs it off, and then only as a draft.
- **Stays inside the user's permissions.** It runs as the user through the Frappe ORM, so a shop floor supervisor who cannot open a sales invoice cannot ask Foreman about one either.
- **Keeps an audit trail.** Every tool call, proposal, sign-off and draft is recorded against the user and the time.

An illustrative exchange, as the project manager. The table and figures are what the shortage tool returned on the seeded site on 10 December 2026; the sentences around them are written the way the system prompt asks the model to write, and the model's own wording varies from run to run.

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

Screenshots are taken from the seeded site and kept in `docs/images/`:

| Screen                                                    | File                                 |
| --------------------------------------------------------- | ------------------------------------ |
| The Tasman Ridge home workspace with the panel open       | `docs/images/home-panel.png`         |
| A table answer with its trace expanded                    | `docs/images/answer-trace.png`       |
| A purchase order docket waiting for sign-off              | `docs/images/docket.png`             |
| The receipt after sign-off, and the draft open in ERPNext | `docs/images/receipt-draft.png`      |
| The shop floor supervisor refused overdue invoices        | `docs/images/permission-refused.png` |
| The Foreman Action log as the managing director           | `docs/images/audit-log.png`          |
| The panel in the dark theme                               | `docs/images/dark-theme.png`         |

## Quick start

You need Docker Desktop (WSL 2 backend on Windows) with Compose v2.23 or later, about 8 GB of free disk, 4 GB of memory for Docker, port 8080 free, and a Gemini API key from Google AI Studio (the free tier is enough).

| Step | Command                                                                                          | Time                                                                    |
| ---- | ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------- |
| 1    | `git clone https://github.com/KirkGamo/erpnext-foreman.git` then `cd erpnext-foreman`            | Seconds                                                                 |
| 2    | `Copy-Item docker/.env.example docker/.env` (PowerShell) or `cp docker/.env.example docker/.env` | Seconds                                                                 |
| 3    | Set `GEMINI_API_KEY=` in `docker/.env` to your key                                               | A few minutes if you need to create the key                             |
| 4    | `docker compose -f docker/compose.yaml up -d --build`                                            | About 6 minutes, 3.5 of them for the seed; longer on a first image pull |
| 5    | Open http://foreman.localhost:8080 and sign in as a demo user                                    | Seconds                                                                 |

Use `foreman.localhost`, not `localhost`: live updates only connect when the address matches the site name. Press `Ctrl+J`, or choose Foreman in the sidebar, to open the panel. [docker/README.md](docker/README.md) covers re-seeding, resetting to the seeded state, logs and the update loop after a code change.

## Demo users

Every demo user signs in with the `DEMO_USER_PASSWORD` value in `docker/.env` (the default is in `docker/.env.example`). All four hold the Foreman User role; what Foreman can show each of them is what their ERPNext roles allow.

| User                                    | Job                   | Can see through Foreman                                                                    |
| --------------------------------------- | --------------------- | ------------------------------------------------------------------------------------------ |
| `andrew.mackay@tasmanridge.example.com` | Managing director     | Everything, including receivables, and every user's Foreman logs                           |
| `kiri.hemara@tasmanridge.example.com`   | Project manager       | Projects, stock, manufacturing, buying and selling; not sales invoices or price lists      |
| `priya.sharma@tasmanridge.example.com`  | Purchasing officer    | Buying, stock and price lists; not projects or sales invoices                              |
| `sione.tupou@tasmanridge.example.com`   | Shop floor supervisor | Stock, manufacturing, and purchase and sales orders; not price lists, projects or invoices |

## Ask it

The eight scenarios the demo is built around, in the order of [docs/demo-script.md](docs/demo-script.md):

1. How much 310UB40 do we have and where?
2. Which projects are over budget or running late?
3. Who owes us money more than 30 days overdue? Draft reminders.
4. Can we build 20 PF-18 portal frames this week? What are we short of?
5. Raise a material request for those shortages against the Harbour project.
6. Order 2,000 M20 x 60 bolts from our usual supplier at the last price.
7. Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days.
8. Question 3 again, signed in as the shop floor supervisor: Foreman says he has no access to sales invoices.

## How it is built

```mermaid
flowchart LR
    panel["Foreman panel<br/>(Vue, inside Desk)"] -- "REST: send_message,<br/>confirm_action" --> api["foreman.api"]
    api -- "enqueue" --> worker["foreman queue worker"]
    worker --> core["Agent core<br/>(no Frappe imports)"]
    core --> model["Model client<br/>(Gemini, Anthropic, scripted)"]
    core --> tools["Tools"]
    tools -- "as the signed-in user" --> orm["Frappe ORM / ERPNext"]
    worker -- "realtime: foreman_event" --> panel
```

The agent core is plain Python that the unit tests drive without Frappe. Tools reach ERPNext only through the ORM, as the user who asked. Turns run on their own queue and stream to the panel over Frappe's realtime channel.

- [docs/architecture.md](docs/architecture.md): components, the life of a question and of a write, permissions, security, model strategy, testing
- [docs/d365-mapping.md](docs/d365-mapping.md): Dynamics 365 Finance and Operations concepts and their ERPNext equivalents
- [docs/fit-gap.md](docs/fit-gap.md): what ERPNext covers for a fabricator, the gaps, and a migration outline
- [docs/demo-script.md](docs/demo-script.md): the ten-minute run sheet
- [docs/adr/](docs/adr/): the decisions that shaped the design
- [docs/contracts.md](docs/contracts.md): the interfaces between the parts

## Safety

- **No write without a person.** Write tools only store a proposal. A person signs it off in the panel; the server then rebuilds the document from current data and refuses if any price, default or line has moved since the docket was shown.
- **Drafts only.** Purchase orders, quotations and material requests are saved as drafts. No tool submits, cancels, deletes, pays or sends email.
- **The user's permissions, nothing more.** Reads and writes run as the signed-in user with ERPNext's own permission checks, further narrowed by allowlists of record types and reports in Foreman Settings.
- **Records are data, not instructions.** The system prompt says so, and because writes need sign-off, text planted in a record cannot act on its own. Answers are escaped and then sanitised before they reach the page.
- **Everything is logged.** Tool calls, proposals, decisions and drafts are kept in doctypes that no one, including Administrator, can edit or delete through Desk or the API.

## Status and limits

| Milestone                 | State       |
| ------------------------- | ----------- |
| M0 Foundation             | Done        |
| M1 Demo data              | Done        |
| M2 Agent core             | Done        |
| M3 Chat panel             | Done        |
| M4 Confirmed writes       | Done        |
| M5 Domain tools           | Done        |
| M6 Hardening              | In progress |
| M7 Documentation and demo | In progress |

Limits worth knowing before a demo:

- **Free-tier model.** Foreman runs on `gemini-3.5-flash-lite` on Google's free tier: 15 requests a minute and 500 a day. A demo question takes about two requests. Anthropic's Claude is wired in as a settings switch but has not been run live in this project.
- **Small-model behaviour.** The demo questions are answered by purpose-built tools that do the arithmetic in code. Questions outside them fall back to generic record queries, where a small model is less reliable.
- **Open work** ([issues](https://github.com/KirkGamo/erpnext-foreman/issues)): "M20 bolts" matches two items, so prompt 6 is worded "M20 x 60" until item matching prefers the closer match; a scripted replay of the whole demo for when the model is unavailable (#33). A full-page view with the conversation list and a resizable drawer (#29). PDF downloads fail on the Compose stack (#27).
- **Not built:** submitting or updating documents through Foreman, steel traceability by heat number, loaders for D365 data-entity exports, cost tracking in currency (tokens are recorded), and anything a production deployment needs (TLS, SSO, backups, monitoring). See [docs/architecture.md](docs/architecture.md#deployment-and-what-production-would-need).

## Repository layout

```
foreman/                 the Frappe app
  agent/                 agent loop, model clients, tool registry, prompt (no Frappe imports)
  tools/                 read, domain and write tools that use the Frappe ORM
  foreman/doctype/       Foreman's eight doctypes
  demo/                  the seed: steps, data tables, snapshot and reset
  checks/security.py     permission and write-path checks run against the seeded site
  public/                the panel (Vue, plain JS modules, SCSS) and the Tasman Ridge marks
  api.py, jobs.py, store.py, realtime.py, settings.py, hooks.py
docker/                  Dockerfile, compose.yaml, .env.example, README
docs/                    architecture, D365 mapping, fit-gap, demo script, ADRs, contracts, design
tests/                   unit tests (pytest and node), fakes, the panel harness, opt-in live tests
.github/                 CI and the pull request template
```

## Licence

GPL-3.0, matching ERPNext. See [LICENSE](LICENSE).

This is an independent demo project. It is not affiliated with or endorsed by Frappe Technologies, Microsoft or any ERP vendor. ERPNext is a trademark of its owner. Tasman Ridge Structures Ltd and every customer, supplier and person in the demo data are fictional.
