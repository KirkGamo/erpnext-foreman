# 0001. A Frappe app inside Desk rather than a separate service

Status: accepted

## Context

Foreman needs ERPNext data, ERPNext permissions and a place in the user's daily screen. A separate service (a chat web app or a bot) would reach ERPNext through its REST API with a service account or the user's token, and would have to re-implement permission checks or trust a broad account.

## Decision

Foreman is a Frappe app installed on the site. Its panel is a bundle loaded into Desk; its endpoints are whitelisted methods; its tools call the Frappe ORM in-process as the signed-in user; its records are doctypes in the same database. Nothing in ERPNext's own code is changed.

## Consequences

- ERPNext's role permissions, user permissions and validations apply to every read and write without any extra code.
- The panel sees the page the user is on and links straight into Desk records and lists.
- Foreman is tied to Frappe's release cycle and must be retested at each ERPNext upgrade.
- Scaling the assistant means scaling the site's workers; it cannot be deployed apart from ERPNext.
