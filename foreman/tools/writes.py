"""Write tools: a proposal for sign-off, and the write itself once a person signs it off.

A write tool never writes (docs/contracts.md section 1.2, rule 6). It checks the user may create the
record type, resolves what the model named, works out every default in code (price, warehouse, date,
GST, cost centre), then builds the document and runs ERPNext's own validation on it inside a
savepoint that is always rolled back. What ERPNext made of it (lines, totals, taxes) becomes the
docket; the pending Foreman Action keeps the tool input, the exact values that will be saved and
their hash.

Signing off (`foreman.api.confirm_action`) runs the same builder again against current data. If
anything the user saw would come out differently (a price moved, a default changed, the stored
payload was altered), nothing is written and the action fails as `changed`. Otherwise the draft is
inserted as the user, with their own permissions, and checked once more against the docket.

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
from foreman.agent.tooling import DocRef, ToolContext, ToolError, ToolResult
from foreman.codec import dumps
from foreman.store import ACTION
from foreman.times import to_db
from foreman.tools import domain
from foreman.tools.base import (
	config,
	expected_failures,
	find_record,
	one_item,
	require,
	resolve_doctype,
	site_today,
	title_field,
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
	"""ERPNext refused the document, or the user may no longer write it."""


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
	# Steps after the insert: {"assign_to": user} for a task, {"comment": {...}} for a comment.
	after: dict[str, Any] = field(default_factory=dict)
	fields: list[dict[str, Any]] = field(default_factory=list)
	assumptions: list[str] = field(default_factory=list)
	warnings: list[str] = field(default_factory=list)
	quantities: list[tuple[str, float]] = field(default_factory=list)
	# "priced" (item, qty, rate, amount), "stock" (item, qty, warehouse) or None.
	lines: str | None = None
	# Labels of each line by item code, for the docket and the model.
	labels: dict[str, str] = field(default_factory=dict)

	def saved(self) -> dict[str, Any]:
		"""Exactly what will be written; its hash is what the user signs off."""
		return {"doctype": self.doctype, "values": self.values, "taxes": self.taxes, "after": self.after}


# ---------------------------------------------------------------------------------------------
# Checks every write tool makes first


def no_create_permission(label: str) -> ToolError:
	return ToolError(
		f"The user does not have permission to create {label} in ERPNext. Tell them so, and that an "
		"administrator can grant access if they need it. Do not try to create it another way.",
		summary=_("No permission to create {0}").format(_(label)),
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


# ---------------------------------------------------------------------------------------------
# Shared lookups


def item_details(codes: list[str], company: str) -> dict[str, dict[str, Any]]:
	"""Per item: name, unit, lead time and the company's defaults (warehouse, supplier), and its first
	reorder rule."""
	rows = frappe.get_list(
		"Item",
		filters={"name": ["in", codes]},
		fields=[
			"name",
			"item_name",
			"stock_uom",
			"lead_time_days",
			"is_stock_item",
			"is_purchase_item",
			"is_sales_item",
			"item_defaults.company as company",
			"item_defaults.default_warehouse as default_warehouse",
			"item_defaults.default_supplier as default_supplier",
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
				"stock_uom": row["stock_uom"],
				"lead_time_days": int(row.get("lead_time_days") or 0),
				"is_stock_item": bool(row.get("is_stock_item")),
				"is_purchase_item": bool(row.get("is_purchase_item")),
				"is_sales_item": bool(row.get("is_sales_item")),
				"default_warehouse": None,
				"default_supplier": None,
				"reorder_warehouse": None,
				"reorder_level": None,
			},
		)
		if row.get("company") == company:
			entry["default_warehouse"] = entry["default_warehouse"] or row.get("default_warehouse")
			entry["default_supplier"] = entry["default_supplier"] or row.get("default_supplier")
		if row.get("reorder_warehouse") and not entry["reorder_warehouse"]:
			entry["reorder_warehouse"] = row["reorder_warehouse"]
			entry["reorder_level"] = row.get("reorder_level")
	return details


def resolve_items(texts: list[str], company: str) -> list[dict[str, Any]]:
	require("Item")
	codes = [one_item(text.strip())["name"] for text in texts]
	details = item_details(list(dict.fromkeys(codes)), company)
	return [details[code] for code in codes]


def item_label(item: dict[str, Any]) -> str:
	return f"{item['item_name']} ({item['name']})"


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


def recent_orders(code: str, supplier: str | None) -> list[domain.OrderPrice]:
	"""Recent submitted purchase orders for an item (from one supplier, when given), newest first."""
	from foreman.tools.purchasing import order_lines

	if not frappe.has_permission("Purchase Order", "read"):
		return []
	return domain.order_prices(order_lines(code, supplier, RECENT_ORDERS), RECENT_ORDERS)


def below_reorder(item: dict[str, Any]) -> str | None:
	"""A warning when the item's projected stock is at or below its reorder level."""
	if not item.get("reorder_warehouse") or item.get("reorder_level") in (None, 0):
		return None
	if not frappe.has_permission("Bin", "read"):
		return None
	rows = frappe.get_list(
		"Bin",
		filters={"item_code": item["name"], "warehouse": item["reorder_warehouse"]},
		fields=["actual_qty", "projected_qty"],
		limit=1,
	)
	if not rows:
		return None
	level = float(item["reorder_level"])
	projected = float(rows[0]["projected_qty"] or 0)
	if projected > level:
		return None
	return (
		f"{item_label(item)} is below its reorder level: {domain.show_qty(rows[0]['actual_qty'], item['stock_uom'])}"
		f" on hand, {domain.show_qty(projected, item['stock_uom'])} projected, against a level of "
		f"{domain.show_qty(level, item['stock_uom'])}."
	)


def default_tax_template(master: str, company: str) -> str | None:
	"""The company's default tax template, through ERPNext's own lookup (which checks the user may
	select it). Server-side `set_missing_values` does not apply it, so the builder sets it."""
	from erpnext.controllers.accounts_controller import get_default_taxes_and_charges

	found = get_default_taxes_and_charges(master, company=company) or {}
	return found.get("taxes_and_charges")


def warehouse_for(item: dict[str, Any], chosen: str | None) -> tuple[str | None, str | None]:
	"""The warehouse a line goes to, and how it was chosen."""
	if chosen:
		return chosen, None
	if item.get("default_warehouse"):
		return item["default_warehouse"], "default"
	if item.get("reorder_warehouse"):
		return item["reorder_warehouse"], "reorder"
	return None, None


def find_warehouse(text: str) -> str:
	require("Warehouse")
	return find_record("Warehouse", text.strip())["name"]


# ---------------------------------------------------------------------------------------------
# Builders: the same code runs when the tool proposes and when the user signs off


def build_purchase_order(tool_input: ProposePurchaseOrderInput, ctx: ToolContext) -> Draft:
	label = "purchase orders"
	require_create("Purchase Order", label)
	company, currency = ctx.user.company, ctx.user.currency
	today = site_today(ctx.now)
	with expected_failures(label):
		items = resolve_items([line.item for line in tool_input.lines], company)
		assumptions: list[str] = []
		warnings: list[str] = []
		if tool_input.supplier:
			require("Supplier")
			supplier = find_record("Supplier", tool_input.supplier.strip())["name"]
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
			assumptions.append(f"Supplier {supplier}, the usual supplier for these items.")
		required_by = parse_date(tool_input.required_by, today, "the required-by date")
		if required_by is None:
			lead = max((item["lead_time_days"] for item in items), default=0)
			required_by = today + timedelta(days=max(lead, 1))
			assumptions.append(
				f"Required by {domain.show_date(required_by, today)}, "
				+ (f"the items' lead time of {domain.plural(lead, 'day')}." if lead else "the next day.")
			)
		price_list = frappe.db.get_value(
			"Supplier", supplier, "default_price_list"
		) or frappe.db.get_single_value("Buying Settings", "buying_price_list")
		rows = []
		warehouses = []
		for line, item in zip(tool_input.lines, items, strict=True):
			code, unit = item["name"], item["stock_uom"]
			if not item["is_purchase_item"]:
				raise ToolError(
					f"{item_label(item)} is not bought in, so it cannot go on a purchase order.",
					summary=_("Could not prepare a purchase order: {0} is not a purchase item").format(code),
				)
			history = recent_orders(code, supplier)
			rate = line.rate
			if rate is None:
				listed = price_list_rate(code, unit, price_list, today, ("supplier", supplier))
				if listed and listed[1]:
					rate = listed[0]
					assumptions.append(
						f"Rate {domain.show_rate(rate, unit, currency)} for {code} from {supplier}'s prices in "
						f"the {price_list} price list."
					)
				elif history:
					rate = history[0].rate
					assumptions.append(
						f"Rate {domain.show_rate(rate, unit, currency)} for {code}, the price on the last order "
						f"from {supplier} ({history[0].order}, {domain.show_date(history[0].date, today)})."
					)
				elif listed:
					rate = listed[0]
					assumptions.append(
						f"Rate {domain.show_rate(rate, unit, currency)} for {code} from the {price_list} "
						"price list."
					)
				else:
					raise ToolError(
						f"There is no price for {item_label(item)} from {supplier}: no price list rate and no "
						"earlier order. Ask the user for the rate.",
						summary=_("Could not prepare a purchase order: no price for {0}").format(code),
					)
			if history:
				difference = actions.rate_differs(rate, history[0].rate)
				if difference is not None:
					warnings.append(
						f"The rate for {code}, {domain.show_rate(rate, unit, currency)}, is "
						f"{abs(round(difference, 1))}% {'above' if difference > 0 else 'below'} the last order "
						f"from {supplier} at {domain.show_rate(history[0].rate, unit, currency)}."
					)
				if actions.quantity_unusual(line.quantity, [order.stock_qty for order in history]):
					largest = max(order.stock_qty for order in history)
					warnings.append(
						f"{domain.show_qty(line.quantity, unit)} of {code} is more than three times the "
						f"largest of the last {len(history)} orders ({domain.show_qty(largest, unit)})."
					)
			if note := below_reorder(item):
				warnings.append(note)
			warehouse = warehouse_for(item, None)[0]
			if item["is_stock_item"] and not warehouse:
				raise ToolError(
					f"{item_label(item)} has no default warehouse. Ask the user where it should be delivered.",
					summary=_("Could not prepare a purchase order: no warehouse for {0}").format(code),
				)
			if warehouse:
				warehouses.append(warehouse)
			rows.append(
				{
					"item_code": code,
					"qty": line.quantity,
					"uom": unit,
					"rate": rate,
					"schedule_date": required_by.isoformat(),
					**({"warehouse": warehouse} if warehouse else {}),
				}
			)
		template = default_tax_template("Purchase Taxes and Charges Template", company)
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
	shipping = list(dict.fromkeys(warehouses))
	if shipping:
		assumptions.append(
			f"Delivered to {', '.join(shipping)}, "
			+ ("the item's default warehouse." if len(items) == 1 else "each item's default warehouse.")
		)
	fields = [
		{
			"label": _("Supplier"),
			"value": {"doctype": "Supplier", "name": supplier, "title": supplier},
			"type": "doc",
		},
		{"label": _("Required by"), "value": required_by.isoformat(), "type": "date"},
	]
	if len(shipping) == 1:
		fields.append({"label": _("Deliver to"), "value": shipping[0], "type": "text"})
	return Draft(
		doctype="Purchase Order",
		values=values,
		title=_("Purchase order"),
		noun=_("purchase order"),
		primary_label=_("Create draft purchase order"),
		done_label=_("Draft purchase order created"),
		taxes="Purchase Taxes and Charges Template" if template else None,
		fields=fields,
		assumptions=assumptions,
		warnings=warnings,
		quantities=[
			(item_label(item), line.quantity) for line, item in zip(tool_input.lines, items, strict=True)
		],
		lines="priced",
		labels={item["name"]: item["item_name"] for item in items},
	)


def find_delivery_item() -> dict[str, Any] | None:
	rows = [
		row
		for row in frappe.get_list(
			"Item",
			filters=[["disabled", "=", 0], ["is_sales_item", "=", 1], ["is_stock_item", "=", 0]],
			or_filters=[["item_name", "like", "%delivery%"], ["name", "like", "%delivery%"]],
			fields=["name"],
			limit=3,
		)
	]
	return rows[0] if len(rows) == 1 else None


def build_quotation(tool_input: ProposeQuotationInput, ctx: ToolContext) -> Draft:
	label = "quotations"
	require_create("Quotation", label)
	company, currency = ctx.user.company, ctx.user.currency
	today = site_today(ctx.now)
	assumptions: list[str] = []
	warnings: list[str] = []
	with expected_failures(label):
		require("Customer")
		customer = find_record("Customer", tool_input.customer.strip())["name"]
		texts = [line.item for line in tool_input.lines]
		rates = [line.rate for line in tool_input.lines]
		quantities = [line.quantity for line in tool_input.lines]
		items = resolve_items(texts, company)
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
				assumptions.append(f"One delivery line, {items[-1]['item_name']}, quantity 1.")
		price_list = frappe.db.get_value(
			"Customer", customer, "default_price_list"
		) or frappe.db.get_single_value("Selling Settings", "selling_price_list")
		rows = []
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
				rate = listed[0]
				source = f"{customer}'s prices in the {price_list}" if listed[1] else f"the {price_list}"
				assumptions.append(
					f"Rate {domain.show_rate(rate, unit, currency)} for {code} from {source} price list."
				)
			elif listed:
				difference = actions.rate_differs(rate, listed[0])
				if difference is not None:
					warnings.append(
						f"The rate for {code}, {domain.show_rate(rate, unit, currency)}, is "
						f"{abs(round(difference, 1))}% {'above' if difference > 0 else 'below'} the "
						f"{price_list} price of {domain.show_rate(listed[0], unit, currency)}."
					)
			rows.append({"item_code": code, "qty": quantity, "uom": unit, "rate": rate})
		template = default_tax_template("Sales Taxes and Charges Template", company)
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
	if tool_input.note:
		# Terms are a text editor field that Desk shows as HTML: the note goes in as text.
		values["terms"] = frappe.utils.escape_html(tool_input.note.strip())
	if template:
		values["taxes_and_charges"] = template
	fields = [
		{
			"label": _("Customer"),
			"value": {"doctype": "Customer", "name": customer, "title": customer},
			"type": "doc",
		}
	]
	if tool_input.note:
		fields.append({"label": _("Note"), "value": tool_input.note.strip(), "type": "text"})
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
		quantities=[(item_label(item), quantity) for item, quantity in zip(items, quantities, strict=True)],
		lines="priced",
		labels={item["name"]: item["item_name"] for item in items},
	)


def build_material_request(tool_input: ProposeMaterialRequestInput, ctx: ToolContext) -> Draft:
	label = "material requests"
	require_create("Material Request", label)
	company = ctx.user.company
	today = site_today(ctx.now)
	transfer = tool_input.purpose == "transfer"
	assumptions: list[str] = []
	warnings: list[str] = []
	with expected_failures(label):
		items = resolve_items([line.item for line in tool_input.lines], company)
		target = find_warehouse(tool_input.warehouse) if tool_input.warehouse else None
		source = find_warehouse(tool_input.from_warehouse) if tool_input.from_warehouse else None
		if transfer and not source:
			raise ToolError(
				"A transfer needs the warehouse the items come from. Ask the user which warehouse.",
				summary=_("Could not prepare a material request: from which warehouse?"),
			)
		project = None
		if tool_input.project:
			require("Project")
			project = find_record("Project", tool_input.project.strip())["name"]
		required_by = parse_date(tool_input.required_by, today, "the required-by date")
		if required_by is None:
			lead = 1 if transfer else max((item["lead_time_days"] for item in items), default=0)
			required_by = today + timedelta(days=max(lead, 1))
			assumptions.append(
				f"Required by {domain.show_date(required_by, today)}, "
				+ (
					f"the items' lead time of {domain.plural(lead, 'day')}."
					if lead > 1 and not transfer
					else "the next day."
				)
			)
		rows = []
		defaulted = []
		for line, item in zip(tool_input.lines, items, strict=True):
			if not item["is_stock_item"]:
				raise ToolError(
					f"{item_label(item)} is not a stock item, so it cannot go on a material request.",
					summary=_("Could not prepare a material request: {0} is not stocked").format(
						item["name"]
					),
				)
			warehouse, how = warehouse_for(item, target)
			if not warehouse:
				raise ToolError(
					f"{item_label(item)} has no default warehouse. Ask the user which warehouse it is for.",
					summary=_("Could not prepare a material request: no warehouse for {0}").format(
						item["name"]
					),
				)
			if how:
				defaulted.append(warehouse)
			if not transfer and (note := below_reorder(item)):
				warnings.append(note)
			row = {
				"item_code": item["name"],
				"qty": line.quantity,
				"uom": item["stock_uom"],
				"schedule_date": required_by.isoformat(),
				"warehouse": warehouse,
			}
			if source:
				row["from_warehouse"] = source
			if project:
				row["project"] = project
			rows.append(row)
	if defaulted:
		assumptions.append(
			f"For {', '.join(dict.fromkeys(defaulted))}, "
			+ ("the item's default warehouse." if len(items) == 1 else "each item's default warehouse.")
		)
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
		title = frappe.db.get_value("Project", project, "project_name") or project
		fields.append(
			{
				"label": _("Project"),
				"value": {"doctype": "Project", "name": project, "title": title},
				"type": "doc",
			}
		)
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
		quantities=[
			(item_label(item), line.quantity) for line, item in zip(tool_input.lines, items, strict=True)
		],
		lines="stock",
		labels={item["name"]: item["item_name"] for item in items},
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
			)
		require_writable("Comment", "comments")
		record = find_record(doctype, tool_input.name.strip())
		if not frappe.has_permission(doctype, "read", doc=record["name"]):
			raise ToolError(
				f"The user does not have permission to read {doctype} {record['name']}.",
				summary=_("Could not prepare a comment: no permission"),
			)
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
	)


BUILDERS: dict[str, Callable[[Any, ToolContext], Draft]] = {
	"propose_purchase_order": build_purchase_order,
	"propose_quotation": build_quotation,
	"propose_material_request": build_material_request,
	"add_task": build_task,
	"add_comment": build_comment,
}


# ---------------------------------------------------------------------------------------------
# Writing, for the dry run and for real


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


def digest(doc: Any) -> dict[str, Any]:
	"""The figures of a written document that the user saw on the docket. Signing off compares the
	real document with this, so nothing different from the docket is ever saved."""
	if doc.doctype == "Comment":
		return {"reference": [doc.reference_doctype, doc.reference_name], "content": doc.content}
	out: dict[str, Any] = {}
	for fieldname in (
		"supplier",
		"party_name",
		"schedule_date",
		"valid_till",
		"material_request_type",
		"currency",
	):
		if doc.meta.has_field(fieldname) and doc.get(fieldname):
			out[fieldname] = str(doc.get(fieldname))
	for fieldname in ("subject", "project", "exp_end_date"):
		if doc.doctype == "Task" and doc.get(fieldname):
			out[fieldname] = str(doc.get(fieldname))
	if doc.meta.has_field("items"):
		out["items"] = [
			{
				"item_code": row.item_code,
				"qty": float(row.qty or 0),
				"uom": row.get("uom"),
				"rate": float(row.get("rate") or 0),
				"amount": float(row.get("amount") or 0),
				"warehouse": row.get("warehouse"),
				"from_warehouse": row.get("from_warehouse"),
				"schedule_date": str(row.get("schedule_date") or ""),
			}
			for row in doc.items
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


def short_unit(uom: str | None) -> str:
	return domain.unit_word(uom)


def preview(draft: Draft, doc: Any, saved_hash: str) -> dict[str, Any]:
	"""The docket, in the shape of docs/contracts.md section 4.1, from the document as ERPNext
	validated it. Every figure is ERPNext's, read back from the document."""
	data: dict[str, Any] = {
		"kind": "create",
		"doctype": draft.doctype,
		"title": draft.title,
		"noun": draft.noun,
		"fields": list(draft.fields),
		"items": None,
		"totals": [],
		"currency": doc.get("currency") if draft.lines == "priced" else None,
		"notice": None,
		"primary_label": draft.primary_label,
		"done_label": draft.done_label,
		"assumptions": list(draft.assumptions),
		"warnings": list(draft.warnings),
		"payload_hash": saved_hash,
	}
	if doc.doctype == "Quotation" and doc.get("valid_till"):
		data["fields"].append({"label": _("Valid until"), "value": str(doc.valid_till), "type": "date"})
	if draft.lines == "priced":
		data["items"] = {
			"columns": [
				{"key": "item", "label": _("Item"), "type": "text", "sub_key": "code"},
				{"key": "qty", "label": _("Qty"), "type": "number", "unit_key": "unit"},
				{"key": "rate", "label": _("Rate"), "type": "currency"},
				{"key": "amount", "label": _("Amount"), "type": "currency"},
			],
			"rows": [
				{
					"item": row.item_name or draft.labels.get(row.item_code) or row.item_code,
					"code": row.item_code,
					"qty": float(row.qty or 0),
					"unit": short_unit(row.uom),
					"rate": float(row.rate or 0),
					"amount": float(row.amount or 0),
				}
				for row in doc.items
			],
		}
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
		costs = sorted({row.cost_center for row in doc.items if row.get("cost_center")})
		if costs:
			data["assumptions"].append(f"Cost centre {', '.join(costs)}, from the item defaults.")
	elif draft.lines == "stock":
		data["items"] = {
			"columns": [
				{"key": "item", "label": _("Item"), "type": "text", "sub_key": "code"},
				{"key": "qty", "label": _("Qty"), "type": "number", "unit_key": "unit"},
				{"key": "warehouse", "label": _("For"), "type": "text"},
			],
			"rows": [
				{
					"item": row.item_name or draft.labels.get(row.item_code) or row.item_code,
					"code": row.item_code,
					"qty": float(row.qty or 0),
					"unit": short_unit(row.uom),
					"warehouse": row.warehouse,
				}
				for row in doc.items
			],
		}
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


# ---------------------------------------------------------------------------------------------
# The tool handlers


def propose(name: str, tool_input: BaseModel, ctx: ToolContext) -> ToolResult:
	"""Build, check and dry-run a document, then store the pending action. Writes only the action."""
	draft = BUILDERS[name](tool_input, ctx)
	check_limits(ctx)
	check_caps(draft)
	try:
		doc = dry_run(draft)
	except frappe.PermissionError as error:
		frappe.clear_messages()
		raise no_create_permission(draft.noun) from error
	except frappe.ValidationError as error:
		frappe.clear_messages()
		message = frappe.utils.strip_html(str(error)) or "ERPNext rejected the document."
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
	docket = preview(draft, doc, saved_hash)
	payload = {
		"tool": name,
		"input": tool_input.model_dump(mode="json"),
		**saved,
		"check": digest(doc),
	}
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


# ---------------------------------------------------------------------------------------------
# Signing off


def rate_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
	"""What moved between the shown values and today's, line by line, in plain words."""
	changes = []
	before = {row.get("item_code"): row for row in old.get("items") or []}
	for row in new.get("items") or []:
		was = before.get(row.get("item_code"))
		if not was:
			continue
		for key, word in (("rate", "rate"), ("warehouse", "warehouse"), ("schedule_date", "date")):
			if was.get(key) != row.get(key):
				changes.append(f"{row['item_code']} {word} {was.get(key)} is now {row.get(key)}")
	return changes


def execute(row: Any, ctx: ToolContext, registry: Any) -> Any:
	"""Write the document an action proposed, as the user, after checking it is still the one they
	saw. Raises `Changed` or `Rejected`; the caller holds the action's row lock and owns the
	transaction."""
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
		raise Rejected(error.message) from error
	if actions.payload_hash(draft.saved()) != row.payload_hash:
		changes = rate_changes(saved.get("values") or {}, draft.values)
		detail = ("; ".join(changes) + ". ") if changes else ""
		raise Changed(
			_(
				"Prices or defaults have changed since this proposal: {0}Nothing was created. Ask Foreman for a fresh proposal."
			).format(detail)
		)
	effects = capture_pending_side_effects()
	frappe.db.savepoint(WRITE_SAVEPOINT)
	try:
		doc = write(draft, preview=False)
		if not actions.same_figures(payload.get("check"), digest(doc)):
			raise Changed(
				_(
					"ERPNext now works this document out differently from the proposal, so nothing was created. Ask Foreman for a fresh proposal."
				)
			)
	except Changed:
		frappe.db.rollback(save_point=WRITE_SAVEPOINT)
		discard_side_effects_since(effects)
		raise
	except (frappe.PermissionError, frappe.ValidationError) as error:
		frappe.db.rollback(save_point=WRITE_SAVEPOINT)
		discard_side_effects_since(effects)
		frappe.clear_messages()
		message = frappe.utils.strip_html(str(error)) or _("ERPNext rejected the document.")
		raise Rejected(message) from error
	frappe.db.release_savepoint(WRITE_SAVEPOINT)
	return doc
