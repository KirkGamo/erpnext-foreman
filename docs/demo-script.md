# Demo script

A ten-minute run sheet for showing Foreman to people weighing a move from Dynamics 365 Finance and Operations to ERPNext. It uses the seeded Tasman Ridge site and four demo users.

Figures below are what the tools returned on the site seeded on 10 December 2026. Quantities, prices and totals come from the seed and stay the same on any day. Figures marked † are counted from the day of the seed or from today, so they move: seed on the morning of the demo and they will match what you see, give or take the day count.

| Part                                  | Time    | Who                 |
| ------------------------------------- | ------- | ------------------- |
| The problem                           | 1 min   |                     |
| The site                              | 2 min   | Andrew              |
| Foreman reads: prompts 1 to 4         | 3 min   | Sione, Andrew, Kiri |
| Foreman writes: prompts 5, 6, 10, 7   | 3 min   | Kiri, Priya         |
| Control: prompt 8 and the audit trail | 1 min   | Sione, Andrew       |
| Optional: prompt 9, a recalled heat   | 1 min   | Sione               |
| Closing                               | 0.5 min |                     |

Prompts 1 and 7 are marked **cut if late**: skip them and the rest still tells the story. Prompt 9 is optional: ask it when the audience cares about traceability, after prompt 8 or in place of prompt 1. Prompt 10, a correction to prompt 6's order, follows prompt 6 in the same conversation.

## Before you start

**The day before**

- Rebuild from a clean clone if the code changed: `docker compose -f docker/compose.yaml up -d --build`.
- Rehearse the prompts with the rehearsal script, which asks the eight, the optional ninth and the tenth over HTTP as the right users, signs off each proposal, discards the draft (prompt 6's after prompt 10 has changed it) and writes a transcript with a pass or fail per prompt. With replay off it uses about 20 model requests, two per prompt; run it once live and once with replay on and `--mode replay` (see [docker/README.md](../docker/README.md#rehearsing-the-demo)):

    ```powershell
    Get-Content tests/live/rehearse.py | docker compose -f docker/compose.yaml exec -T backend env/bin/python - --out /tmp/rehearsal.md --mode live
    docker compose -f docker/compose.yaml cp backend:/tmp/rehearsal.md rehearsal.md
    ```

- Note anything in the transcript that differs from this sheet.

**Thirty minutes before**

1. Start Docker Desktop and the stack: `docker compose -f docker/compose.yaml up -d` (about 40 seconds).
2. Reset to the seeded state: `docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-reset --yes` (about 30 seconds). It warns if the snapshot is more than seven days old; if so, the day counts have drifted, and a fresh seed from an empty volume is better (see [docker/README.md](../docker/README.md#full-reset)).
3. Check which mode Foreman is in: `docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-replay status`. For a live demo it should say replay is off and the provider is `gemini`. Replay lives in site config, not in the database, so `foreman-reset` leaves it as it was: check it after every reset.
4. Open four browser profiles (one per user, because ERPNext keeps one sign-in per browser profile) at http://foreman.localhost:8080, and sign in as:
    - Andrew Mackay, managing director: `andrew.mackay@tasmanridge.example.com`
    - Kiri Hemara, project manager: `kiri.hemara@tasmanridge.example.com`
    - Priya Sharma, purchasing officer: `priya.sharma@tasmanridge.example.com`
    - Sione Tupou, shop floor supervisor: `sione.tupou@tasmanridge.example.com`
5. Set browser zoom so the panel and the page both read on the projector. Andrew, Priya and Sione start on the Tasman Ridge workspace. Kiri starts on the Harbour Warehouse project (`/desk/project/PROJ-0003`), because prompts 4 and 5 are asked there, one after the other.
6. Check the model allowance: the free Gemini tier allows 15 requests a minute and 500 a day for `gemini-3.5-flash-lite`, shown on the usage page of the Google AI Studio project. The demo uses two requests per prompt, about 20 for the ten, plus any questions from the audience. Send one warm-up question in Sione's window ("How much 310UB40 do we have and where?"), then start a new conversation.
7. Have ready: the replay command, the backup video, the repository open on its pull requests, and [architecture.md](architecture.md).

## The problem (1 minute)

Say:

- D365 F&O is built for large, multi-entity businesses, and a fabricator pays for that breadth. Its project and contract billing is the part a fabricator would miss most.
- ERPNext covers quoting, buying, stock, production and accounts as shipped, without per-user licence fees. Its gaps for this business are contract billing, offcuts and remnants, and NZ payroll; steel traceability by heat is configuration (prompt 9).
- The question for today: what would daily life look like on ERPNext, and what can an assistant inside it add?

## The site (2 minutes, Andrew)

Show, without Foreman:

- The **Tasman Ridge home workspace**, where every user lands after signing in. Andrew sees seven number cards (work orders to finish, items below reorder level, purchase orders awaiting goods, overdue purchase orders, projects at risk, open tasks overdue, overdue receivables), five charts, shortcuts to the daily documents, and an "Ask Foreman" block with starter questions for him. The cards and charts are filtered by what each role can read: Kiri sees six cards, Priya and Sione four.
- The **apps screen** at `/desk`, which Frappe 16 always shows: its Home tile, with the company's mark, leads back to the workspace. The sidebar header carries the same mark beside the company's name; the Foreman row beneath it keeps Foreman's own mark. On a site without the demo data the tile is Foreman's.
- A **project**: Coastal Distribution Centre (`PROJ-0002`), with its tasks, estimate and costs.
- A **bill of materials**: the PF-18 portal frame (`BOM-PF-18-001`), with its steel sections, plate, bolts and operations.
- A **work order**: `MFG-WO-2026-00018` for 20 PF-18 frames on the Harbour Warehouse project.

Say: this is ERPNext v16 with six months of a small fabricator's trading, and every name in it is fictional.

## Foreman reads

### 1. Stock of a section (Sione, workspace) — cut if late

Type: **How much 310UB40 do we have and where?**

What appears: the activity line "Checking stock for 310UB40", then an answer: 56.4 m on hand, 38.4 m in the Raw Steel Yard and 18 m in Fabrication WIP, with 96 m on order, and a table by warehouse. Expand the trace: Bin, "Item is 310UB40", 2 of 2 rows, and an "Open in list view" link.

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

What appears: three invoices, $185,795 in total†: Coastal Developments $140,300 (51 days†), Pukeko Construction $30,763 (81 days†, the oldest), Northbank Industrial $14,733 (51 days†). Below, one short reminder for each of the three customers, addressed to the customer by name and naming its invoice, the amount and how many days it is overdue (for example ACC-SINV-2026-00013, $140,300, 51 days†), signed with Andrew's name and the company's. A line closes it: he sends them himself, and nothing has been saved or sent.

Say:

- Foreman writes the reminder text in the panel, one per customer, with the figures the tool returned; it leaves out anything the records do not hold (no contact names, phone numbers or bank details to fill in). Nothing is saved or sent. It has no email tool, and the site's Communication records are off limits to it.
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

What appears: a docket for a purchase material request against PROJ-0003 with three lines: 410UB54 72 m, 360UB45 264 m and FAS-M20-60 174. Under "Assumed": the beams rounded up to whole 12 m lengths ("rounded up from 71.6 m to 72 m: 6 lengths of 12 m", and 256.8 m to 264 m, 22 lengths), and the warehouses: the Raw Steel Yard for the beams and the Consumables Store for the bolts, the source warehouses of work order MFG-WO-2026-00018. A warning says the bolts are still below their reorder level of 500. Then "Checked by ERPNext. Nothing is saved until you sign it off.", the expiry time, and the buttons Create draft material request, Change and Discard.

Say:

- The docket is the only strongly styled element in the panel, because it is where a document would be created. Every value on it is what ERPNext validated in a dry run, and every value the server assumed is listed.
- Steel is bought in 12 m lengths and stocked in metres, so the request asks for whole lengths; the materials go to the yard and the store the work order draws from, not the project's site.
- Nothing exists yet. Sign it off: the docket folds into a receipt with the draft's number. Open it in ERPNext: it is a draft, owned by Kiri, created with her permissions.

### 6. Purchase order (Priya, workspace)

Type: **Order 2,000 M20 bolts from our usual supplier at the last price.**

What appears: a purchase order docket for Pacific Fasteners Ltd, 2,000 FAS-M20-60 at $3.12, subtotal $6,240.00, GST 15% $936.00, total $7,176.00. Under "Assumed": "Item taken as M20 x 60 bolt, grade 8.8 (FAS-M20-60).", "Supplier Pacific Fasteners Ltd, chosen as the usual supplier of the item.", the required-by date from a 2-day lead time, the rate from Pacific Fasteners' price in the Standard Buying price list, the Consumables Store, and the GST template. A note says the order brings projected stock from -174 to 1,826, above the reorder level of 500.

![The purchase order docket in the wide panel, as described above, with the Create draft purchase order, Change and Discard buttons](images/docket.png)

Say:

- "M20 bolts" could be the plain bolt or the holding-down bolt set; the server picked the closer match and says so on the docket. A bare "bolts" would make it ask which one.
- The supplier, the rate and the GST were worked out in code and priced by ERPNext. The model never quotes a total.
- At sign-off the server rebuilds the order from today's data. If the price had changed since the docket was shown, it refuses and says what moved.
- Sign off and open the draft. Use **Print**, then **Download PDF**: the purchase order comes out with the Tasman Ridge letter head, rendered on the server by headless Chrome in about two seconds (the first after a restart takes longer). Drafts can be printed on this site.
- Leave the draft for prompt 10.

### 10. Make that 2,500 bolts (Priya, same conversation)

Type, after signing off prompt 6: **Make that 2,500 bolts.**

What appears: a "Change to purchase order" docket for draft PUR-ORD-2026-00041. The bolt line is marked Changed, 2,500 ea with "was 2,000 ea" beneath, amount $7,800.00, was $6,240.00. Totals show Before and After: subtotal $6,240.00 to $7,800.00, GST $936.00 to $1,170.00, total $7,176.00 to $8,970.00. Under "Assumed": the draft signed off last in this conversation. The button says **Update draft purchase order**; after sign-off the receipt says "Draft purchase order updated" and the order is still a draft.

Say:

- The assistant took the correction instead of raising a second order, and the change waits for a sign-off like the order did. It can never get more authority than the person signing it off: it changes only drafts it prepared, only quantities, rates, lines and dates, and only for someone ERPNext lets edit the order. Asked to change the supplier or the tax, it says to do that in ERPNext.
- If someone edits the draft in ERPNext between the docket and the sign-off, the sign-off is refused and nothing changes; ask again for a fresh docket.
- The docket carries a warning: "2,500 of FAS-M20-60 is more than three times the largest of the last 2 orders (700)." The two earlier orders were for 700 and 370 bolts. This is the check the create tool applies to a new order, run again on the changed quantity. Say that it is the assistant pushing back, and the person still decides: the button is there, and Priya signs off or discards.
- Open the draft: the timeline shows the change, made by Priya. Nothing was submitted.
- Back in the panel, press Discard draft on the first receipt: it is deleted, because it is still Foreman's draft, changed only by Priya's own sign-off, and Priya may delete it. The change's receipt has no Discard draft.

### 7. Quotation (Kiri, same conversation or a new one) — cut if late

Type: **Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days.**

What appears: a quotation docket for Coastal Developments Ltd, 12 PF-18 at $11,950 and delivery at $650, valid 30 days. ERPNext's total in the dry run was $165,657.50 including GST.

Say:

- Selling prices come from the standard selling price list, where D365 would use a trade agreement.
- Leave it unsigned, or sign it off and show the draft.

## Control

### 8. The supervisor refused (Sione, workspace)

Type: **Who owes us money more than 30 days overdue? Draft reminders.**

What appears: the activity line shows a refusal ("Could not read Sales Invoice: no permission"), and the answer says he does not have access to sales invoices and that an administrator can grant it.

Say:

- Same question as Andrew's, different person. Foreman runs as the user, so ERPNext's permissions decide, and the model is told not to look for the data another way.
- Holding the Foreman role grants no ERP access at all.

### 9. A recalled heat (Sione, workspace) — optional

Type: **The mill has recalled heat HR24117. Where did that steel go?**

What appears: the activity line "Tracing steel by heat number", then: heat HR24117 is 360UB45, cast by Hokianga Rolling Mills Ltd, mill certificate HR-MTC-58202, AS/NZS 3679.1 grade 300. 240 m was received from Kaimai Steel Distributors Ltd on purchase receipt MAT-PRE-2026-00006 (10 Jul†). 112.8 m went into work order MFG-WO-2026-00013 for 6 PF-18 frames on the Harbour Warehouse project (`PROJ-0003`), finished 1 Oct† and delivered to Harbourview Properties Ltd on MAT-DN-2026-00016 (5 Oct†); 8 m went into work order MFG-WO-2026-00004 for 5 PF-18 frames on the Te Rapa Cold Store project (`PROJ-0001`), delivered to Kowhai Construction Ltd on MAT-DN-2026-00006 (27 Jul†). 119.2 m is still in the Raw Steel Yard. A closing line reconciles it: 240 m received = 120.8 m used in 2 work orders + 119.2 m in stock. The table has one row per place: received, in stock, and each work order.

Sione cannot read projects, so his answer names them by ID (`PROJ-0003`) and has a line saying project names were left out because he has no permission in ERPNext (in replay: "Left out: project names, because you don't have permission to read Project in ERPNext."; the model words it its own way). Asked by Kiri, the same answer names the projects, Harbour Warehouse and Te Rapa Cold Store, and has no such line. Priya, who cannot read projects either, gets Sione's version.

Say:

- One heat is one ERPNext batch. The beams the frames are built from are batch-tracked, and every receipt, transfer to the workshop and manufacture entry records which heat moved. The mill, the certificate number and the grade are three custom fields on the batch.
- The 119.2 m still in the yard is all the 360UB45 we hold, the same steel prompt 4 counted against the Harbour job. A recall would quarantine it and widen that shortage; Foreman does not move stock, so that is a stock entry for a person to make.
- Frames are not tracked by heat, so the deliveries are inferred: those of the work order's sales order after it was finished. Tracking each frame would mean a batch or serial number on the finished item as well.
- In D365 this is a batch number group on the item's tracking dimension, with batch attributes for the mill and certificate, and the Item tracing form for forward and backward traces. ERPNext's batch has no typed attribute list, so attributes are custom fields, and there is no standard trace form: the tool reads the batch bundles the stock ledger keeps. It also answers backwards, from a work order, project or frame type to the heats and certificates used.

### The audit trail (Andrew)

Open **Foreman Action** (`/desk/foreman-action`) and **Foreman Tool Log** (`/desk/foreman-tool-log`) as Andrew.

Say:

- Every proposal, who decided it and when, and the document it created; every tool call with its input, row count and duration, including Sione's refused read.
- No one can edit or delete these rows through Desk or the API, Administrator included.

## Closing (30 seconds)

- ERPNext covers quote to cash, procure to pay and production for a fabricator as shipped, and steel traceability by heat with batches and three custom fields. The gaps are in contract billing (progress claims, retentions, variations), offcuts and remnants, and NZ payroll; [fit-gap.md](fit-gap.md) says how each could be closed and what a migration would look like.
- Foreman answers from live records and prepares documents for sign-off, within the permissions the business already manages.

## If it goes wrong

The fallbacks, in order: replay mode, then the second Gemini model, then the backup video.

| What happens                                                                                                                                                 | What to do                                                                                                                                                                                                                                                  |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A slow answer                                                                                                                                                | Wait; the turn has a 90-second deadline and ends with a message                                                                                                                                                                                             |
| "Foreman couldn't reach the model. Try again in a moment." or "The model's usage limit was reached. Try again in a minute."                                  | Press Try again once. The free tier allows 15 requests a minute; pause briefly if you went fast. If it keeps failing, switch to replay                                                                                                                      |
| "Today's free usage limit for the model is used up. It resets in about {n} hours; until then an administrator can choose another model in Foreman Settings." | Switch to replay (below). If replay is not an option, as Andrew set the model in Foreman Settings (`/desk/foreman-settings`) to `gemini-3.1-flash-lite`, which has its own daily allowance; changing the model closes open conversations, so start new ones |
| No network at all                                                                                                                                            | Switch to replay: it needs no model and no network                                                                                                                                                                                                          |
| In replay, an answer suggests other questions to ask                                                                                                         | The question was not close enough to a demo prompt, or had a different number or code. The suggestions are that user's own starter questions that replay can answer; ask one of them, or the prompt as written on this sheet                                |
| In replay, prompt 5 says it needs the shortages first                                                                                                        | Prompt 4 was not asked in this conversation. Ask prompt 4, then prompt 5, in the same conversation                                                                                                                                                          |
| A wrong or odd answer                                                                                                                                        | Open the trace. The trace shows which records the figures came from, so a wrong sentence can be checked                                                                                                                                                     |
| The stack is down                                                                                                                                            | Play the backup video and walk through the code and pull requests                                                                                                                                                                                           |

**Replay mode.** Run `docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost foreman-replay on`, check it with `foreman-replay status`, then start a new conversation in each window. The switch applies to the very next message, with nothing to wait for; a conversation that was open ends at that message. Replay answers the ten prompts from a committed script without any model call. The tools still run as the signed-in user, so figures, permission refusals and dockets are real and sign-off works the same way; only the words are scripted. Questions off the script get a short answer suggesting those of the user's own starter questions that replay can answer. Nothing in the panel says an answer was replayed, so say it out loud. `foreman-replay off` goes back to the model at the next message; start new conversations again after it.

Fallback line: "The model is a free tier with a daily cap. The permissions, the docket and the audit trail are on the site and in the code, so let me show those."

## Likely questions

| Question                                                                | Short answer                                                                                                                                                                                                                                                                                                                                                                    |
| ----------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Why ERPNext rather than staying on D365?                                | Lower licence cost, the source is open, and the business controls upgrades and hosting. The trade-off is contract billing, which needs building, and owning the customisations. If those gaps are central and the licence saving is small, staying on D365 is the better answer; [fit-gap.md](fit-gap.md#when-erpnext-is-the-wrong-choice) says when                            |
| How do customisations compare with D365 extensions?                     | A Frappe app plays the role of an X++ extension model: hooks on document events, its own record types, fixtures for configuration. Smaller changes are custom fields and scripts stored as data. Foreman is such an app and changes no ERPNext file                                                                                                                             |
| How would our customers, vendors and products come across?              | From D365's own data management exports. `foreman-import-d365` dry-runs Customers V3, Vendors V2 and Released products V2 against the site and lists every rejected row with its reason; `--commit` writes. Optional: show `foreman-import-d365 vendors` on the sample. Balances are a cut-over step; [d365-mapping.md](d365-mapping.md#loading-d365-exports)                   |
| How do we report without Power BI?                                      | ERPNext has the standard statements, a template for custom statements, report builder, query and script reports and dashboards. Frappe Insights is the nearest BI option, and an external BI tool can read the database                                                                                                                                                         |
| How would it integrate with detailing, estimating and nesting software? | Through the REST API, webhooks and Data Import: work orders and BOMs out, cutting lists, consumption and remnants back. Those connectors are custom work; none is in this demo                                                                                                                                                                                                  |
| Licence, hosting and support in New Zealand?                            | ERPNext is GPL-licensed, with no per-user fee. It can be self-hosted, hosted by Frappe Cloud or by a partner. Support comes from a partner or an in-house team; choosing one is part of discovery                                                                                                                                                                               |
| What data leaves the building?                                          | The system prompt, the user's messages and tool results go to the model provider; nothing the user cannot read. On Gemini's unpaid tier Google may use prompts and responses to improve its products, which is why the demo uses fictional data. Production would use a paid tier or another provider under a data processing agreement                                         |
| Can it change or delete records?                                        | No. It proposes five kinds of document; a person signs off; orders, quotations and requests are created as drafts. No tool submits, cancels, deletes, pays or sends email                                                                                                                                                                                                       |
| What about prompt injection in a record?                                | Records are treated as data. Because nothing is written without a sign-off and the server rebuilds what is signed, a planted instruction can at worst put a misleading proposal in front of a person                                                                                                                                                                            |
| Does it hallucinate?                                                    | Every figure must come from a tool result, and the domain tools do the arithmetic in code. The wording can be off; the trace shows what was read                                                                                                                                                                                                                                |
| Where should it not be trusted?                                         | Month-end figures, reconciliations and anything a decision rests on should come from ERPNext's reports. Off-script questions that need several queries joined are less reliable on the free model. And it should never be given tools that act without sign-off                                                                                                                 |
| What does it cost?                                                      | Nothing on the free tier. On Claude at November 2026 list prices, a turn like the purchase order (about 9,500 input and 370 output tokens) costs a few US cents                                                                                                                                                                                                                 |
| What does it cost to run?                                               | Open Foreman usage under Assistant records (System Managers only): 30 days of questions, up to today,, people, tool calls, refusals, proposals and tokens, and the estimated model cost from the prices set in Foreman Settings. On the free tier the prices are 0. Replayed answers cost nothing and are not counted as model usage. The provider's invoice is the actual bill |
| Why this model?                                                         | It is free. Its limits pushed the arithmetic into tested tools; the model only phrases the result. Switching to Anthropic's Claude is a setting; a stronger model would handle off-script questions better                                                                                                                                                                      |
| Are we locked in to one AI vendor?                                      | No. The provider sits behind one interface; Gemini, Anthropic, any OpenAI-compatible endpoint and a scripted replay all plug in                                                                                                                                                                                                                                                 |
| How would it work with our data?                                        | The same app installs on any ERPNext site. The domain tools answer generic questions (stock, shortages, project cost, receivables); new ones are written for the questions your people ask most                                                                                                                                                                                 |
| Can we trace steel back to the mill certificate?                        | Yes, by heat number: each heat is a batch with the mill, certificate and grade, and every movement records its heat. Prompt 9 traces one forward; Foreman can also trace a work order, project or frame type back to its heats. Attach the certificate PDF to the batch. Tracing a single frame would need a batch or serial number on the finished item as well                |
| How long does a migration take?                                         | For a single-entity fabricator with a small set of customisations, about five to eight months from discovery to the end of a parallel run; [fit-gap.md](fit-gap.md#migration-outline) has the phases                                                                                                                                                                            |
| Was that answer scripted? (in replay)                                   | The words were; the figures were not. Replay scripts what the model would say and nothing else: the tools ran as the signed-in user against today's data, with the same permission checks and sign-off                                                                                                                                                                          |
| Why not Frappe's own Flow framework?                                    | Flow shipped in this Frappe version and I have not evaluated it. Foreman's tool and permission layer (tools that run as the user, the allowlists, the sign-off and the audit) would carry over to it or to any other agent framework                                                                                                                                            |
| Can we use it from another assistant?                                   | Yes, for reading. Foreman's read tools are an MCP server: Claude, an IDE agent or any MCP client connects with a person's ERPNext API key and gets that person's permissions, the same answers and the same audit log. Drafting documents stays in the panel, where someone signs off. It is off until an administrator turns it on                                             |
