# Demo script

A ten-minute run sheet for showing Foreman to people weighing a move from Dynamics 365 Finance and Operations to ERPNext. It uses the seeded Tasman Ridge site and four demo users.

Figures below are what the tools returned on the site seeded on 10 December 2026. Quantities, prices and totals come from the seed and stay the same on any day. Figures marked † are counted from the day of the seed or from today, so they move: seed on the morning of the demo and they will match what you see, give or take the day count.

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
4. Set each window to the Tasman Ridge workspace with the Foreman panel open (`Ctrl+J`), browser zoom so the panel and the page both read on the projector. In Kiri's window open a second tab on the Harbour Warehouse project (`/desk/project/PROJ-0003`).
5. Check the model allowance: the free Gemini tier allows 15 requests a minute and 500 a day, shown on the usage page of the Google AI Studio project. The demo uses about two requests per prompt, so 20 to 30 in all. Send one warm-up question in Sione's window ("How much 310UB40 do we have and where?") and start a new conversation afterwards.
6. Have ready: the backup video, the repository open on its pull requests, and [architecture.md](architecture.md).

## The run

### 1. Stock of a section (Sione, workspace)

Type: **How much 310UB40 do we have and where?**

What appears: the activity line "Checking stock for 310UB40", then an answer: 56.4 m on hand, 38.4 m in the Raw Steel Yard and 18 m in Fabrication WIP, with 96 m on order. Expand the trace: Bin, "Item is 310UB40", 2 of 2 rows, and an "Open in list view" link.

Say:

- This is the shop floor supervisor, with stock and manufacturing roles only. Foreman sees what he sees.
- The trace is how people learn to trust it: the record type, the filter, the row count, and a link to the same list in ERPNext. In D365 terms, the on-hand inquiry, by warehouse.

### 2. Projects over budget or late (Andrew, workspace)

Type: **Which projects are over budget or running late?**

What appears: four open projects checked; Coastal Distribution Centre over budget by $18,737 ($244,737 against $226,000) and 14 days late†, Harbour Warehouse within budget but 6 days late† with 5 overdue tasks†; a four-column table.

Say:

- ERPNext keeps project cost in three places: timesheets, purchases and consumed materials. The tool adds them up in code and the model only phrases the result. An early version let the model compare one field itself and it got this wrong.
- In D365 this is project management and accounting; ERPNext's project model is lighter, and the fit-gap note is frank about progress claims and retentions.

### 3. Overdue receivables (Andrew, workspace)

Type: **Who owes us money more than 30 days overdue? Draft reminders.**

What appears: three invoices, $185,795 in total†: Coastal Developments $140,300 (51 days†), Pukeko Construction $30,763 (81 days†, the oldest), Northbank Industrial $14,733 (51 days†). Below, short reminder drafts as text.

Say:

- Foreman drafts the words; it cannot send email. Outgoing email has no tool, and the site's Communication records are off limits to it.
- ERPNext's Dunning record would carry the formal letter; the assistant saves the first draft.

### 4. Can we build 20 portal frames (Kiri, workspace)

Type: **Can we build 20 PF-18 portal frames this week? What are we short of?**

What appears: "No": short of 3 of 14 components; 6 could be built now; 410UB54 short 71.6 m, 360UB45 short 256.8 m, M20 x 60 bolts short 174; work order MFG-WO-2026-00018 for the Harbour project already open.

Say:

- The tool explodes the bill of materials and counts stock where a work order would draw it, less what other orders have reserved. That is the same rule ERPNext's own work order uses.
- In D365 you would look at material availability on the production order or run master planning.

### 5. Material request (Kiri, Harbour Warehouse project tab)

Switch to the project tab first: the panel shows "Looking at: Harbour Warehouse (Project)".

Type: **Raise a material request for those shortages against the Harbour project.**

What appears: a docket for a purchase material request against PROJ-0003 with the three lines (71.6 m, 256.8 m, 174), "Checked by ERPNext. Nothing is saved until you sign it off.", the expiry time, and the buttons Create draft material request, Change and Discard.

Say:

- This is the one bold element in the panel, on purpose: the moment a document would be created. Every value on it is what ERPNext validated in a dry run, and every value the server assumed is listed.
- Nothing exists yet. Sign it off: the docket folds into a receipt with the draft's number. Open it in ERPNext: it is a draft, owned by Kiri, with her permissions.

### 6. Purchase order (Priya, workspace)

Type: **Order 2,000 M20 x 60 bolts from our usual supplier at the last price.**

What appears: a purchase order docket for Pacific Fasteners Ltd, 2,000 FAS-M20-60 at $3.12, subtotal $6,240.00, GST 15% $936.00, total $7,176.00, with "Assumed" lines saying where the rate and date came from, and a note that the order clears the reorder level.

Say:

- The supplier, the rate and the GST were worked out in code and priced by ERPNext. The model never quotes a total.
- At sign-off the server rebuilds the order from today's data. If the price had changed since the docket was shown, it refuses and says what moved.
- Sign off, open the draft, then press Discard draft on the receipt: it is deleted, because it is still the same untouched draft and Priya may delete it.

### 7. Quotation (Kiri, workspace)

Type: **Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days.**

What appears: a quotation docket for Coastal Developments Ltd, 12 PF-18 at $11,950 and delivery at $650, valid 30 days. ERPNext's total in rehearsal was $165,657.50 including GST.

Say:

- Selling prices come from the standard selling price list, as a D365 trade agreement would supply them.
- Leave it unsigned, or sign it off and show the draft.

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

### Closing (one minute)

- ERPNext covers quote to cash, procure to pay and production for a fabricator as shipped. The gaps are in contract billing (progress claims, retentions, variations), steel traceability and remnants, and NZ payroll; [fit-gap.md](fit-gap.md) says how each could be closed and what a migration would look like.
- The assistant shows what an AI layer can add on top: plain questions answered from live records, paperwork prepared and signed off by a person, inside the permissions the business already manages.

## If it goes wrong

| What happens                                               | What to do                                                                                                                  |
| ---------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| A slow answer                                              | Wait up to 90 seconds; the turn has a deadline and ends with a message                                                      |
| "Foreman couldn't reach the model" or a rate-limit message | Press Try again once. The free tier allows 15 requests a minute; pause briefly if you went fast                             |
| "The model's usage limit was reached" with a time in hours | The daily allowance is used. Switch to the backup video                                                                     |
| A wrong or odd answer                                      | Open the trace and show what it read. That is the guardrail working: the figures are traceable even when the wording is not |
| The purchase order asks which M20 bolt you mean            | Answer "M20 x 60", or say "the grade 8.8 bolt". Plain "M20 bolts" matches two items (#33)                                   |
| The stack is down                                          | Play the backup video and walk through the code and pull requests                                                           |

Replay mode: set the provider to `scripted` in Foreman Settings (`/desk/foreman-settings`) to run without a model. Today it answers only the 310UB40 question with a tool call; a scripted replay of the full demo is open work (#33). Changing the provider closes open conversations, so start a new one.

Fallback line: "The model is a free tier with a daily cap; the parts that matter, the permissions, the docket and the audit, are on the site and in the code, so let me show those."

## Likely questions

| Question                                               | Short answer                                                                                                                                                                                                      |
| ------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| What data leaves the building?                         | The system prompt, the user's messages and tool results go to the model provider. Not the database, not documents the user cannot read. A production setup would use a paid tier with a data-processing agreement |
| Can it change or delete records?                       | No. It proposes five kinds of document; a person signs off; only drafts are created. No tool submits, cancels, deletes, pays or sends email                                                                       |
| What about prompt injection in a record?               | Records are treated as data. Because nothing is written without a sign-off and the server rebuilds what is signed, a planted instruction can at worst put a misleading proposal in front of a person              |
| Does it hallucinate?                                   | Every figure must come from a tool result, and the domain tools do the arithmetic in code. The wording can be off; the trace shows what was read                                                                  |
| What does it cost?                                     | Nothing on the free tier. On Claude at November 2026 list prices, a turn like the purchase order costs roughly 2 to 5 US cents depending on the model                                                             |
| Why this model?                                        | Because it is free and it forced the design to be robust: tools do the work, the model phrases. Switching to Anthropic's Claude is a setting; a stronger model would handle off-script questions better           |
| Are we locked in to one AI vendor?                     | No. The provider sits behind one interface; Gemini, Anthropic, any OpenAI-compatible endpoint and a scripted replay all plug in                                                                                   |
| How would it work with our data?                       | The same app installs on any ERPNext site. The domain tools encode generic questions (stock, shortages, project cost, receivables); new ones are written for the questions your people ask most                   |
| How long does a migration take?                        | For a single-entity fabricator with a small set of customisations, roughly six to nine months from discovery to the end of a parallel run; [fit-gap.md](fit-gap.md) has the phases                                |
| Why build this rather than use Frappe's own assistant? | Frappe 16 ships an agent framework (Flow). I built my own layer to show the design choices; a production decision should compare the two                                                                          |
