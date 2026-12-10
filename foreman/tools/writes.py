"""Write tools: a proposal for sign-off, and the write itself once a person signs it off.

A write tool never writes (docs/contracts.md section 1.2, rule 6). It checks the user may create the
record type, resolves what the model named, works out every default in code (price, warehouse, date,
GST, cost centre), then builds the document and runs ERPNext's own validation on it inside a
savepoint that is always rolled back. What ERPNext made of it (lines, totals, taxes, cost centres)
becomes the docket, and every "Assumed" line on it is written from the validated document and from
what the builder itself defaulted, never by the model. The pending Foreman Action keeps the tool
input, the exact values that will be saved and their hash, and a digest of the validated document.

Signing off (`foreman.api.confirm_action`) runs the same builder again against current data. If any
value it would save differs (a price moved, an item was renamed, a default changed, the stored
payload was altered), nothing is written and the action fails as `changed`. Otherwise the draft is
inserted as the user, with their own permissions, and its digest compared with the one shown.

Naming. The dry run inserts under a throwaway name (`insert(set_name=...)`), so no naming series is
read or advanced, not even inside the rolled-back savepoint. Side effects a savepoint cannot undo
(queued realtime messages, after-commit callbacks, message log) are dropped with Frappe's own helpers
for the same job in `frappe.desk.form.linked_with`.
"""

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import frappe
from frappe import _
from frappe.desk.form.linked_with import capture_pending_side_effects, discard_side_effects_since
from pydantic import BaseModel

from foreman.access import store_writes
from foreman.agent import actions
from foreman.agent.events import EVENT_NAME, action_updated
from foreman.agent.tooling import DocRef, ToolContext, ToolError, ToolResult
from foreman.codec import dumps
from foreman.store import ACTION, action_dict
from foreman.times import to_db
from foreman.tools import domain
from foreman.tools.base import (
	ALLOWLIST,
	PERMISSION,
	ItemHints,
	config,
	expected_failures,
	find_record,
	require,
	resolve_doctype,
	resolve_item,
	site_today,
	title_field,
	unreadable,
)
from foreman.tools.inputs import (
	AddCommentInput,
	AddTaskInput,
	ProposeMaterialRequestInput,
	ProposePurchaseOrderInput,
	ProposeQuotationInput,
)

DRY_RUN_SAVEPOINT = "foreman_proposal"
WRITE_SAVEPOINT = "foreman_write"
# Recent orders read to judge whether a quantity is unusual.
RECENT_ORDERS = 5


class Changed(Exception):
	"""The document would no longer be the one the user signed off."""


class Rejected(Exception):
	"""ERPNext refused the document."""


class Denied(Exception):
	"""The user may no longer create the document, or no longer reach a record on it."""


@dataclass
class RateSource:
	"""Where the builder took a line's rate from, so the docket can say it in words."""

	kind: str  # "given", "party_price", "list_price" or "last_order"
	rate: float
	price_list: str | None = None
	party: str | None = None
	order: str | None = None
	order_date: Any = None


@dataclass
class Draft:
	"""A document ready to dry-run or write, with what the docket says about it."""

	doctype: str
	values: dict[str, Any]
	title: str
	noun: str
	primary_label: str
	done_label: str
	# The tax template doctype whose rows are added from `values["taxes_and_charges"]`.
	taxes: str | None = None
	# Steps after the insert: {"assign_to": user} for a task, {"comment": True} for a comment.
	after: dict[str, Any] = field(default_factory=dict)
	fields: list[dict[str, Any]] = field(default_factory=list)
	# Defaults the builder chose that do not depend on ERPNext's figures, in order.
	assumptions: list[str] = field(default_factory=list)
	warnings: list[str] = field(default_factory=list)
	# Context worth knowing that is not a problem: who is notified, what prints.
	notes: list[str] = field(default_factory=list)
	quantities: list[tuple[str, float]] = field(default_factory=list)
	# "priced" (item, qty, rate, amount), "stock" (item, qty) or None.
	lines: str | None = None
	# Per line: where its rate came from (priced lines only).
	rate_sources: list[RateSource | None] = field(default_factory=list)
	# What a line's warehouse is called on the docket: "Deliver to" or "For".
	place_label: str = ""
	# How the document's own date is named when it moves: "the order date".
	date_words: str = "the date"
	# The item defaults' cost centre per item code, to say where ERPNext's cost centre came from.
	default_cost_centres: dict[str, str] = field(default_factory=dict)
	# Records the document links to, as (doctype, name): checked when ERPNext refuses access.
	links: list[tuple[str, str]] = field(default_factory=list)

	def saved(self) -> dict[str, Any]:
		"""Exactly what will be written; its hash is what the user signs off."""
		return {"doctype": self.doctype, "values": self.values, "taxes": self.taxes, "after": self.after}


class AccessError(ToolError):
	"""The user may not create the document, or may not reach a record on it."""


def no_create_permission(label: str) -> ToolError:
	return AccessError(
		f"The user does not have permission to create {label} in ERPNext. Tell them so, and that an "
		"administrator can grant access if they need it. Do not try to create it another way.",
		summary=_("No permission to create {0}").format(_(label)),
		refusal=PERMISSION,
	)


def no_access(doctype: str, name: str, noun: str) -> ToolError:
	return AccessError(
		f"The user does not have access to {doctype} {name} in ERPNext, so the {noun} cannot be prepared. "
		"Tell them so, and that an administrator can grant access if they need it.",
		summary=_("You don't have access to {0}").format(name),
		refusal=PERMISSION,
	)


def require_create(doctype: str, label: str) -> None:
	"""The user's own create permission first, then Foreman's hard list and its settings."""
	if not frappe.has_permission(doctype, "create"):
		raise no_create_permission(label)
	require_writable(doctype, label)


def require_writable(doctype: str, label: str) -> None:
	allowed = config().allowed_doctypes.get(doctype)
	if not actions.is_creatable(doctype) or not allowed or not allowed.allow_create:
		raise ToolError(
			f"Foreman is not allowed to create {label} in its settings. Tell the user they can create it in "
			"ERPNext themselves, or ask an administrator to allow it in Foreman Settings.",
			summary=_("Could not prepare {0}: not available to Foreman").format(_(label)),
			refusal=ALLOWLIST,
		)


def check_limits(ctx: ToolContext) -> None:
	problem = actions.session_problem(
		frappe.db.count(ACTION, {"turn": ctx.turn_id}),
		frappe.db.count(ACTION, {"session": ctx.session_id}),
		config().caps,
	)
	if problem:
		raise ToolError(problem, summary=_("Could not prepare another proposal in this answer"))


def check_caps(draft: Draft) -> None:
	if problem := actions.cap_problem(draft.quantities, config().caps):
		raise ToolError(problem, summary=_("Could not prepare {0}: over Foreman's limits").format(draft.noun))


def sentence(text: str) -> str:
	"""ERPNext's messages often lack a full stop; one is added so the next sentence reads apart."""
	text = (text or "").strip()
	return text if not text or text[-1] in ".!?" else text + "."


def parse_date(text: str | None, today: date, what: str) -> date | None:
	if not text:
		return None
	try:
		value = date.fromisoformat(text.strip()[:10])
	except ValueError as error:
		raise ToolError(
			f"{text!r} is not a date. Give {what} as YYYY-MM-DD.",
			summary=_("Could not read the date {0}").format(text),
		) from error
	if value < today:
		raise ToolError(
			f"{what.capitalize()} {value.isoformat()} is in the past. Ask the user for a later date.",
			summary=_("Could not use a date in the past"),
		)
	return value


def item_details(codes: list[str], company: str) -> dict[str, dict[str, Any]]:
	"""Per item: name, description, unit, lead time, the company's defaults (warehouse, supplier,
	cost centres) and its first reorder rule."""
	rows = frappe.get_list(
		"Item",
		filters={"name": ["in", codes]},
		fields=[
			"name",
			"item_name",
			"description",
			"stock_uom",
			"lead_time_days",
			"is_stock_item",
			"is_purchase_item",
			"is_sales_item",
			"item_defaults.company as company",
			"item_defaults.default_warehouse as default_warehouse",
			"item_defaults.default_supplier as default_supplier",
			"item_defaults.buying_cost_center as buying_cost_center",
			"item_defaults.selling_cost_center as selling_cost_center",
			"reorder_levels.warehouse as reorder_warehouse",
			"reorder_levels.warehouse_reorder_level as reorder_level",
		],
		limit=len(codes) * 8,
	)
	details: dict[str, dict[str, Any]] = {}
	for row in rows:
		entry = details.setdefault(
			row["name"],
			{
				"name": row["name"],
				"item_name": row["item_name"],
				"description": row.get("description") or row["item_name"],
				"stock_uom": row["stock_uom"],
				"lead_time_days": int(row.get("lead_time_days") or 0),
				"is_stock_item": bool(row.get("is_stock_item")),
				"is_purchase_item": bool(row.get("is_purchase_item")),
				"is_sales_item": bool(row.get("is_sales_item")),
				"default_warehouse": None,
				"default_supplier": None,
				"buying_cost_center": None,
				"selling_cost_center": None,
				"reorder_warehouse": None,
				"reorder_level": None,
			},
		)
		if row.get("company") == company:
			for key in ("default_warehouse", "default_supplier", "buying_cost_center", "selling_cost_center"):
				entry[key] = entry[key] or row.get(key)
		if row.get("reorder_warehouse") and not entry["reorder_warehouse"]:
			entry["reorder_warehouse"] = row["reorder_warehouse"]
			entry["reorder_level"] = row.get("reorder_level")
	return details


def resolve_items(
	texts: list[str], company: str, hints: ItemHints | None = None, assumptions: list[str] | None = None
) -> list[dict[str, Any]]:
	"""The items the lines name. Each item taken from loose words adds an "Assumed" line saying which
	it was, so the person signing off sees the match, not only the model's words."""
	require("Item")
	codes = []
	for text in texts:
		row, assumed = resolve_item(text.strip(), hints)
		codes.append(row["name"])
		if assumed and assumptions is not None and assumed not in assumptions:
			assumptions.append(assumed)
	details = item_details(list(dict.fromkeys(codes)), company)
	return [details[code] for code in codes]


def item_label(item: dict[str, Any]) -> str:
	return f"{item['item_name']} ({item['name']})"


def item_row(item: dict[str, Any], quantity: float) -> dict[str, Any]:
	"""The start of a line. Name and description are set from the item as ERPNext would fill them,
	so a rename or a new description before sign-off changes what would be saved."""
	return {
		"item_code": item["name"],
		"item_name": item["item_name"],
		"description": item["description"],
		"qty": quantity,
		"uom": item["stock_uom"],
	}


def price_list_rate(
	code: str, uom: str, price_list: str | None, today: date, party: tuple[str, str] | None
) -> tuple[float, str | None] | None:
	"""The price ERPNext's own pricing would fill in on the form, and the party it is for when it is
	the party's own price. Read the way ERPNext reads it for a person filling in the form."""
	if not price_list:
		return None
	from erpnext.stock.get_item_details import get_item_price

	context: dict[str, Any] = {"price_list": price_list, "uom": uom, "transaction_date": today}
	if party:
		context[party[0]] = party[1]
		rows = get_item_price(context, code, limit=None)
		own = [row for row in rows if row.get(party[0]) == party[1] and row.get("uom") == uom]
		if own:
			return float(own[0]["price_list_rate"]), party[1]
	rows = get_item_price(context, code, ignore_party=True, limit=None)
	general = [row for row in rows if not row.get("supplier") and not row.get("customer")]
	if general:
		return float(general[0]["price_list_rate"]), None
	return None


def recent_orders(code: str, supplier: str | None) -> list[domain.OrderPrice] | None:
	"""Recent submitted purchase orders for an item (from one supplier, when given), newest first;
	None when the user cannot read purchase orders, so nothing is concluded from their absence."""
	from foreman.tools.purchasing import order_lines

	if not frappe.has_permission("Purchase Order", "read"):
		return None
	return domain.order_prices(order_lines(code, supplier, RECENT_ORDERS), RECENT_ORDERS)


def reorder_check(item: dict[str, Any], adding: float, this: str) -> tuple[str | None, str | None]:
	"""For an item at or below its reorder level: a note when this document brings projected stock
	back above the level, else a warning. (None, None) when the item is above its level or there is
	no level to compare with."""
	if not item.get("reorder_warehouse") or item.get("reorder_level") in (None, 0):
		return None, None
	if not frappe.has_permission("Bin", "read"):
		return None, None
	rows = frappe.get_list(
		"Bin",
		filters={"item_code": item["name"], "warehouse": item["reorder_warehouse"]},
		fields=["actual_qty", "projected_qty"],
		limit=1,
	)
	if not rows:
		return None, None
	level = float(item["reorder_level"])
	projected = float(rows[0]["projected_qty"] or 0)
	if projected > level:
		return None, None
	unit = item["stock_uom"]
	after = projected + float(adding)
	if after > level:
		return None, (
			f"{item_label(item)} is below its reorder level. {this} brings projected stock from "
			f"{domain.show_qty(projected, unit)} to {domain.show_qty(after, unit)}, above the reorder level "
			f"of {domain.show_qty(level, unit)}."
		)
	return (
		f"{item_label(item)} is below its reorder level: {domain.show_qty(rows[0]['actual_qty'], unit)} on "
		f"hand, {domain.show_qty(projected, unit)} projected. {this} brings it only to "
		f"{domain.show_qty(after, unit)}, still below the level of {domain.show_qty(level, unit)}."
	), None


def default_tax_template(master: str, company: str) -> str | None:
	"""The company's default tax template, through ERPNext's own lookup (which checks the user may
	select it). Server-side `set_missing_values` does not apply it, so the builder sets it."""
	from erpnext.controllers.accounts_controller import get_default_taxes_and_charges

	found = get_default_taxes_and_charges(master, company=company) or {}
	return found.get("taxes_and_charges")


def find_warehouse(text: str) -> str:
	require("Warehouse")
	return find_record("Warehouse", text.strip())["name"]


def project_site_store(project: str) -> str | None:
	"""The warehouse a project's stock is sent to: where its latest submitted material transfer went.
	ERPNext has no project warehouse field, so the project's own transfers say where its store is.
	The caller checks the user may read stock entries."""
	rows = frappe.get_list(
		"Stock Entry",
		filters={"project": project, "docstatus": 1, "purpose": "Material Transfer"},
		fields=["items.t_warehouse as warehouse"],
		order_by="posting_date desc, creation desc",
		limit=10,
	)
	return next((row["warehouse"] for row in rows if row.get("warehouse")), None)


def work_order_sources(codes: list[str], company: str, project: str | None) -> dict[str, tuple[str, str]]:
	"""Per item, the first open work order that uses it and the warehouse it takes the item from.
	A named project's work orders only, when there is a project. Empty when work orders are unreadable."""
	if unreadable("Work Order") is not None:
		return {}
	filters: list[list[Any]] = [
		["Work Order", "docstatus", "=", 1],
		["Work Order", "status", "in", ["Not Started", "In Process"]],
		["Work Order", "company", "=", company],
		["Work Order Item", "item_code", "in", codes],
	]
	if project:
		filters.append(["Work Order", "project", "=", project])
	rows = frappe.get_list(
		"Work Order",
		filters=filters,
		fields=[
			"name",
			"source_warehouse",
			"required_items.item_code as item_code",
			"required_items.source_warehouse as item_warehouse",
		],
		order_by="planned_start_date asc, name asc",
		limit=len(codes) * 10,
	)
	found: dict[str, tuple[str, str]] = {}
	for row in rows:
		warehouse = row.get("item_warehouse") or row.get("source_warehouse")
		if row.get("item_code") in codes and warehouse:
			found.setdefault(row["item_code"], (row["name"], warehouse))
	return found


def bom_components(codes: list[str]) -> dict[str, str | None]:
	"""Per item that a default bill of materials uses, the source warehouse the bill gives it (None
	when it gives none). Empty when bills of materials are unreadable."""
	if not codes or unreadable("BOM") is not None:
		return {}
	rows = frappe.get_list(
		"BOM",
		filters=[
			["BOM", "docstatus", "=", 1],
			["BOM", "is_active", "=", 1],
			["BOM", "is_default", "=", 1],
			["BOM Item", "item_code", "in", codes],
		],
		fields=["items.item_code as item_code", "items.source_warehouse as warehouse"],
		limit=len(codes) * 10,
	)
	found: dict[str, str | None] = {}
	for row in rows:
		code = row.get("item_code")
		if code in codes and not found.get(code):
			found[code] = row.get("warehouse") or None
	return found


def purchase_packs(codes: list[str]) -> dict[str, tuple[float | None, str | None, float]]:
	"""Per item, how it is bought: (stock units in one purchase unit, the purchase unit, the minimum
	order quantity). The pack is None when the purchase unit is the stock unit or has no conversion."""
	rows = frappe.get_list(
		"Item",
		filters={"name": ["in", codes]},
		fields=[
			"name",
			"stock_uom",
			"purchase_uom",
			"min_order_qty",
			"uoms.uom as uom",
			"uoms.conversion_factor as factor",
		],
		limit=len(codes) * 8,
	)
	packs: dict[str, tuple[float | None, str | None, float]] = {}
	for row in rows:
		unit = row.get("purchase_uom")
		pack = None
		if unit and unit != row.get("stock_uom") and row.get("uom") == unit and row.get("factor"):
			pack = float(row["factor"])
		have = packs.get(row["name"])
		if have is None or (pack and not have[0]):
			packs[row["name"]] = (pack, unit if pack else None, float(row.get("min_order_qty") or 0))
	return packs


def lead_assumption(required_by: date, lead: int, today: date) -> str:
	when = domain.show_date(required_by, today)
	if lead > 1:
		return f"Required by {when}, from a {lead}-day lead time."
	if lead == 1:
		return f"Required by {when}, from a 1-day lead time."
	return f"Required by {when}, the next day, as no lead time is set."


def place_assumption(verb: str, places: list[str], how: str, count: int) -> str:
	"""Where the lines go and why: "Delivered to Consumables Store - TRS, the item's default
	warehouse." Lines going to different places are each shown on the docket."""
	unique = list(dict.fromkeys(places))
	if len(unique) == 1:
		return f"{verb} {unique[0]}, {how if count == 1 else how.replace("the item's", "each item's")}."
	return f"Each line {verb.lower()} {how.replace("the item's", "its item's")}, as shown on its line."


def build_purchase_order(tool_input: ProposePurchaseOrderInput, ctx: ToolContext) -> Draft:
	label = "purchase orders"
	require_create("Purchase Order", label)
	company, currency = ctx.user.company, ctx.user.currency
	today = site_today(ctx.now)
	assumptions: list[str] = []
	warnings: list[str] = []
	notes: list[str] = []
	with expected_failures(label):
		named = None
		if tool_input.supplier:
			require("Supplier")
			named = find_record("Supplier", tool_input.supplier.strip())["name"]
		items = resolve_items(
			[line.item for line in tool_input.lines],
			company,
			ItemHints(supplier=named, buying=True),
			assumptions,
		)
		if named:
			supplier = named
		else:
			usual = {item["default_supplier"] for item in items if item.get("default_supplier")}
			if len(usual) != 1:
				named = ", ".join(sorted(usual)) or "none"
				raise ToolError(
					f"The items have no single usual supplier (found: {named}). Ask the user which supplier "
					"to order from.",
					summary=_("Could not prepare a purchase order: which supplier?"),
				)
			supplier = usual.pop()
			assumptions.append(
				f"Supplier {supplier}, chosen as the usual supplier of "
				+ ("the item." if len({i["name"] for i in items}) == 1 else "these items.")
			)
		required_by = parse_date(tool_input.required_by, today, "the required-by date")
		if required_by is None:
			lead = max((item["lead_time_days"] for item in items), default=0)
			required_by = today + timedelta(days=max(lead, 1))
			assumptions.append(lead_assumption(required_by, lead, today))
		price_list = frappe.db.get_value(
			"Supplier", supplier, "default_price_list"
		) or frappe.db.get_single_value("Buying Settings", "buying_price_list")
		rows = []
		sources: list[RateSource | None] = []
		places = []
		for line, item in zip(tool_input.lines, items, strict=True):
			code, unit = item["name"], item["stock_uom"]
			if not item["is_purchase_item"]:
				raise ToolError(
					f"{item_label(item)} is not bought in, so it cannot go on a purchase order.",
					summary=_("Could not prepare a purchase order: {0} is not a purchase item").format(code),
				)
			history = recent_orders(code, supplier)
			if history is not None and not history:
				warnings.append(
					f"{supplier} has not supplied {code} before: there is no earlier order for it."
				)
			if line.rate is not None:
				source = RateSource("given", line.rate)
			else:
				listed = price_list_rate(code, unit, price_list, today, ("supplier", supplier))
				if listed and listed[1]:
					source = RateSource("party_price", listed[0], price_list, supplier)
				elif history:
					source = RateSource(
						"last_order",
						history[0].rate,
						party=supplier,
						order=history[0].order,
						order_date=history[0].date,
					)
				elif listed:
					source = RateSource("list_price", listed[0], price_list, supplier)
				else:
					raise ToolError(
						f"There is no price for {item_label(item)} from {supplier}: no price list rate and no "
						"earlier order. Ask the user for the rate.",
						summary=_("Could not prepare a purchase order: no price for {0}").format(code),
					)
			if history:
				difference = actions.rate_differs(source.rate, history[0].rate)
				if difference is not None:
					warnings.append(
						f"The rate for {code}, {domain.show_rate(source.rate, unit, currency)}, is "
						f"{abs(round(difference, 1))}% {'above' if difference > 0 else 'below'} the last order "
						f"from {supplier} at {domain.show_rate(history[0].rate, unit, currency)}."
					)
				if actions.quantity_unusual(line.quantity, [order.stock_qty for order in history]):
					largest = max(order.stock_qty for order in history)
					warnings.append(
						f"{domain.show_qty(line.quantity, unit)} of {code} is more than three times the "
						f"largest of the last {len(history)} orders ({domain.show_qty(largest, unit)})."
					)
			warning, note = reorder_check(item, line.quantity, "This order")
			warnings += [warning] if warning else []
			notes += [note] if note else []
			warehouse = item.get("default_warehouse") or item.get("reorder_warehouse")
			if item["is_stock_item"] and not warehouse:
				raise ToolError(
					f"{item_label(item)} has no default warehouse. Ask the user where it should be delivered.",
					summary=_("Could not prepare a purchase order: no warehouse for {0}").format(code),
				)
			if warehouse:
				places.append(warehouse)
			sources.append(source)
			rows.append(
				{
					**item_row(item, line.quantity),
					"rate": source.rate,
					"schedule_date": required_by.isoformat(),
					**({"warehouse": warehouse} if warehouse else {}),
				}
			)
		template = default_tax_template("Purchase Taxes and Charges Template", company)
	if places:
		assumptions.append(
			place_assumption("Delivered to", places, "the item's default warehouse", len(items))
		)
	if template:
		assumptions.append(f"GST from the company's default template, {template}.")
	values = {
		"doctype": "Purchase Order",
		"company": company,
		"supplier": supplier,
		"transaction_date": today.isoformat(),
		"schedule_date": required_by.isoformat(),
		"items": rows,
	}
	if template:
		values["taxes_and_charges"] = template
	return Draft(
		doctype="Purchase Order",
		values=values,
		title=_("Purchase order"),
		noun=_("purchase order"),
		primary_label=_("Create draft purchase order"),
		done_label=_("Draft purchase order created"),
		taxes="Purchase Taxes and Charges Template" if template else None,
		fields=[
			{
				"label": _("Supplier"),
				"value": {"doctype": "Supplier", "name": supplier, "title": supplier},
				"type": "doc",
			},
			{"label": _("Required by"), "value": required_by.isoformat(), "type": "date"},
		],
		assumptions=assumptions,
		warnings=warnings,
		notes=notes,
		quantities=[
			(item_label(item), line.quantity) for line, item in zip(tool_input.lines, items, strict=True)
		],
		lines="priced",
		rate_sources=sources,
		place_label=_("Deliver to"),
		date_words="the order date",
		default_cost_centres={
			i["name"]: i["buying_cost_center"] for i in items if i.get("buying_cost_center")
		},
		links=[
			("Supplier", supplier),
			*[("Item", i["name"]) for i in items],
			*[("Warehouse", w) for w in places],
		],
	)


def find_delivery_item() -> dict[str, Any] | None:
	rows = frappe.get_list(
		"Item",
		filters=[["disabled", "=", 0], ["is_sales_item", "=", 1], ["is_stock_item", "=", 0]],
		or_filters=[["item_name", "like", "%delivery%"], ["name", "like", "%delivery%"]],
		fields=["name"],
		limit=3,
	)
	return rows[0] if len(rows) == 1 else None


def build_quotation(tool_input: ProposeQuotationInput, ctx: ToolContext) -> Draft:
	label = "quotations"
	require_create("Quotation", label)
	company, currency = ctx.user.company, ctx.user.currency
	today = site_today(ctx.now)
	assumptions: list[str] = []
	warnings: list[str] = []
	notes: list[str] = []
	with expected_failures(label):
		require("Customer")
		customer = find_record("Customer", tool_input.customer.strip())["name"]
		texts = [line.item for line in tool_input.lines]
		rates = [line.rate for line in tool_input.lines]
		quantities = [line.quantity for line in tool_input.lines]
		items = resolve_items(texts, company, None, assumptions)
		if tool_input.delivery:
			delivery = find_delivery_item()
			if delivery is None:
				raise ToolError(
					"There is no single delivery item to add. Ask the user which item to quote for delivery.",
					summary=_("Could not prepare a quotation: no delivery item"),
				)
			if delivery["name"] not in [item["name"] for item in items]:
				items += resolve_items([delivery["name"]], company)
				rates.append(None)
				quantities.append(1)
				what = (
					frappe.utils.strip_html(items[-1]["description"] or "").strip() or items[-1]["item_name"]
				)
				assumptions.append(f"One delivery line, quantity 1: {sentence(what)}")
		price_list = frappe.db.get_value(
			"Customer", customer, "default_price_list"
		) or frappe.db.get_single_value("Selling Settings", "selling_price_list")
		rows = []
		sources: list[RateSource | None] = []
		for item, rate, quantity in zip(items, rates, quantities, strict=True):
			code, unit = item["name"], item["stock_uom"]
			if not item["is_sales_item"]:
				raise ToolError(
					f"{item_label(item)} is not a sales item, so it cannot be quoted.",
					summary=_("Could not prepare a quotation: {0} is not sold").format(code),
				)
			listed = price_list_rate(code, unit, price_list, today, ("customer", customer))
			if rate is None:
				if not listed:
					raise ToolError(
						f"{item_label(item)} has no price in the {price_list} price list. Ask the user for the rate.",
						summary=_("Could not prepare a quotation: no price for {0}").format(code),
					)
				source = RateSource(
					"party_price" if listed[1] else "list_price", listed[0], price_list, customer
				)
			else:
				source = RateSource("given", rate)
				if listed:
					difference = actions.rate_differs(rate, listed[0])
					if difference is not None:
						warnings.append(
							f"The rate for {code}, {domain.show_rate(rate, unit, currency)}, is "
							f"{abs(round(difference, 1))}% {'above' if difference > 0 else 'below'} the "
							f"{price_list} price of {domain.show_rate(listed[0], unit, currency)}."
						)
			sources.append(source)
			rows.append({**item_row(item, quantity), "rate": source.rate})
		template = default_tax_template("Sales Taxes and Charges Template", company)
	if tool_input.valid_days:
		assumptions.append(f"Valid for {domain.plural(tool_input.valid_days, 'day')} from today.")
	if template:
		assumptions.append(f"GST from the company's default template, {template}.")
	values: dict[str, Any] = {
		"doctype": "Quotation",
		"company": company,
		"quotation_to": "Customer",
		"party_name": customer,
		"order_type": "Sales",
		"transaction_date": today.isoformat(),
		"items": rows,
	}
	if tool_input.valid_days:
		values["valid_till"] = (today + timedelta(days=tool_input.valid_days)).isoformat()
	fields = [
		{
			"label": _("Customer"),
			"value": {"doctype": "Customer", "name": customer, "title": customer},
			"type": "doc",
		}
	]
	if tool_input.note:
		# Terms are a text editor field that Desk shows as HTML: the note goes in as text.
		values["terms"] = frappe.utils.escape_html(tool_input.note.strip())
		fields.append({"label": _("Note"), "value": tool_input.note.strip(), "type": "text"})
		notes.append("The note prints on the customer's copy of the quotation.")
	if template:
		values["taxes_and_charges"] = template
	return Draft(
		doctype="Quotation",
		values=values,
		title=_("Quotation"),
		noun=_("quotation"),
		primary_label=_("Create draft quotation"),
		done_label=_("Draft quotation created"),
		taxes="Sales Taxes and Charges Template" if template else None,
		fields=fields,
		assumptions=assumptions,
		warnings=warnings,
		notes=notes,
		quantities=[(item_label(item), quantity) for item, quantity in zip(items, quantities, strict=True)],
		lines="priced",
		rate_sources=sources,
		date_words="the quotation date",
		default_cost_centres={
			i["name"]: i["selling_cost_center"] for i in items if i.get("selling_cost_center")
		},
		links=[("Customer", customer), *[("Item", i["name"]) for i in items]],
	)


def build_material_request(tool_input: ProposeMaterialRequestInput, ctx: ToolContext) -> Draft:
	label = "material requests"
	require_create("Material Request", label)
	company = ctx.user.company
	today = site_today(ctx.now)
	transfer = tool_input.purpose == "transfer"
	assumptions: list[str] = []
	warnings: list[str] = []
	notes: list[str] = []
	with expected_failures(label):
		items = resolve_items(
			[line.item for line in tool_input.lines],
			company,
			ItemHints(buying=not transfer),
			assumptions,
		)
		target = find_warehouse(tool_input.warehouse) if tool_input.warehouse else None
		source = find_warehouse(tool_input.from_warehouse) if tool_input.from_warehouse else None
		if transfer and not source:
			raise ToolError(
				"A transfer needs the warehouse the items come from. Ask the user which warehouse.",
				summary=_("Could not prepare a material request: from which warehouse?"),
			)
		project = project_title = None
		site_store = None
		# Why the project's site store was not used, when it was looked for.
		no_store = None
		if tool_input.project:
			require("Project")
			found = find_record("Project", tool_input.project.strip(), ["project_name"])
			project, project_title = found["name"], found.get("project_name") or found["name"]
			if not target:
				if unreadable("Stock Entry") is None:
					site_store = project_site_store(project)
					no_store = (
						None if site_store else f"{project_title} has no stock transfers to a site store"
					)
				else:
					no_store = "Foreman cannot read stock entries to find the project's site store"
		required_by = parse_date(tool_input.required_by, today, "the required-by date")
		if required_by is None:
			lead = 1 if transfer else max((item["lead_time_days"] for item in items), default=0)
			required_by = today + timedelta(days=max(lead, 1))
			assumptions.append(
				f"Required by {domain.show_date(required_by, today)}, the next day."
				if transfer
				else lead_assumption(required_by, lead, today)
			)
		codes = [item["name"] for item in items]
		# Materials for workshop work: a shortage check's components go where their work order or
		# bill of materials takes them from, not to the project's site store.
		orders = work_order_sources(codes, company, project) if not target else {}
		components = bom_components(codes) if not target else {}
		packs = purchase_packs(codes) if not transfer else {}
		rows = []
		places = []
		placed: list[tuple[str, domain.Place]] = []
		quantities = []
		for line, item in zip(tool_input.lines, items, strict=True):
			if not item["is_stock_item"]:
				raise ToolError(
					f"{item_label(item)} is not a stock item, so it cannot go on a material request.",
					summary=_("Could not prepare a material request: {0} is not stocked").format(
						item["name"]
					),
				)
			code = item["name"]
			default = item.get("default_warehouse") or item.get("reorder_warehouse")
			place = domain.choose_place(
				target=target,
				work_order=orders.get(code),
				bom_source=components.get(code),
				site_store=(site_store, project_title) if site_store and project_title else None,
				default=default,
				in_bom=code in components,
			)
			if place is None:
				raise ToolError(
					f"{item_label(item)} has no default warehouse. Ask the user which warehouse it is for.",
					summary=_("Could not prepare a material request: no warehouse for {0}").format(code),
				)
			warehouse = place.warehouse
			places.append(warehouse)
			placed.append((code, place))
			quantity = line.quantity
			if code in packs:
				pack, pack_unit, minimum = packs[code]
				quantity = domain.round_up_to_pack(line.quantity, pack, minimum)
				if quantity != domain.qty(line.quantity):
					assumptions.append(
						domain.pack_assumption(
							code, line.quantity, quantity, item["stock_uom"], pack, pack_unit
						)
					)
			quantities.append(quantity)
			if not transfer:
				warning, note = reorder_check(item, quantity, "This request")
				warnings += [warning] if warning else []
				notes += [note] if note else []
			row = {
				**item_row(item, quantity),
				"schedule_date": required_by.isoformat(),
				"warehouse": warehouse,
			}
			if source:
				row["from_warehouse"] = source
			if project:
				row["project"] = project
			rows.append(row)
	for line in domain.place_assumptions(placed):
		if no_store and "the item's default warehouse" in line and "bill of materials" not in line:
			line = line.replace("the item's default warehouse", f"the item's default warehouse ({no_store})")
		assumptions.append(line)
	values: dict[str, Any] = {
		"doctype": "Material Request",
		"company": company,
		"material_request_type": "Material Transfer" if transfer else "Purchase",
		"transaction_date": today.isoformat(),
		"schedule_date": required_by.isoformat(),
		"items": rows,
	}
	if source:
		values["set_from_warehouse"] = source
	fields = [
		{"label": _("Purpose"), "value": _("Transfer") if transfer else _("Purchase"), "type": "text"},
		{"label": _("Required by"), "value": required_by.isoformat(), "type": "date"},
	]
	if source:
		fields.append({"label": _("From"), "value": source, "type": "text"})
	if project:
		fields.append(doc_field(_("Project"), "Project", project, project_title))
	return Draft(
		doctype="Material Request",
		values=values,
		title=_("Material request"),
		noun=_("material request"),
		primary_label=_("Create draft material request"),
		done_label=_("Draft material request created"),
		fields=fields,
		assumptions=assumptions,
		warnings=warnings,
		notes=notes,
		quantities=[(item_label(item), amount) for amount, item in zip(quantities, items, strict=True)],
		lines="stock",
		place_label=_("For"),
		date_words="the request date",
		default_cost_centres={
			i["name"]: i["buying_cost_center"] for i in items if i.get("buying_cost_center")
		},
		links=[
			*[("Item", i["name"]) for i in items],
			*[("Warehouse", w) for w in dict.fromkeys([*places, *([source] if source else [])])],
			*([("Project", project)] if project else []),
		],
	)


def find_user(text: str) -> tuple[str, str]:
	"""An enabled Desk user by email or part of their name. Colleagues' names are not ERP data the
	allowlist guards; assigning still checks the task's permissions as ERPNext does."""
	wanted = text.strip()
	rows = frappe.get_all(
		"User",
		filters={"enabled": 1, "user_type": "System User", "name": ["not in", ["Administrator", "Guest"]]},
		or_filters=[["name", "=", wanted], ["full_name", "like", f"%{wanted}%"], ["email", "=", wanted]],
		fields=["name", "full_name"],
		limit=4,
	)
	if len(rows) != 1:
		options = "; ".join(f"{row['full_name']} ({row['name']})" for row in rows) or "nobody"
		raise ToolError(
			f"Found {options} for {wanted!r}. Ask the user who to assign it to.",
			summary=_("Could not find one person called {0}").format(wanted),
		)
	return rows[0]["name"], rows[0]["full_name"] or rows[0]["name"]


def build_task(tool_input: AddTaskInput, ctx: ToolContext) -> Draft:
	label = "tasks"
	require_create("Task", label)
	today = site_today(ctx.now)
	notes: list[str] = []
	with expected_failures(label):
		require("Project")
		project = find_record("Project", tool_input.project.strip())
		due = parse_date(tool_input.due_date, today, "the due date")
		after: dict[str, Any] = {}
		fields = [
			{
				"label": _("Project"),
				"value": {
					"doctype": "Project",
					"name": project["name"],
					"title": project.get("project_name"),
				},
				"type": "doc",
			},
			{"label": _("Subject"), "value": tool_input.subject.strip(), "type": "text"},
		]
		if due:
			fields.append({"label": _("Due"), "value": due.isoformat(), "type": "date"})
		if tool_input.assignee:
			user, name = find_user(tool_input.assignee)
			if not frappe.has_permission("Task", "read", user=user):
				raise ToolError(
					f"{name} cannot read tasks in ERPNext, so the task cannot be assigned to them.",
					summary=_("Could not assign the task to {0}").format(name),
				)
			after["assign_to"] = user
			fields.append({"label": _("Assigned to"), "value": name, "type": "text"})
			notes.append(f"{name} will be notified of the assignment.")
	values: dict[str, Any] = {
		"doctype": "Task",
		"subject": tool_input.subject.strip(),
		"project": project["name"],
		"status": "Open",
	}
	if due:
		values["exp_end_date"] = due.isoformat()
	return Draft(
		doctype="Task",
		values=values,
		title=_("Task"),
		noun=_("task"),
		primary_label=_("Create task"),
		done_label=_("Task created"),
		after=after,
		fields=fields,
		notes=notes,
		links=[("Project", project["name"])],
	)


def build_comment(tool_input: AddCommentInput, ctx: ToolContext) -> Draft:
	"""A comment is added the way Desk adds one: anyone who may read a record may comment on it
	(`frappe.desk.form.utils.add_comment`), so the permission checked is read on that record."""
	with expected_failures(tool_input.doctype):
		doctype = resolve_doctype(tool_input.doctype)
		if not frappe.has_permission(doctype, "read"):
			raise ToolError(
				f"The user does not have permission to read {doctype} in ERPNext, so they cannot comment on "
				"it. Tell them so.",
				summary=_("Could not prepare a comment: no permission"),
				refusal=PERMISSION,
			)
		require_writable("Comment", "comments")
		record = find_record(doctype, tool_input.name.strip())
		if not frappe.has_permission(doctype, "read", doc=record["name"]):
			raise no_access(doctype, record["name"], "comment")
	title = title_field(doctype)
	text = tool_input.text.strip()
	return Draft(
		doctype="Comment",
		values={"reference_doctype": doctype, "reference_name": record["name"], "content": text},
		title=_("Comment"),
		noun=_("comment"),
		primary_label=_("Add comment"),
		done_label=_("Comment added"),
		after={"comment": True},
		fields=[
			{
				"label": _("On"),
				"value": {
					"doctype": doctype,
					"name": record["name"],
					"title": record.get(title) if title else None,
				},
				"type": "doc",
			},
			{"label": _("Comment"), "value": text, "type": "text"},
		],
		notes=[_("Everyone who can open the record will see the comment.")],
		links=[(doctype, record["name"])],
	)


BUILDERS: dict[str, Callable[[Any, ToolContext], Draft]] = {
	"propose_purchase_order": build_purchase_order,
	"propose_quotation": build_quotation,
	"propose_material_request": build_material_request,
	"add_task": build_task,
	"add_comment": build_comment,
}


def write(draft: Draft, *, preview: bool) -> Any:
	"""Insert the document as the user. In a preview it gets a throwaway name, so no naming series
	is touched; the caller rolls it back."""
	if draft.after.get("comment"):
		from frappe.desk.form.utils import add_comment

		values = draft.values
		# Desk's own way to comment: it checks the user may read the record, then inserts the comment.
		return add_comment(
			values["reference_doctype"],
			values["reference_name"],
			frappe.utils.escape_html(values["content"]).replace("\n", "<br>"),
			frappe.session.user,
			frappe.utils.get_fullname(frappe.session.user),
		)
	doc = frappe.get_doc(copy.deepcopy(draft.values))
	if draft.taxes:
		doc.set("taxes", [])
		doc.append_taxes_from_master(draft.taxes)
	if preview:
		doc.insert(set_name=f"foreman-preview-{frappe.generate_hash(length=10)}")
	else:
		doc.insert()
	if user := draft.after.get("assign_to"):
		from frappe.desk.form.assign_to import add as assign

		assign(
			{
				"assign_to": [user],
				"doctype": doc.doctype,
				"name": doc.name,
				"description": frappe.utils.escape_html(doc.subject),
			}
		)
	return doc


DIGEST_HEADER = (
	"supplier",
	"party_name",
	"transaction_date",
	"schedule_date",
	"valid_till",
	"material_request_type",
	"currency",
	"conversion_rate",
	"payment_terms_template",
	"project",
	"cost_center",
	"set_warehouse",
	"set_from_warehouse",
	"taxes_and_charges",
)
DIGEST_LINE = (
	"item_code",
	"item_name",
	"description",
	"qty",
	"uom",
	"rate",
	"amount",
	"warehouse",
	"from_warehouse",
	"schedule_date",
	"cost_center",
	"project",
)


def _plain(value: Any) -> Any:
	if isinstance(value, bool) or value is None:
		return value
	if isinstance(value, int | float):
		return float(value)
	return str(value)


def digest(doc: Any) -> dict[str, Any]:
	"""What the user saw of the validated document, and what ERPNext filled in around it (exchange
	rate, payment terms, cost centres). Signing off compares the written document with this, so
	nothing different from the docket is ever saved."""
	if doc.doctype == "Comment":
		return {"reference": [doc.reference_doctype, doc.reference_name], "content": doc.content}
	out: dict[str, Any] = {}
	for fieldname in DIGEST_HEADER:
		if doc.meta.has_field(fieldname) and doc.get(fieldname) not in (None, ""):
			out[fieldname] = _plain(doc.get(fieldname))
	if doc.doctype == "Task":
		for fieldname in ("subject", "exp_end_date", "status"):
			if doc.get(fieldname):
				out[fieldname] = str(doc.get(fieldname))
	if doc.meta.has_field("items"):
		out["items"] = [
			{key: _plain(row.get(key)) for key in DIGEST_LINE if row.meta.has_field(key)} for row in doc.items
		]
	if doc.meta.has_field("grand_total"):
		out["totals"] = {
			"net_total": float(doc.net_total or 0),
			"taxes": float(doc.total_taxes_and_charges or 0),
			"grand_total": float(doc.grand_total or 0),
		}
		out["tax_rows"] = [[row.description, float(row.tax_amount or 0)] for row in doc.get("taxes") or []]
	return out


def dry_run(draft: Draft) -> Any:
	"""Build and validate the document with ERPNext, then undo every trace of it."""
	effects = capture_pending_side_effects()
	frappe.db.savepoint(DRY_RUN_SAVEPOINT)
	try:
		return write(draft, preview=True)
	finally:
		frappe.db.rollback(save_point=DRY_RUN_SAVEPOINT)
		discard_side_effects_since(effects)


def applied_rules(row: Any) -> list[str]:
	if not row.get("pricing_rules"):
		return []
	from erpnext.accounts.doctype.pricing_rule.utils import get_applied_pricing_rules

	named = []
	for rule in get_applied_pricing_rules(row.pricing_rules):
		if not rule:
			continue
		title = frappe.db.get_value("Pricing Rule", rule, "title")
		named.append(f"{rule} ({title})" if title and title != rule else rule)
	return named


def rate_assumption(source: RateSource, row: Any, currency: str, today: date) -> str:
	"""Where a line's rate came from, said from the rate ERPNext settled on, so it can never
	disagree with the docket. A pricing rule that changed it is named."""
	unit = row.get("uom")
	code = row.item_code
	final = float(row.rate or 0)

	def money(value: float) -> str:
		return domain.show_rate(value, unit, currency)

	match source.kind:
		case "given":
			where = "as asked"
		case "party_price":
			where = f"from {source.party}'s price in the {source.price_list} price list"
		case "list_price" if source.party:
			where = f"from the {source.price_list} price list, not a price of {source.party}'s own"
		case "list_price":
			where = f"from the {source.price_list} price list"
		case _:
			where = (
				f"the price on the last order from {source.party} ({source.order}, "
				f"{domain.show_date(source.order_date, today)})"
			)
	rules = applied_rules(row)
	if abs(final - source.rate) <= actions.TOLERANCE:
		text = f"Rate {money(final)} for {code} {where}."
		if rules:
			text += f" Pricing rule {', '.join(rules)} applies without changing it."
		return text
	if row.get("discount_percentage"):
		how = f"less {domain.rounded(row.discount_percentage, 2)}%"
	elif row.get("discount_amount"):
		how = f"less {money(row.discount_amount)}"
	else:
		how = "changed"
	by = f"under pricing rule {', '.join(rules)}" if rules else "by ERPNext's pricing"
	return f"Rate {money(final)} for {code}: {money(source.rate)} {where}, {how} {by}."


def cost_centre_assumption(draft: Draft, rows: list[Any]) -> str | None:
	centres = list(dict.fromkeys(row.cost_center for row in rows if row.get("cost_center")))
	if not centres:
		return None
	from_items = all(
		draft.default_cost_centres.get(row.item_code) == row.cost_center
		for row in rows
		if row.get("cost_center")
	)
	source = "from the item defaults" if from_items else "the company's default"
	return f"Cost centre {', '.join(centres)}, {source}."


def doc_field(label: str, doctype: str, name: str, title: str | None = None) -> dict[str, Any]:
	return {
		"label": label,
		"value": {"doctype": doctype, "name": name, "title": title or name},
		"type": "doc",
	}


def preview(draft: Draft, doc: Any, saved_hash: str, today: date) -> dict[str, Any]:
	"""The docket, in the shape of docs/contracts.md section 4.1, from the document as ERPNext
	validated it. Every figure, place and assumption is read back from the document."""
	currency = doc.get("currency") or ""
	fields = list(draft.fields)
	labels = {f["label"] for f in fields}
	rows = list(doc.items) if doc.meta.has_field("items") else []
	assumptions = list(draft.assumptions)
	if doc.doctype == "Quotation" and doc.get("valid_till"):
		fields.append({"label": _("Valid until"), "value": str(doc.valid_till), "type": "date"})
	# Where the lines go, on documents where that is part of what is asked (not a quotation).
	places = (
		list(dict.fromkeys(row.get("warehouse") for row in rows if row.get("warehouse")))
		if draft.place_label
		else []
	)
	if len(places) == 1 and draft.place_label:
		fields.append({"label": draft.place_label, "value": places[0], "type": "text"})
	centres = list(dict.fromkeys(row.get("cost_center") for row in rows if row.get("cost_center")))
	if centres:
		fields.append({"label": _("Cost centre"), "value": ", ".join(centres), "type": "text"})
	projects = list(dict.fromkeys(p for p in [doc.get("project"), *[r.get("project") for r in rows]] if p))
	if projects and _("Project") not in labels and doc.doctype != "Task":
		fields.append(doc_field(_("Project"), "Project", projects[0]))
	data: dict[str, Any] = {
		"kind": "create",
		"doctype": draft.doctype,
		"title": draft.title,
		"noun": draft.noun,
		"fields": fields,
		"items": None,
		"totals": [],
		"currency": currency if draft.lines == "priced" else None,
		"notice": None,
		"notes": list(dict.fromkeys(draft.notes)),
		"primary_label": draft.primary_label,
		"done_label": draft.done_label,
		"warnings": list(dict.fromkeys(draft.warnings)),
		"payload_hash": saved_hash,
	}
	if draft.lines:
		# A warehouse per line only when the lines go to different places.
		per_line = len(places) > 1
		item_column = {"key": "item", "label": _("Item"), "type": "text", "sub_key": "code"}
		if per_line:
			item_column["place_key"] = "place"
		columns = [item_column, {"key": "qty", "label": _("Qty"), "type": "number", "unit_key": "unit"}]
		if draft.lines == "priced":
			columns += [
				{"key": "rate", "label": _("Rate"), "type": "currency"},
				{"key": "amount", "label": _("Amount"), "type": "currency"},
			]
		data["items"] = {
			"columns": columns,
			"rows": [
				{
					"item": row.item_name or row.item_code,
					"code": row.item_code,
					"qty": float(row.qty or 0),
					# A count reads "2,000 ea" on a docket, as it would on a printed order.
					"unit": domain.unit_word(row.uom)
					or ("ea" if row.uom in ("Nos", "Unit") else row.uom or ""),
					**(
						{"rate": float(row.rate or 0), "amount": float(row.amount or 0)}
						if draft.lines == "priced"
						else {}
					),
					**(
						{"place": f"{draft.place_label} {row.warehouse}"}
						if per_line and row.get("warehouse")
						else {}
					),
				}
				for row in rows
			],
		}
	if draft.lines == "priced":
		rate_lines = [
			rate_assumption(source, row, currency, today)
			for source, row in zip(draft.rate_sources, rows, strict=False)
			if source is not None
		]
		# Rates go after who and when, before where and tax.
		split = next(
			(i for i, line in enumerate(assumptions) if line.startswith(("Delivered", "GST", "Valid"))),
			len(assumptions),
		)
		assumptions = [*assumptions[:split], *rate_lines, *assumptions[split:]]
		totals = [{"label": _("Subtotal"), "value": float(doc.net_total or 0), "type": "currency"}]
		for tax in doc.get("taxes") or []:
			totals.append(
				{
					"label": tax.description or tax.account_head,
					"value": float(tax.tax_amount or 0),
					"type": "currency",
				}
			)
		totals.append(
			{"label": _("Total"), "value": float(doc.grand_total or 0), "type": "currency", "emphasis": True}
		)
		data["totals"] = totals
	if cost := cost_centre_assumption(draft, rows):
		assumptions.append(cost)
	data["assumptions"] = list(dict.fromkeys(assumptions))
	return data


def model_summary(draft: Draft, doc: Any, currency: str) -> list[str]:
	lines = len(doc.items) if doc.meta.has_field("items") else 0
	text = f"{draft.title} ready for sign-off"
	party = doc.get("supplier") or doc.get("party_name")
	if party:
		text += f" for {party}"
	if lines:
		text += f": {domain.plural(lines, 'line')}"
	if doc.meta.has_field("grand_total"):
		text += f", total {domain.show_money(doc.grand_total, currency)} including tax"
	return [text + "."]


def access_problem(draft: Draft) -> tuple[str, str] | None:
	"""The first record on the document the user cannot reach, after ERPNext refused it."""
	for doctype, name in draft.links:
		if not (
			frappe.has_permission(doctype, "select", doc=name)
			or frappe.has_permission(doctype, "read", doc=name)
		):
			return doctype, name
	return None


def supersede_pending(session: str, turn: str | None = None) -> None:
	"""Mark a conversation's pending proposals (or one turn's) replaced, each under its row lock and
	only if still pending, and tell the panel. A newer proposal, or a retry of the answer, replaces
	them."""
	filters = {"session": session, "status": actions.PENDING, **({"turn": turn} if turn else {})}
	for name in frappe.get_all(ACTION, filters=filters, pluck="name"):
		row = frappe.db.get_value(
			ACTION, name, ["name", "status", "session", "turn", "user"], as_dict=True, for_update=True
		)
		if not row or row.status != actions.PENDING:
			continue
		with store_writes():
			frappe.db.set_value(ACTION, name, "status", actions.SUPERSEDED)
		frappe.publish_realtime(
			EVENT_NAME,
			action_updated(row.session, row.turn, action_dict(frappe.get_doc(ACTION, name))),
			user=row.user,
			after_commit=True,
		)


def propose(name: str, tool_input: BaseModel, ctx: ToolContext) -> ToolResult:
	"""Build, check and dry-run a document, then store the pending action. Writes only the action."""
	draft = BUILDERS[name](tool_input, ctx)
	check_limits(ctx)
	check_caps(draft)
	try:
		doc = dry_run(draft)
	except frappe.PermissionError as error:
		frappe.clear_messages()
		if found := access_problem(draft):
			raise no_access(found[0], found[1], draft.noun) from error
		raise no_create_permission(draft.noun) from error
	except frappe.ValidationError as error:
		frappe.clear_messages()
		message = sentence(frappe.utils.strip_html(str(error))) or "ERPNext rejected the document."
		raise ToolError(
			f"ERPNext rejected the {draft.noun}: {message} Tell the user, and ask how to change it.",
			summary=_("ERPNext rejected the {0}").format(draft.noun),
		) from error
	caps = config().caps
	currency = ctx.user.currency
	if doc.meta.has_field("grand_total"):
		total = float(doc.base_grand_total or doc.grand_total or 0)
		if problem := actions.value_problem(
			total, domain.show_money(total, currency), domain.show_money(caps.max_value, currency), caps
		):
			raise ToolError(
				problem, summary=_("Could not prepare {0}: over Foreman's limits").format(draft.noun)
			)
	saved = draft.saved()
	saved_hash = actions.payload_hash(saved)
	docket = preview(draft, doc, saved_hash, site_today(ctx.now))
	payload = {"tool": name, "input": tool_input.model_dump(mode="json"), **saved, "check": digest(doc)}
	supersede_pending(ctx.session_id)
	with store_writes():
		action = frappe.get_doc(
			{
				"doctype": ACTION,
				"session": ctx.session_id,
				"turn": ctx.turn_id,
				"call_id": ctx.call_id,
				"user": ctx.user.user,
				"tool_name": name,
				"kind": "Create",
				"reference_doctype": draft.doctype,
				"status": actions.PENDING,
				"expires_at": to_db(actions.expiry(ctx.now, config().action_expiry_minutes)),
				"payload": dumps(payload),
				"payload_hash": saved_hash,
				"preview": dumps(docket),
			}
		).insert(ignore_permissions=True)
	refs = tuple(
		DocRef(
			doctype=field_["value"]["doctype"],
			name=field_["value"]["name"],
			title=field_["value"].get("title"),
			status=None,
			indicator=None,
		)
		for field_ in draft.fields
		if field_["type"] == "doc"
	)
	return ToolResult(
		content=actions.model_content(
			action_id=action.name,
			title=draft.title,
			summary=model_summary(draft, doc, currency),
			assumptions=docket["assumptions"],
			warnings=docket["warnings"],
		),
		summary=_("Prepared a {0} for your sign-off").format(draft.noun),
		refs=refs,
		action_id=action.name,
	)


def propose_purchase_order(tool_input: ProposePurchaseOrderInput, ctx: ToolContext) -> ToolResult:
	return propose("propose_purchase_order", tool_input, ctx)


def propose_quotation(tool_input: ProposeQuotationInput, ctx: ToolContext) -> ToolResult:
	return propose("propose_quotation", tool_input, ctx)


def propose_material_request(tool_input: ProposeMaterialRequestInput, ctx: ToolContext) -> ToolResult:
	return propose("propose_material_request", tool_input, ctx)


def add_task(tool_input: AddTaskInput, ctx: ToolContext) -> ToolResult:
	return propose("add_task", tool_input, ctx)


def add_comment(tool_input: AddCommentInput, ctx: ToolContext) -> ToolResult:
	return propose("add_comment", tool_input, ctx)


def stale_message(changes: list[str]) -> str:
	if not changes:
		return _(
			"Prices or defaults have changed since this proposal. Nothing was created. Ask Foreman for a "
			"fresh proposal."
		)
	detail = "; ".join(changes)
	return _(
		"Prices or defaults have changed since this proposal: {0}. Nothing was created. Ask Foreman for "
		"a fresh proposal."
	).format(detail[:1].upper() + detail[1:])


def execute(row: Any, ctx: ToolContext, registry: Any) -> Any:
	"""Write the document an action proposed, as the user, after checking it is still the one they
	saw. Raises `Changed`, `Denied` or `Rejected`; the caller holds the action's row lock and owns
	the transaction."""
	from foreman.codec import loads

	payload = loads(row.payload, {}) or {}
	saved = {key: payload.get(key) for key in ("doctype", "values", "taxes", "after")}
	if actions.payload_hash(saved) != row.payload_hash:
		raise Changed(_("The stored proposal does not match what you were shown, so nothing was created."))
	spec = registry.get(row.tool_name)
	builder = BUILDERS[row.tool_name]
	try:
		tool_input = spec.input_model.model_validate(payload.get("input") or {})
		draft = builder(tool_input, ctx)
	except ToolError as error:
		frappe.clear_messages()
		if isinstance(error, AccessError) or "does not have permission" in error.message:
			raise Denied(
				_("{0} Nothing was created.").format(sentence(error.summary or error.message))
			) from error
		raise Rejected(error.message) from error
	if actions.payload_hash(draft.saved()) != row.payload_hash:
		currency = ctx.user.currency
		today = site_today(ctx.now)
		raise Changed(
			stale_message(
				actions.value_changes(
					saved.get("values") or {},
					draft.values,
					date_words=draft.date_words,
					money=lambda value: domain.show_money(value, currency),
					day=lambda value: domain.show_date(value, today),
				)
			)
		)
	effects = capture_pending_side_effects()
	frappe.db.savepoint(WRITE_SAVEPOINT)
	try:
		doc = write(draft, preview=False)
		if not actions.same_figures(payload.get("check"), digest(doc)):
			raise Changed(
				_(
					"ERPNext now works this document out differently from the proposal, so nothing was "
					"created. Ask Foreman for a fresh proposal."
				)
			)
	except Changed:
		frappe.db.rollback(save_point=WRITE_SAVEPOINT)
		discard_side_effects_since(effects)
		raise
	except frappe.PermissionError as error:
		frappe.db.rollback(save_point=WRITE_SAVEPOINT)
		discard_side_effects_since(effects)
		frappe.clear_messages()
		if found := access_problem(draft):
			raise Denied(
				_("You don't have access to {0}, so nothing was created.").format(found[1])
			) from error
		raise Denied(
			_("You don't have permission to create this {0} in ERPNext, so nothing was created.").format(
				draft.noun
			)
		) from error
	except frappe.ValidationError as error:
		frappe.db.rollback(save_point=WRITE_SAVEPOINT)
		discard_side_effects_since(effects)
		frappe.clear_messages()
		raise Rejected(
			sentence(frappe.utils.strip_html(str(error))) or _("ERPNext rejected the document.")
		) from error
	frappe.db.release_savepoint(WRITE_SAVEPOINT)
	return doc
