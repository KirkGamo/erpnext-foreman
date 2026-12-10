# 0005. Confirmed writes as drafts only, re-validated at sign-off

Status: accepted

## Context

Letting a model create ERP documents is the main risk of an assistant. A model can misread a request, and text inside a record can try to steer it. Prices and defaults can change between the moment a proposal is shown and the moment it is approved.

## Decision

Write tools never write. They check the user's create permission, the allowlist and a hard list in code, build the document with every default filled in code, dry-run it through ERPNext's validation in a savepoint that is always rolled back, and store a pending action with a hash of what would be saved. The user signs off in the panel. The server then locks the action, rebuilds the document from the stored input as the user with current data, refuses if the hash differs, inserts a draft, and compares it with the validated digest. Only drafts are created; there is no submit, cancel, delete, payment or email tool.

## Consequences

- No document exists without a person's click, and what is saved is what was shown or nothing at all.
- A sign-off is idempotent; replays and other users' attempts are refused.
- Every kind of document needs its own builder and checks, so adding a document type takes a new builder, digest and tests.
- Users still submit drafts themselves in ERPNext, which keeps posting to the ledger a human act.
