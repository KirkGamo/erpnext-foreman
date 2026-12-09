# Foreman for ERPNext

A demo ERPNext v16 site for a fictional steel fabrication and construction company, with **Foreman**: an assistant built into ERPNext Desk that answers questions and drafts documents from plain-language requests.

> Work in progress. Setup instructions, architecture notes and the demo script land as the milestones are completed.

## What it is

- **A realistic ERPNext site** for Tasman Ridge Structures Ltd (fictional): projects, bills of materials, work orders, stock, buying, selling and accounts, with several months of history.
- **Foreman**, a chat panel inside Desk. It reads ERP data with the signed-in user's permissions, shows what it looked at, and proposes documents that a person signs off before anything is saved.
- **A migration angle**: notes on mapping Microsoft Dynamics 365 Finance & Operations data to ERPNext.

## Run it locally

With Docker Desktop installed, run this from the repository root, then open http://foreman.localhost:8080:

```powershell
docker compose -f docker/compose.yaml up -d --build
```

The first start creates the site, completes ERPNext's setup and seeds the demo company with its items, bills of materials, suppliers, customers, opening stock and four demo users. To put the site back to that seeded state before a rehearsal:

```powershell
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-reset
```

See [docker/README.md](docker/README.md) for the demo users and sign-in details, re-seeding, the update loop after a code change, logs, stopping and resetting.

## Status

| Milestone | State |
|---|---|
| M0 Foundation | Done |
| M1 Demo data | In progress |
| M2 Agent core | Planned |
| M3 Chat panel | Planned |
| M4 Confirmed writes | Planned |
| M5 Domain tools | Planned |
| M6 Hardening | Planned |
| M7 Documentation and demo | Planned |

## Licence

GPL-3.0. See [LICENSE](LICENSE).

This is an independent demo project. It is not affiliated with or endorsed by Frappe Technologies or any ERP vendor. ERPNext is a trademark of its owner. All company, customer and supplier names in the demo data are fictional.
