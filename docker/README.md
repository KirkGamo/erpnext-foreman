# Running Foreman locally

The Compose stack runs ERPNext v16.63.0 with the `foreman` app baked into a local image (`foreman-erpnext:dev`). It creates one site, `foreman.localhost`, with ERPNext and Foreman installed, and serves it at http://foreman.localhost:8080. Browsers resolve `*.localhost` to your own machine, so no hosts entry is needed.

Use that address, not `localhost:8080`: Desk loads at both, but live updates only connect when the address matches the site name.

Run every command below from the repository root in PowerShell. Compose reads `docker/.env` if it exists.

## Prerequisites

- Docker Desktop with the WSL 2 backend and Compose v2.23 or later
- About 8 GB of free disk space and 4 GB of memory for Docker
- Port 8080 free on the host

## Configure

Copy the example environment file and add your Gemini API key from Google AI Studio; Gemini is Foreman's default provider and the free tier is enough for the demo. The Administrator and database passwords default to `admin` and are only applied when the site and database are first created. The demo users' password, `DEMO_USER_PASSWORD`, is applied when the seed creates them. Those defaults are for a local demo; set your own before sharing or hosting the stack.

```powershell
Copy-Item docker/.env.example docker/.env
```

Set `GEMINI_API_KEY`. `ANTHROPIC_API_KEY` is optional: it is used only if the provider in Foreman Settings is switched to `anthropic`. Compose passes both keys only to the backend and to `queue-foreman`, the worker that runs Foreman's turns on their own `foreman` queue so an answer never waits behind ERPNext's long jobs; the other two workers never see them.

The stack also starts without `docker/.env`; Foreman then has no model key and says so when asked a question. If you keep the env file somewhere else, pass it by path on every command, for example `docker compose --env-file path/to/.env -f docker/compose.yaml up -d --build`; variables the file does not set keep their defaults.

The site is published on 127.0.0.1 only, so other machines on your network cannot reach it.

A variable set in your shell wins over `docker/.env`. If `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` is already set in the terminal you run Compose from, that key is the one the stack uses.

## First start

```powershell
docker compose -f docker/compose.yaml up -d --build
```

This builds the image, starts MariaDB and Redis, creates the site, seeds the demo data (see [Demo data](#demo-data)), then starts the web, realtime and worker services. Expect about six minutes, about three and a half of them for the seed, on a machine that already has the base images, longer if Docker has to pull them first. The command returns once the site is ready.

Open http://foreman.localhost:8080 and sign in as `Administrator` with the `ADMIN_PASSWORD` value (default `admin`), or as one of the [demo users](#demo-users).

Check that every service is up:

```powershell
docker compose -f docker/compose.yaml ps -a
```

`configurator` and `create-site` are one-off jobs and should show `Exited (0)`; the rest should be `Up`.

## Demo data

On the first start, `create-site` runs the seed for the fictional company Tasman Ridge Structures Ltd (abbreviation TRS). It completes ERPNext's setup wizard (New Zealand, NZD, the New Zealand chart of accounts, fiscal years from 1 April), sets the site to Pacific/Auckland time, dd-mm-yyyy dates and Monday weeks, and creates:

- GST 15% sales and purchase templates (`NZ GST 15% - TRS`), and the cost centres Fabrication, Construction and Overheads (ERPNext's "Main" is renamed to Overheads, which is the company default)
- invoice totals to the cent, with no separate rounded total
- a workshop calendar of weekends (`TRS Workshop Calendar`), used by the company and the workstations
- the warehouses Raw Steel Yard, Fabrication WIP, Finished Goods and Consumables Store (all ending ` - TRS`)
- 46 items with lead times: steel sections such as `310UB40`, plate, purlins and girts, fasteners such as `FAS-M20-60`, paint, consumables, fabricated assemblies such as the `PF-18` portal frame, and services
- workstations, operations and a submitted default BOM for each of the eight assemblies
- 8 suppliers and 8 customers with addresses, contacts, payment terms, supplier links and supplier prices
- opening stock dated about six months ago, with some `310UB40` already cut and on the workshop floor
- four demo users
- five projects with tasks, estimates and site stores: Te Rapa Cold Store (complete), Coastal Distribution Centre (late and over budget), Harbour Warehouse (late, on budget), Whakatane Library Mezzanine and Petone Trade Showroom (just started)
- about six months of trading dated back from the day of the seed: quotations (some lost, some open), 25 sales orders, work orders with job cards and stock entries, delivery notes, sales invoices, 40 purchase orders with receipts and invoices, payments in and out, and weekly timesheets, all with GST and the project and cost centre set
- an opening bank balance, monthly wages and overheads paid by journal, and two-monthly GST returns paid to Inland Revenue, so the profit and loss and the bank read like a small fabricator's
- universal beams and columns bought in 12 m lengths (purchase unit `Length`), so a material request asks for whole lengths
- the Tasman Ridge wordmark in the navbar and on the login page, a default letter head that every seeded document prints with, and a "Tasman Ridge" home workspace. Every demo user lands on it after signing in, and each sees the number cards and charts their roles can read: work orders to finish, items below reorder level and purchase orders awaiting goods for everyone; overdue purchase orders for the supervisor and buyer too; projects at risk and overdue tasks for the project manager; overdue receivables for the managing director. An "Ask Foreman" block shows the user's starter prompts and opens the panel, and the shortcuts match the sidebar. `/desk` opens Frappe's apps screen, which Frappe 16 cannot skip; its Home tile (Foreman's app, shown as Home with the company's mark on a seeded site) opens the workspace. The sidebar lists the workspace and the documents the business uses daily, and only System Managers see the assistant's own records

The last seed step checks the story the demo prompts rely on and fails the seed if any part is missing: three invoices more than 30 days overdue, `FAS-M20-60` at about 300 against its reorder level of 500, the Harbour order for 20 `PF-18` frames waiting on `410UB54`, `360UB45` and `FAS-M20-60`, Pacific Fasteners' latest bolt price above the standard one, and three or four purchase orders due this week. The history takes about two and a half minutes of the seed.

The seed runs only when the site has no snapshot yet (see below), so later starts skip it. To start without demo data, set `FOREMAN_AUTO_SEED=0` in `docker/.env` before the first start. A failed seed stops the stack like a failed migration; read the reason with `docker compose -f docker/compose.yaml logs create-site`.

### Demo users

Every demo user signs in with the `DEMO_USER_PASSWORD` value from `docker/.env` (see `docker/.env.example` for the default). All four have the Foreman User role.

| User                               | Email                                   | Roles                                                                                                                          |
| ---------------------------------- | --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Andrew Mackay, managing director   | `andrew.mackay@tasmanridge.example.com` | System Manager and the manager and user roles for accounts, selling, buying, stock, items, manufacturing, projects and quality |
| Kiri Hemara, project manager       | `kiri.hemara@tasmanridge.example.com`   | Projects Manager, Projects User, Sales User, Purchase User, Stock User, Manufacturing User                                     |
| Priya Sharma, purchasing officer   | `priya.sharma@tasmanridge.example.com`  | Purchase Manager, Purchase User, Purchase Master Manager, Stock User, Item Manager                                             |
| Sione Tupou, shop floor supervisor | `sione.tupou@tasmanridge.example.com`   | Manufacturing User, Stock User only; the Accounts, Selling, Buying and CRM modules are hidden                                  |

### Seeding by hand

The seed is safe to run again: it creates only what is missing and says "Nothing to do" when everything is in place.

```powershell
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-seed
```

`bench --site foreman.localhost execute foreman.demo.seed.run` does the same. Add `--snapshot` to `foreman-seed` to take a fresh snapshot even when nothing changed.

A site that already has a snapshot does not seed again on `up`, so seed steps added by a later change only run when you run `foreman-seed` by hand, once (it then takes a new snapshot).

Foreman's writes are opt-in. `bench migrate` never lets Foreman propose documents; the seed step "Let Foreman draft documents" turns on `allow_create` for purchase orders, quotations, material requests, tasks and comments in Foreman Settings, on new sites and on existing ones when you run `foreman-seed` by hand. Each proposal still needs the user's sign-off and their own ERPNext permission. Untick the rows in Foreman Settings to make Foreman read-only again.

The history is dated back from the day the seed runs, and it is one step that is skipped once any sales order exists. If a seed fails after the history step has committed and you run it again on a later day, the later steps see a history dated from the earlier day; start again from a fresh volume instead (see [Full reset](#full-reset)). Dates such as "overdue by more than 30 days" and "due this week" are worked out on the day of the seed, so seed on the day of the demo rather than the evening before.

### Resetting to the seeded state

After a seed that changed something, the seed saves a database snapshot to `sites/foreman.localhost/private/foreman-snapshot/seeded.sql.gz`, with a list of the tables it holds beside it, on the `sites` volume, so it survives restarts and rebuilds. To throw away everything done since, for example before a rehearsal:

```powershell
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-reset
```

It shows how old the snapshot is (and warns when it is more than seven days old, because the story dates such as overdue invoices drift), then asks for confirmation; add `--yes` to skip the question, which non-interactive runs (`exec -T`, scripts) need. It restores the snapshot, empties any table created after it, then migrates in case the code changed since the snapshot was taken. This takes about 30 seconds; if the code has not changed, `foreman-reset --skip-migrate` takes about 15 seconds. Everyone is signed out; sign in again afterwards.

The reset replaces the whole database, so it only runs on a site that `create-site` marked as the demo site (`foreman_demo_site` in its site config) and that has the Tasman Ridge company. If a reset is interrupted, run it again: it starts from the snapshot each time.

### Replay mode

Replay answers the ten demo prompts without a model, for a demo with no network or no quota left. The tools still run against the site, so every figure is today's; only the model's words come from a committed script, `foreman/demo/data/replay.json`.

```powershell
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-replay on
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-replay status
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-replay off
```

`on` sets the site config key `foreman_replay`; `off` removes it, and says so without changing anything if replay was not on. Replay never changes Foreman Settings: while the key is set, new conversations use the script whatever provider the settings name, so restoring the snapshot with `foreman-reset` or taking a new one with `foreman-seed --snapshot` leaves replay as it was. `status` reports the key and the provider in Foreman Settings, and warns when the settings name the `scripted` provider, which would leave Foreman on the built-in scripted replies after replay is off. The switch applies to the very next message in every process: Foreman reads the key from `site_config.json` on each message rather than from the copy each process keeps for a minute, and the provider and model are decided once, when the message is accepted, and passed to the worker that runs it. The key lives in a file, so a Redis restart does not change it, and `foreman-reset` (which restores the database only) leaves it as it was. A conversation already open when replay is turned on or off ends at its next message with a prompt to start a new one.

Questions are matched loosely: case, punctuation and small wording changes do not matter. Every number and code must be the one in the script, so "Order 500 M20 bolts" or "Order 2,000 M24 bolts" is not answered as the 2,000 M20 bolt order. Each prompt also needs its own words: the customer for the quotation, the Harbour project for the material request, and "owes us" with "more than" for the receivables. A question that says not to do something or to undo it ("don't", "cancel", "delete", "instead of") is never matched. Anything else gets a short answer suggesting those of the user's own starter prompts that the script answers. To rehearse Stop, slow the answers down with a site config key, and remove it afterwards: `bench --site foreman.localhost set-config -p foreman_replay_pause_ms 800` (milliseconds between every three words).

The material request (prompt 5) takes its lines from the shortage check (prompt 4) earlier in the same conversation. Asked without one, it answers that it needs the shortages first and suggests prompt 4.

Nothing in the panel says an answer was replayed, because the audience can see the panel. The operator can: `foreman-replay status` says whether it is on, and each replayed question is logged with the script entry it matched, the user who asked and the first 120 characters of the question:

```powershell
docker compose -f docker/compose.yaml exec backend tail -f logs/foreman.log
```

### Rehearsing the demo

`tests/live/rehearse.py` asks the ten prompts over HTTP as the right users, signs off each proposal and discards the draft (the order from prompt 6 only once prompt 10 has changed it), and writes a Markdown transcript with each answer, its tool calls, the model requests it used, its latency and a pass or fail against simple expectations. It is never run in CI. With replay off it spends model quota (about 20 requests, two per prompt; a live run of prompts 6 and 10 alone used 4); with replay on it spends none.

```powershell
Get-Content tests/live/rehearse.py | docker compose -f docker/compose.yaml exec -T backend env/bin/python - --out /tmp/rehearsal.md --mode live
docker compose -f docker/compose.yaml cp backend:/tmp/rehearsal.md rehearsal.md
```

### Smoke test in a browser

`tests/smoke/smoke.mjs` drives the panel in a real browser against the running site: it signs in as the shop floor supervisor, opens the panel with Ctrl+J, asks demo prompt 1 and checks the 310UB40 figures, opens a record chip, checks the supervisor is refused the overdue receivables, then signs in as the project manager, asks prompts 4 and 5, discards the material request proposal and checks no material request was saved, and finds the conversation on the full page. Any console error or uncaught exception fails it. It prints one PASS or FAIL line per step, stops at the first failure and exits 1; a passing run takes well under two minutes.

It runs in replay mode and makes no model call. It turns replay on for the run and back off afterwards if it was off. It uses an installed Chrome, or Edge if there is no Chrome (set `FOREMAN_SMOKE_BROWSER` to pick one), and downloads no browser. The demo users' password is read from `DEMO_USER_PASSWORD` if set, otherwise from the backend container, and is never printed. It is never run in CI.

```powershell
cd tests/smoke
npm ci
node smoke.mjs
```

Set `HEADED=1` to watch it, or `FOREMAN_URL` for a site at another address.

### Usage dashboard

System Managers see Foreman's usage for today and the 29 days before it on the **Foreman usage** workspace, under Assistant records in the Tasman Ridge sidebar: questions, people, answer times, tool calls, refusals, proposals, tokens and the estimated model cost. The figures are worked out at most once a minute. Cost estimates need the prices per million tokens in Foreman Settings, under Prices for cost estimates; they default to 0. The cost card names the price currency and shows six decimal places. A site seeded before the dashboard existed gets it from a seed run, which leaves the Tasman Ridge mark as the site's favicon:

```powershell
docker compose -f docker/compose.yaml exec -T backend bench --site foreman.localhost foreman-seed
```

Turns from before `answered_by` was recorded get it from their conversation's provider and model when the site migrates (`foreman/patches/set_turn_answered_by.py`, run by `bench migrate`, which the stack runs on every start); any left without one count as unknown, not as model usage.

`/favicon.ico` redirects (302, cached for an hour) to the site's favicon: Website Settings' favicon when one is set, as the demo seed does, or else the Foreman mark. A favicon set to anything but a path on the site falls back to the Foreman mark.

### Loading D365 exports

`foreman-import-d365` loads a Dynamics 365 Finance and Operations data management export of Customers V3, Vendors V2 or Released products V2 into Customer, Supplier and Item. It is a dry run unless you add `--commit`: it checks every row against the site, makes the same writes a commit would and rolls them back, and prints what it would create, update and reject, and why. With no file it loads the sample for that entity from `foreman/demo/d365/samples/`, each with a few deliberately bad rows.

```powershell
docker compose -f docker/compose.yaml exec -T backend bench --site foreman.localhost foreman-import-d365 vendors
docker compose -f docker/compose.yaml exec -T backend bench --site foreman.localhost foreman-import-d365 vendors --commit
```

A committed run writes the file in one transaction and never deletes; if ERPNext refuses a row, nothing from the file is kept and the command exits with status 1. Running it again updates the records it created. To load your own export, copy it and your mapping file into the container with `docker compose -f docker/compose.yaml cp` and pass their absolute paths in the container (`foreman-import-d365 customers /tmp/customers.csv --map /tmp/mapping.toml`); a relative path is read from `/home/frappe/frappe-bench/sites`. The records it creates are part of the database, so `foreman-reset` removes them. The column mapping, the mapping file and the report are described in [Loading D365 exports](../docs/d365-mapping.md#loading-d365-exports).

## After changing the code

The app's code and built assets are part of the image, not mounted from your checkout, so a change only reaches the site after a rebuild. One command rebuilds the image, recreates the containers that use it and runs `bench migrate` (through `create-site`) before the web and worker services start again:

```powershell
docker compose -f docker/compose.yaml up -d --build
```

If the migration fails, the web and worker services stay down so that new code is never served against an old schema. Read the reason with `docker compose -f docker/compose.yaml logs create-site`, fix it and run the command again.

To run the migration again by hand:

```powershell
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost migrate
```

## PDFs

Print and "Download PDF" work out of the box. The site's PDF engine is Chrome (Print Settings, and ERPNext's own quotation and purchase order formats pin themselves to it). Frappe drives a headless Chrome shell it expects at `/home/frappe/frappe-bench/chromium` and, if none is there, tries to download one while the user waits, which fails without a fast connection. The image therefore fetches it at build time with `bench setup-chrome`, at the version Frappe pins (Chrome for Testing 133.0.6943.35 on Frappe 16.65), and installs the one library the shell needs that the base image lacks (`libatk-bridge2.0-0t64`). That adds about 255 MB to the image and is a cached layer, so code changes do not download it again.

Chrome reads the letter head image, styles and fonts from disk, so it needs no network. The older wkhtmltopdf engine, which report PDFs still use, fetches them from the site address, `http://foreman.localhost:8080`; the `frontend` service carries that name as a network alias, so it resolves inside the stack.

A quotation or purchase order renders in about 1.5 seconds (the first after a start about 3.5 seconds, while Chrome starts). To check, open any submitted purchase order and use **Print**, then **Download PDF**, or call `/api/method/frappe.utils.print_format.download_pdf?doctype=Purchase%20Order&name=<name>` while signed in.

## Running bench commands

```powershell
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost list-apps
```

For an interactive shell in the bench directory:

```powershell
docker compose -f docker/compose.yaml exec backend bash
```

## Logs

All services, following new output:

```powershell
docker compose -f docker/compose.yaml logs -f
```

One service, for example the site setup job:

```powershell
docker compose -f docker/compose.yaml logs create-site
```

## Stopping and starting

Stop the stack and keep the site and database:

```powershell
docker compose -f docker/compose.yaml down
```

Start it again (about 40 seconds; `create-site` runs a quick migrate each time):

```powershell
docker compose -f docker/compose.yaml up -d
```

## Full reset

This deletes the site, the database, the seed snapshot and the logs. The next `up` creates a fresh site and seeds it again. To get back to the seeded state without rebuilding the site, use `foreman-reset` instead (see [Resetting to the seeded state](#resetting-to-the-seeded-state)).

```powershell
docker compose -f docker/compose.yaml down -v
```

```powershell
docker compose -f docker/compose.yaml up -d --build
```

To also remove the local image:

```powershell
docker image rm foreman-erpnext:dev
```
