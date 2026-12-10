# Fit-gap: steel fabrication and construction on ERPNext

What ERPNext v16 covers for a business like the demo's, what it needs configured or built, and how a move from Dynamics 365 Finance and Operations could run. Read [d365-mapping.md](d365-mapping.md) first for the concept map.

## Scope assumptions

- One New Zealand company, NZD, GST at 15%, fiscal year from 1 April. Several entities would add inter-company work not covered here.
- The business designs (or receives detailed drawings for), fabricates, coats (often through a galvaniser) and erects structural steel: portal frames, trusses, stairs, mezzanines. It runs a workshop with a handful of bays and site crews.
- Revenue is mostly contract work billed by progress claims, plus some supply-only orders.
- Steel is bought by length and weight from mills and merchants; fasteners and consumables are stocked.
- Payroll, health and safety, and document control exist today in D365 or alongside it, and must still be provided.
- The ratings below are for ERPNext v16 as installed in this repository, with Frappe's separate HR and payroll app where noted. "This demo shows" refers to the seeded Tasman Ridge site.

## Fit-gap by process

Ratings: **Standard** works as shipped. **Configuration** needs settings, masters, workflows or print formats, no code. **Customisation** needs a Frappe app (custom record types, hooks or reports). **Third party or gap** needs another product, or ERPNext has nothing.

| Process                                                                  | Rating                                                       | Why                                                                                                                                  | This demo shows                                                                                                                                       |
| ------------------------------------------------------------------------ | ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| Quote to cash: quotations, sales orders, delivery, invoicing, receipts   | Standard                                                     | Quotation, Sales Order, Delivery Note, Sales Invoice and Payment Entry cover supply orders end to end                                | 19 quotations, 25 sales orders, delivery notes, invoices and payments; Foreman drafts a quotation (prompt 7) and lists overdue invoices (prompt 3)    |
| Procure to pay: requisitions, RFQs, orders, receipts, invoices, payments | Standard                                                     | Material Request through Purchase Invoice with matching; supplier price lists per supplier                                           | 40 purchase orders with receipts and invoices; Foreman drafts a purchase order at the supplier's last price (prompt 6)                                |
| Plan to produce: BOMs, routings, work orders, job cards                  | Standard, with configuration                                 | Multi-level BOMs with operations, workstations and job cards; capacity planning against workstation hours                            | Eight assembly BOMs, five workstations, 20 work orders, 76 job cards; the shortage check for 20 frames (prompt 4)                                     |
| Project delivery and progress claims                                     | Customisation                                                | Projects collect cost and tasks, but there is no progress claim, retention, variation or WIP accounting                              | Five projects with tasks, budgets and costs; Foreman reports over-budget and late projects (prompt 2)                                                 |
| Inventory and yard management                                            | Configuration, with a gap for remnants                       | Warehouse tree, units of measure, batches, reorder levels and stock reservation are standard; offcuts and remnants by length are not | Raw Steel Yard, Fabrication WIP, Finished Goods, Consumables Store and a site store for each of the four active projects; reorder levels on fasteners |
| Finance and GST                                                          | Standard, with configuration                                 | NZ chart of accounts, GST templates and the standard statements; NZ GST return figures come from the tax reports, not a filed return | GST 15% templates, two-monthly GST payments to Inland Revenue, cost centres Fabrication, Construction, Overheads                                      |
| Payroll and timesheets                                                   | Third party or gap for payroll; standard for timesheets      | Timesheets cost labour to projects. Frappe's HR and payroll app has no NZ localisation (PAYE, KiwiSaver, payday filing)              | Weekly timesheets costed to projects; wages posted by monthly journal                                                                                 |
| Reporting                                                                | Standard, with customisation for management packs            | Financial statements, a template for custom statements, query and script reports, dashboards. No Power BI equivalent                 | The Tasman Ridge workspace with number cards and two charts                                                                                           |
| Integration with estimating, detailing, nesting and CAD/BIM software     | Customisation                                                | REST API, webhooks and Data Import are standard; connectors to specific products are not                                             | Not shown                                                                                                                                             |
| Document control: drawings, revisions, transmittals, mill certificates   | Third party or gap                                           | Files can be attached to any record, but there is no revision control, transmittal or drawing register                               | Not shown                                                                                                                                             |
| Health and safety, plant and equipment                                   | Configuration (assets, maintenance) and third party (safety) | Asset and maintenance schedules are standard; incident and site safety management is not                                             | Not shown                                                                                                                                             |

## Gaps that matter most for this industry

| Gap                                                    | Why it matters                                                                                                                                                                                            | How to close it                                                                                                                                                                                                                                                                                                                          |
| ------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Progress claims and retentions                         | Most revenue is claimed monthly against a schedule of values, with retentions held back. The Construction Contracts Act 2002 sets rules for payment claims and for holding retention money in New Zealand | A Frappe app with a Progress Claim record per contract and period (claimed to date, previous, this claim, retention), a retention account, a retention release step, and a sales invoice generated from each approved claim. The rules for holding retention money need advice from the business's accountants and lawyers before design |
| Variations                                             | Variations change the contract value and the claim schedule; they are approved and priced separately                                                                                                      | A Variation record linked to the project and sales order, with approval through a Workflow, feeding the claim schedule                                                                                                                                                                                                                   |
| Steel traceability by heat number and mill certificate | Structural steel often has to be traced from the mill certificate to the member it went into                                                                                                              | Configuration first: turn on batch tracking for sections and plate, one batch per heat, with the mill certificate attached to the batch and a custom field for the heat number. Work orders then record which batches were consumed. A traceability report closes it                                                                     |
| Offcuts and remnants                                   | A 12 m length cut to 7.5 m leaves a 4.5 m remnant that is real stock, often worth tracking by length                                                                                                      | Batch per remnant with its length as an attribute, or a remnant item per section with stock in metres. Either way it needs a small app to create remnants at cutting and to offer them before new stock                                                                                                                                  |
| Nesting                                                | Nesting software decides which lengths and plates to cut; the ERP needs the resulting consumption and remnants                                                                                            | An integration that sends work orders out and reads cutting lists back through the REST API, creating stock entries and remnant batches                                                                                                                                                                                                  |
| Subcontract fabrication and coating                    | Galvanising and some fabrication go out to subcontractors with free-issue steel                                                                                                                           | Standard: Subcontracting Order with a Subcontracting BOM sends material to a supplier warehouse and receives the finished item. Configuration only                                                                                                                                                                                       |
| Site deliveries and dockets                            | Steel goes to site in loads, signed for on a docket                                                                                                                                                       | Standard Delivery Note and Delivery Trip, with a print format for the docket. Photos or signatures on delivery need a mobile app or a third party                                                                                                                                                                                        |
| NZ payroll                                             | Wages, PAYE, KiwiSaver, leave and payday filing                                                                                                                                                           | A NZ payroll service integrated by journal or API; timesheets stay in ERPNext for job costing                                                                                                                                                                                                                                            |

## Migration outline

### Phases

1. **Discovery and design (4 to 6 weeks).** Confirm the processes above, decide the organisation model (companies, cost centres, accounting dimensions), the chart of accounts mapping and the customisations to build. Prototype the progress claim app.
2. **Build and configure (8 to 12 weeks).** Masters, settings, workflows, print formats, the customisations, integrations and the data migration scripts. Repeat test migrations from D365 into a copy.
3. **Testing (4 to 6 weeks).** End-to-end process tests by the people who do the work, a full trial migration with reconciliation, and performance on real volumes.
4. **Cutover and parallel run (1 to 2 months).** Go live at a period end, run one close in both systems, then switch D365 to read-only.

These durations are a first estimate for a single-entity fabricator of this size with a small customisation set. They depend on how many entities, integrations and customisations the discovery finds.

### What data moves and how

| Data                                                                                                                                      | Approach                                                                                                                                                                                                                |
| ----------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Masters: customers, suppliers, items, BOMs, routings, warehouses, chart of accounts, price lists                                          | Export D365 data entities (for example Customers V3, Vendors V2, Released products V2) to CSV, map and clean them, load through ERPNext Data Import or a script against the REST API. Repeated in every trial migration |
| Open transactions: open sales orders, purchase orders, quotations, work orders, open projects                                             | Recreate the open balance only (what is still to deliver, receive or build), referencing the D365 document number in a custom field                                                                                     |
| Balances: trial balance, open receivables and payables by invoice, stock on hand by warehouse and batch with values, fixed asset register | Opening entries at cutover: Journal Entry for the trial balance, opening invoices for open items, Stock Reconciliation for quantities and values, assets with accumulated depreciation                                  |
| History                                                                                                                                   | Leave detailed history in D365 (read-only) or a reporting store; bring monthly balances for comparative reporting only                                                                                                  |

### Cutover

Freeze master data a week before; at the period end, close D365, extract balances and open items, load and reconcile them (trial balance, receivables and payables ageing, stock value by warehouse), sign off, then open ERPNext for transactions. A dress rehearsal of the whole cutover runs at least once before the real one.

### Parallel run

One month: enter key transactions in both systems, compare the close, and fix differences before D365 is switched off. A longer parallel run costs more than it saves for a business this size.

### Risks and mitigations

| Risk                                                                    | Mitigation                                                                                                                  |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| Progress claims and retention customisation is late or wrong            | Prototype it in discovery with real contracts; keep claims in the current process until it passes testing                   |
| Data quality in D365 (duplicate items, stale suppliers) is carried over | Clean during mapping; load only active masters; reconcile every trial migration                                             |
| Inventory values differ after the move                                  | Migrate quantities and values by warehouse and batch at a period end, and reconcile to the ledger before go-live            |
| Users lose reports they rely on                                         | Inventory the D365 reports in use in discovery and rebuild the ones that are used, not all of them                          |
| Integrations with estimating and nesting break                          | Build and test them against the copy before cutover; keep a manual fallback                                                 |
| Upgrades break customisations                                           | Keep customisations in one app, avoid overriding core classes where a hook will do, run automated tests before each upgrade |
| Hosting and support                                                     | Decide early between self-hosting, Frappe Cloud and a partner, and who answers a call at month end                          |

### What stays the same for users, and what changes

The work is the same: quotes, orders, receipts, work orders, timesheets, invoices, payments. Document names, approval steps and print layouts can be made to look familiar. What changes: a browser interface instead of the D365 client, lists and filters instead of inquiry forms, dimensions picked as separate fields rather than an account string, project claims in a new screen, and month-end procedures written afresh. Finance users notice the most change; workshop and purchasing staff the least.

### When ERPNext is the wrong choice

If the business depends on what D365 does that ERPNext does not, such as project revenue recognition and complex contract billing across several entities, finite scheduling of a constrained workshop, advanced warehousing with mobile devices, or deep Power Platform and Microsoft 365 integration, the customisation needed to replace it can cost more and carry more risk than the D365 licences it saves. The same applies if the business has no appetite to own an upgrade path for its own app, or cannot find a partner to support it. ERPNext fits best where the processes are close to standard, the licence saving is significant, and someone will look after the customisations for years.

## Where the assistant helps in a migration, and where it does not

It helps with:

- **Finding things in a new system.** Former D365 users can ask where something is ("what is arriving this week", "which jobs are late") and get the answer with a link to the list in ERPNext, which shortens the first weeks.
- **Checking migrated data.** Questions such as stock by warehouse, open orders by supplier or overdue invoices by customer give quick spot checks against D365 figures, as the user, without writing reports.
- **Routine paperwork.** Draft purchase orders, material requests and quotations, always signed off by a person.

It does not replace:

- **Mapping and loading data.** That is done by tested scripts and reconciled reports, not by a chat assistant.
- **Reconciliation and sign-off.** Totals that decide a go-live must come from ERPNext's reports and an accountant's review.
- **Process design.** The assistant can only work with the records and permissions it is given.
