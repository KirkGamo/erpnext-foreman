# Demo script

A ten-minute run sheet for showing Foreman to people weighing a move from Dynamics 365 Finance and Operations to ERPNext. It uses the seeded Tasman Ridge site and four demo users.

Figures below are what the tools returned on the site seeded on 10 December 2026. Quantities, prices and totals come from the seed and stay the same on any day. Figures marked † are counted from the day of the seed or from today, so they move: seed on the morning of the demo and they will match what you see, give or take the day count.

| Part                                  | Time    | Who                 |
| ------------------------------------- | ------- | ------------------- |
| The problem                           | 1 min   |                     |
| The site                              | 2 min   | Andrew              |
| Foreman reads: prompts 1 to 4         | 3 min   | Sione, Andrew, Kiri |
| Foreman writes: prompts 5 to 7        | 2.5 min | Kiri, Priya         |
| Control: prompt 8 and the audit trail | 1 min   | Sione, Andrew       |
| Closing                               | 0.5 min |                     |

Prompts 1 and 7 are marked **cut if late**: skip them and the rest still tells the story.

## Before you start

**The day before**

- Rebuild from a clean clone if the code changed: `docker compose -f docker/compose.yaml up -d --build`.
- Rehearse the eight prompts once and note anything that differs from this sheet.

**Thirty minutes before**

1. Start Docker Desktop and the stack: `docker compose -f docker/compose.yaml up -d` (about 40 seconds).
2. Reset to the seeded state: `docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-reset --yes` (about 30 seconds). It warns if the snapshot is more than seven days old; if so, the day counts have drifted, and a fresh seed from an empty volume is better (see [docker/README.md](../docker/README.md#full-reset)).
3. Open four browser profiles (one per user, because ERPNext keeps one sign-in per browser profile) at http://foreman.localhost:8080, and sign in as:
    - Andrew Mackay, managing director: `andrew.mackay@tasmanridge.example.com`
    - Kiri Hemara, project manager: `kiri.hemara@tasmanridge.example.com`
    - Priya Sharma, purchasing officer: `priya.sharma@tasmanridge.example.com`
    - Sione Tupou, shop floor supervisor: `sione.tupou@tasmanridge.example.com`
4. Set browser zoom so the panel and the page both read on the projector. Andrew, Priya and Sione start on the Tasman Ridge workspace. Kiri starts on the Harbour Warehouse project (`/desk/project/PROJ-0003`), because prompts 4 and 5 are asked there, one after the other.
5. Check the model allowance: the free Gemini tier allows 15 requests a minute and 500 a day for `gemini-3.5-flash-lite`, shown on the usage page of the Google AI Studio project. The demo uses about two requests per prompt, so 20 to 30 in all. Send one warm-up question in Sione's window ("How much 310UB40 do we have and where?"), then start a new conversation.
6. Have ready: the backup video, the repository open on its pull requests, and [architecture.md](architecture.md).

## The problem (1 minute)

Say:

- D365 F&O is built for large, multi-entity businesses, and a fabricator pays for that breadth. Its project and contract billing is the part a fabricator would miss most.
- ERPNext covers quoting, buying, stock, production and accounts as shipped, without per-user licence fees. Its gaps for this business are contract billing, steel traceability and NZ payroll.
- The question for today: what would daily life look like on ERPNext, and what can an assistant inside it add?

## The site (2 minutes, Andrew)

Show, without Foreman:

- The **Tasman Ridge workspace**: number cards such as projects at risk, overdue receivables, items below reorder level and overdue purchase orders, and two charts: overdue receivables by customer and monthly sales.
- A **project**: Coastal Distribution Centre (`PROJ-0002`), with its tasks, estimate and costs.
- A **bill of materials**: the PF-18 portal frame (`BOM-PF-18-001`), with its steel sections, plate, bolts and operations.
- A **work order**: `MFG-WO-2026-00018` for 20 PF-18 frames on the Harbour Warehouse project.

Say: this is ERPNext v16 with six months of a small fabricator's trading, and every name in it is fictional.

## Foreman reads

### 1. Stock of a section (Sione, workspace) — cut if late

Type: **How much 310UB40 do we have and where?**

What appears: the activity line "Checking stock for 310UB40", then an answer: 56.4 m on hand, 38.4 m in the Raw Steel Yard and 18 m in Fabrication WIP, with 96 m on order. Expand the trace: Bin, "Item is 310UB40", 2 of 2 rows, and an "Open in list view" link.

Say:

- This is the shop floor supervisor, with stock and manufacturing roles only. Foreman sees what he sees.
- The trace shows the record type, the filter, the row count and a link to the same list in ERPNext. In D365 terms, the on-hand inquiry by warehouse.

### 2. Projects over budget or late (Andrew, workspace)

Type: **Which projects are over budget or running late?**

What appears: four open projects checked; Coastal Distribution Centre over budget by $18,737 ($244,737 against $226,000) and 14 days late†, Harbour Warehouse within budget but 6 days late† with 5 overdue tasks†; a four-column table.

Say:

- ERPNext keeps project cost in three places: timesheets, purchases and consumed materials. The tool adds them up in code and the model only phrases the result. An early version let the model compare one field itself and it got this wrong.
- In D365 this is project management and accounting; ERPNext's project model is lighter, and the fit-gap note covers progress claims and retentions.

### 3. Overdue receivables (Andrew, workspace)

Type: **Who owes us money more than 30 days overdue? Draft reminders.**

What appears: three invoices, $185,795 in total†: Coastal Developments $140,300 (51 days†), Pukeko Construction $30,763 (81 days†, the oldest), Northbank Industrial $14,733 (51 days†). Below, short reminder drafts as text in the answer.

Say:

- Foreman writes the reminder text in the panel; nothing is saved or sent. It has no email tool, and the site's Communication records are off limits to it.
- ERPNext's Dunning record would carry a formal reminder letter.

### 4. Can we build 20 portal frames (Kiri, Harbour Warehouse project)

The panel's context chip names the Harbour Warehouse project.

Type: **Can we build 20 PF-18 portal frames this week? What are we short of?**

What appears: "No": short of 3 of 14 components; 6 could be built now; 410UB54 short 71.6 m, 360UB45 short 256.8 m, M20 x 60 bolts short 174; work order MFG-WO-2026-00018 for the Harbour project already open.

Say:

- The tool explodes the bill of materials and counts stock in the warehouses a work order would draw from, less what other orders have reserved.
- In D365 you would look at material availability on the production order or run master planning.

## Foreman writes

### 5. Material request (Kiri, same page, same conversation)

Stay on the Harbour Warehouse project and in the same conversation: "those shortages" refers to the answer to prompt 4, and a new conversation or a second tab would not know about it.

Type: **Raise a material request for those shortages against the Harbour project.**

What appears: a docket for a purchase material request against PROJ-0003 with the three lines (71.6 m, 256.8 m, 174), "Checked by ERPNext. Nothing is saved until you sign it off.", the expiry time, and the buttons Create draft material request, Change and Discard.

Say:

- The docket is the only strongly styled element in the panel, because it is where a document would be created. Every value on it is what ERPNext validated in a dry run, and every value the server assumed is listed.
- Nothing exists yet. Sign it off: the docket folds into a receipt with the draft's number. Open it in ERPNext: it is a draft, owned by Kiri, created with her permissions.

### 6. Purchase order (Priya, workspace)

Type: **Order 2,000 M20 x 60 bolts from our usual supplier at the last price.**

What appears: a purchase order docket for Pacific Fasteners Ltd, 2,000 FAS-M20-60 at $3.12, subtotal $6,240.00, GST 15% $936.00, total $7,176.00, with "Assumed" lines saying where the rate and date came from, and a note that the order clears the reorder level.

Say:

- The supplier, the rate and the GST were worked out in code and priced by ERPNext. The model never quotes a total.
- At sign-off the server rebuilds the order from today's data. If the price had changed since the docket was shown, it refuses and says what moved.
- Sign off, open the draft, then press Discard draft on the receipt: it is deleted, because it is still the same untouched draft and Priya may delete it.

### 7. Quotation (Kiri, same conversation or a new one) — cut if late

Type: **Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days.**

What appears: a quotation docket for Coastal Developments Ltd, 12 PF-18 at $11,950 and delivery at $650, valid 30 days. ERPNext's total in the dry run was $165,657.50 including GST.

Say:

- Selling prices come from the standard selling price list, where D365 would use a trade agreement.
- Leave it unsigned, or sign it off and show the draft.

## Control

### 8. The supervisor refused (Sione, workspace)

Type: **Who owes us money more than 30 days overdue? Draft reminders.**

What appears: the activity line shows a refusal ("Could not read Sales Invoice: no permission"), and the answer says he does not have permission to read sales invoices and that an administrator can grant access.

Say:

- Same question as Andrew's, different person. Foreman runs as the user, so ERPNext's permissions decide, and the model is told not to look for the data another way.
- Holding the Foreman role grants no ERP access at all.

### The audit trail (Andrew)

Open **Foreman Action** (`/desk/foreman-action`) and **Foreman Tool Log** (`/desk/foreman-tool-log`) as Andrew.

Say:

- Every proposal, who decided it and when, and the document it created; every tool call with its input, row count and duration, including Sione's refused read.
- No one can edit or delete these rows through Desk or the API, Administrator included.

## Closing (30 seconds)

- ERPNext covers quote to cash, procure to pay and production for a fabricator as shipped. The gaps are in contract billing (progress claims, retentions, variations), steel traceability and remnants, and NZ payroll; [fit-gap.md](fit-gap.md) says how each could be closed and what a migration would look like.
- Foreman answers from live records and prepares documents for sign-off, within the permissions the business already manages.

## If it goes wrong

| What happens                                                                                                                                                 | What to do                                                                                                                                                                                                                                                                          |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A slow answer                                                                                                                                                | Wait; the turn has a 90-second deadline and ends with a message                                                                                                                                                                                                                     |
| "Foreman couldn't reach the model. Try again in a moment." or "The model's usage limit was reached. Try again in a minute."                                  | Press Try again once. The free tier allows 15 requests a minute; pause briefly if you went fast                                                                                                                                                                                     |
| "Today's free usage limit for the model is used up. It resets in about {n} hours; until then an administrator can choose another model in Foreman Settings." | The day's allowance for this model is gone. As Andrew, set the model in Foreman Settings (`/desk/foreman-settings`) to `gemini-3.1-flash-lite`, which has its own daily allowance. Changing the model closes open conversations, so start new ones. Otherwise play the backup video |
| A wrong or odd answer                                                                                                                                        | Open the trace. The trace shows which records the figures came from, so a wrong sentence can be checked                                                                                                                                                                             |
| The purchase order asks which M20 bolt you mean                                                                                                              | Answer "M20 x 60", or "the grade 8.8 bolt". Plain "M20 bolts" matches two items (#33)                                                                                                                                                                                               |
| The stack is down                                                                                                                                            | Play the backup video and walk through the code and pull requests                                                                                                                                                                                                                   |

Replay without a model: setting the provider to `scripted` in Foreman Settings runs without any model call, but today it replays only the 310UB40 stock question; it cannot run the rest of the demo (#33). Changing the provider also closes open conversations.

Fallback line: "The model is a free tier with a daily cap. The permissions, the docket and the audit trail are on the site and in the code, so let me show those."

## Likely questions

| Question                                                                | Short answer                                                                                                                                                                                                                                                                                                                                         |
| ----------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Why ERPNext rather than staying on D365?                                | Lower licence cost, the source is open, and the business controls upgrades and hosting. The trade-off is contract billing, which needs building, and owning the customisations. If those gaps are central and the licence saving is small, staying on D365 is the better answer; [fit-gap.md](fit-gap.md#when-erpnext-is-the-wrong-choice) says when |
| How do customisations compare with D365 extensions?                     | A Frappe app plays the role of an X++ extension model: hooks on document events, its own record types, fixtures for configuration. Smaller changes are custom fields and scripts stored as data. Foreman is such an app and changes no ERPNext file                                                                                                  |
| How do we report without Power BI?                                      | ERPNext has the standard statements, a template for custom statements, report builder, query and script reports and dashboards. Frappe Insights is the nearest BI option, and an external BI tool can read the database                                                                                                                              |
| How would it integrate with detailing, estimating and nesting software? | Through the REST API, webhooks and Data Import: work orders and BOMs out, cutting lists, consumption and remnants back. Those connectors are custom work; none is in this demo                                                                                                                                                                       |
| Licence, hosting and support in New Zealand?                            | ERPNext is GPL-licensed, with no per-user fee. It can be self-hosted, hosted by Frappe Cloud or by a partner. Support comes from a partner or an in-house team; choosing one is part of discovery                                                                                                                                                    |
| What data leaves the building?                                          | The system prompt, the user's messages and tool results go to the model provider; nothing the user cannot read. On Gemini's unpaid tier Google may use prompts and responses to improve its products, which is why the demo uses fictional data. Production would use a paid tier or another provider under a data processing agreement              |
| Can it change or delete records?                                        | No. It proposes five kinds of document; a person signs off; orders, quotations and requests are created as drafts. No tool submits, cancels, deletes, pays or sends email                                                                                                                                                                            |
| What about prompt injection in a record?                                | Records are treated as data. Because nothing is written without a sign-off and the server rebuilds what is signed, a planted instruction can at worst put a misleading proposal in front of a person                                                                                                                                                 |
| Does it hallucinate?                                                    | Every figure must come from a tool result, and the domain tools do the arithmetic in code. The wording can be off; the trace shows what was read                                                                                                                                                                                                     |
| Where should it not be trusted?                                         | Month-end figures, reconciliations and anything a decision rests on should come from ERPNext's reports. Off-script questions that need several queries joined are less reliable on the free model. And it should never be given tools that act without sign-off                                                                                      |
| What does it cost?                                                      | Nothing on the free tier. On Claude at November 2026 list prices, a turn like the purchase order (about 9,500 input and 370 output tokens) costs a few US cents                                                                                                                                                                                      |
| Why this model?                                                         | It is free. Its limits pushed the arithmetic into tested tools; the model only phrases the result. Switching to Anthropic's Claude is a setting; a stronger model would handle off-script questions better                                                                                                                                           |
| Are we locked in to one AI vendor?                                      | No. The provider sits behind one interface; Gemini, Anthropic, any OpenAI-compatible endpoint and a scripted replay all plug in                                                                                                                                                                                                                      |
| How would it work with our data?                                        | The same app installs on any ERPNext site. The domain tools answer generic questions (stock, shortages, project cost, receivables); new ones are written for the questions your people ask most                                                                                                                                                      |
| How long does a migration take?                                         | For a single-entity fabricator with a small set of customisations, about five to eight months from discovery to the end of a parallel run; [fit-gap.md](fit-gap.md#migration-outline) has the phases                                                                                                                                                 |
| Why not Frappe's own Flow framework?                                    | Flow shipped in this Frappe version and I have not evaluated it. Foreman's tool and permission layer (tools that run as the user, the allowlists, the sign-off and the audit) would carry over to it or to any other agent framework                                                                                                                 |
