# 0012. Changing drafts Foreman prepared

Status: accepted

## Context

A purchasing officer signs off "Order 2,000 M20 bolts" and then says "make that 2,500". Until now Foreman could only prepare a second purchase order, leaving two drafts to sort out by hand. People correct what they asked for all the time, so the assistant should take the correction. It must not gain more authority in doing so than the person who signs it off, and a change must never land on a document someone else has edited in the meantime.

Two questions needed an answer: whose drafts Foreman may change, and what happens when the draft moves between the docket and the sign-off.

## Decision

**Only drafts Foreman prepared, and only some fields.** `propose_draft_changes` changes a draft purchase order, quotation or material request (`UPDATABLE` in `foreman/agent/actions.py`) when an executed Foreman create action produced that very document: same record type, name and `creation`, so a later document that took a deleted draft's name does not count. It changes line quantities, rates where the create tool sets one, lines added or removed (never the last one), and the required-by date or validity. It refuses the party, company, taxes, currency and naming series, and any document that is submitted or cancelled, each with what to do in ERPNext instead. It never submits, cancels, amends or deletes.

**Who may change one: any Foreman User whom ERPNext lets write it.** Not only the person who signed off the draft. The rule is ERPNext's own write permission on the document (role permissions, user permissions and any permission query), checked before the change is worked out and again by ERPNext when the signing user saves it, never with `ignore_permissions`. Foreman adds two limits of its own on top, and nothing else:

- the document must be a draft Foreman prepared, so the tool cannot be used to edit records people made themselves;
- the type must be allowed both to be created and to be updated in Foreman Settings, so turning drafting off turns changing off too.

The alternatives were weaker. "Only the user who signed it off" would stop a purchasing manager correcting a junior's draft that ERPNext already lets them edit, and would make Foreman stricter than the ERP for no safety gain: they could open the form and change it. "Anyone who can read it" would give Foreman more authority than the person, which is the one thing it must never have.

**Conflicts: the draft's `modified` time is part of what is signed off.** The proposal stores the draft's `modified` time with the resolved change, and both are hashed. At sign-off, before anything else, the draft must still exist, still be a draft, and have that `modified` time. Otherwise nothing is saved and the user is told someone changed it and to ask Foreman to prepare the change again. Then the change is worked out again as the signing user and must hash the same, and the saved document must match the dry run's figures, as for a new draft ([ADR 0005](0005-confirmed-writes-as-drafts.md)). Merging the two edits was rejected: the docket would no longer show what is saved.

**Recorded like any other write.** The change is a Foreman Action with kind Update, its payload and docket stored byte-exact in Code fields. The save is an ordinary `Document.save()`, so ERPNext records a Version on the draft's timeline with the user as its author.

## Consequences

- A correction is one docket and one sign-off, and the draft stays a draft.
- The update receipt offers no "Discard draft": the create receipt does, and still can after a change the same user signed off. A change someone else signed off leaves the create receipt unable to discard, so one person's sign-off never deletes another's work.
- A draft edited in the form after the docket was prepared cannot be changed by that docket; the user asks again and gets a fresh one.
- Records people made themselves stay out of Foreman's reach. Widening that would need a new decision.
