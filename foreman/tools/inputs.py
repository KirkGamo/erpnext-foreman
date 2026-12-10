"""What the model sees of each tool: name, description, input model, kind and activity line.

Runs without Frappe so the schemas can be checked under plain pytest. Names, descriptions and
schemas are never translated: they must be the same bytes for every user (docs/contracts.md 1.3).
The model behind Foreman can be a small one, so the tools are few, the inputs are flat and
forgiving, and each description says when to use the tool.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from foreman.agent.tooling import ToolKind
from foreman.translate import N_

Operator = Literal["=", "!=", ">", ">=", "<", "<=", "like", "in", "not in", "is set", "is not set"]
Scalar = str | int | float | bool


class _Input(BaseModel):
	model_config = ConfigDict(extra="forbid")


class SearchRecordsInput(_Input):
	doctype: str = Field(
		min_length=1, max_length=80, description="Record type, e.g. Customer, Supplier, Project, Item."
	)
	text: str = Field(
		min_length=1, max_length=140, description="A word, code or part of the ID or name to look for."
	)
	status: str | None = Field(
		default=None, max_length=80, description="Only records in this status, e.g. Open or Overdue."
	)


class Condition(_Input):
	field: str = Field(
		min_length=1, max_length=80, description="Field name or label, e.g. status or customer."
	)
	op: Operator = Field(default="=", description="Comparison. `like` matches part of a text value.")
	value: Scalar | list[Scalar] | None = Field(
		default=None, description="Value to compare with; a list for `in` and `not in`; empty for `is set`."
	)


class ListRecordsInput(_Input):
	doctype: str = Field(
		min_length=1, max_length=80, description="Record type, e.g. Sales Order or Work Order."
	)
	filters: list[Condition] = Field(default_factory=list, max_length=10, description="All must match.")
	fields: list[str] = Field(
		default_factory=list,
		max_length=12,
		description="Fields to return besides ID, title and status. Leave empty for the usual list columns.",
	)
	order_by: str | None = Field(
		default=None, max_length=80, description="Field to sort by. Default: last modified."
	)
	descending: bool = Field(default=True, description="Sort from highest or newest first.")
	limit: int = Field(default=20, ge=1, le=50, description="Rows to return, at most 50.")


class GetRecordInput(_Input):
	doctype: str = Field(min_length=1, max_length=80, description="Record type, e.g. Sales Invoice.")
	name: str = Field(min_length=1, max_length=140, description="The record's ID, e.g. ACC-SINV-2026-00012.")


class RunReportInput(_Input):
	report: str = Field(min_length=1, max_length=140, description="Report name, e.g. Accounts Receivable.")
	filters: dict[str, Scalar | list[Scalar]] = Field(
		default_factory=dict,
		description='Report filters by field name, e.g. {"item_code": "310UB40"}. Dates as YYYY-MM-DD. '
		"company, from_date, to_date and report_date are filled in when left out. If a filter is wrong, "
		"the error lists the ones the report accepts.",
	)


class GetStockLevelsInput(_Input):
	item: str = Field(
		min_length=1, max_length=140, description="Item code such as 310UB40, or part of the item name."
	)
	warehouse: str | None = Field(
		default=None, max_length=140, description="Only this warehouse. Leave empty for all."
	)


class CheckBomShortageInput(_Input):
	item: str = Field(
		min_length=1,
		max_length=140,
		description="The item to build, such as PF-18 or part of its name, or a BOM ID such as BOM-PF-18-001.",
	)
	quantity: float = Field(default=1, gt=0, le=100000, description="How many to build. Default 1.")


class ProjectHealthInput(_Input):
	project: str | None = Field(
		default=None, max_length=140, description="One project's ID or part of its name. Leave empty for all."
	)
	status: Literal["open", "completed", "cancelled", "all"] = Field(
		default="open",
		description="Which projects to include when no project is named. Default open. A named project is "
		"shown whatever its status.",
	)


class OverdueReceivablesInput(_Input):
	more_than_days: int = Field(
		default=0,
		ge=0,
		le=3650,
		description='Only invoices more than this many days past due: 30 for "more than 30 days overdue". '
		"Default 0, every overdue invoice.",
	)
	customer: str | None = Field(
		default=None, max_length=140, description="One customer's name or part of it. Leave empty for all."
	)


class PurchaseOrdersDueInput(_Input):
	days_ahead: int = Field(
		default=7,
		ge=0,
		le=365,
		description="Include deliveries due up to this many days from today. Default 7.",
	)
	include_overdue: bool = Field(
		default=True, description="Also include deliveries already late. Default true."
	)
	only_overdue: bool = Field(
		default=False,
		description='Only deliveries already late, for "which orders are late". Default false.',
	)
	supplier: str | None = Field(default=None, max_length=140, description="Only this supplier.")
	item: str | None = Field(default=None, max_length=140, description="Only this item code or name.")


class ReorderStatusInput(_Input):
	item: str | None = Field(default=None, max_length=140, description="Only this item code or name.")
	item_group: str | None = Field(
		default=None, max_length=140, description="Only items in this group, e.g. Fasteners."
	)


class PurchasePriceHistoryInput(_Input):
	item: str = Field(
		min_length=1, max_length=140, description="Item code such as FAS-M20-60, or part of its name."
	)
	supplier: str | None = Field(default=None, max_length=140, description="Only orders from this supplier.")
	orders: int = Field(default=5, ge=2, le=20, description="How many recent orders to show. Default 5.")


class TraceHeatInput(_Input):
	heat: str | None = Field(
		default=None,
		max_length=140,
		description="A heat number (the batch ID on the mill certificate), such as HR24117, to trace forward.",
	)
	work_order: str | None = Field(
		default=None, max_length=140, description="A work order ID, to list the heats it used."
	)
	project: str | None = Field(
		default=None,
		max_length=140,
		description="A project ID or name, to list the heats its work orders used.",
	)
	item: str | None = Field(
		default=None,
		max_length=140,
		description="An item code: for a steel section, its heats in stock; for a made item, the heats used.",
	)


DATE = "A date as YYYY-MM-DD."


class Line(_Input):
	item: str = Field(
		min_length=1, max_length=140, description="Item code such as FAS-M20-60, or part of its name."
	)
	quantity: float = Field(gt=0, le=1_000_000, description="How many, in the item's stock unit.")
	rate: float | None = Field(
		default=None,
		ge=0,
		le=10_000_000,
		description="Price per unit, only if the user gave one. Leave empty and Foreman looks it up.",
	)


class StockLine(_Input):
	item: str = Field(
		min_length=1, max_length=140, description="Item code such as 310UB40, or part of its name."
	)
	quantity: float = Field(gt=0, le=1_000_000, description="How many, in the item's stock unit.")


class ProposePurchaseOrderInput(_Input):
	supplier: str | None = Field(
		default=None,
		max_length=140,
		description="Supplier name or part of it. Leave empty for the items' usual supplier.",
	)
	lines: list[Line] = Field(min_length=1, max_length=20, description="What to order.")
	required_by: str | None = Field(
		default=None, max_length=10, description=f"Only if the user named a date. {DATE}"
	)


class ProposeQuotationInput(_Input):
	customer: str = Field(min_length=1, max_length=140, description="Customer name or part of it.")
	lines: list[Line] = Field(min_length=1, max_length=20, description="What to quote for.")
	delivery: bool = Field(
		default=False, description="True when the user asks to include delivery: adds one delivery line."
	)
	valid_days: int | None = Field(
		default=None, ge=1, le=365, description='How long the quote is valid, e.g. 30 for "valid 30 days".'
	)
	note: str | None = Field(
		default=None, max_length=500, description="A short note for the customer, only if the user gave one."
	)


class ProposeMaterialRequestInput(_Input):
	purpose: Literal["purchase", "transfer"] = Field(
		default="purchase",
		description="purchase to buy the items in; transfer to move them between warehouses.",
	)
	lines: list[StockLine] = Field(min_length=1, max_length=20, description="Items and quantities.")
	required_by: str | None = Field(
		default=None, max_length=10, description=f"Only if the user named a date. {DATE}"
	)
	project: str | None = Field(
		default=None, max_length=140, description="Project name or ID the material is for, if the user said."
	)
	warehouse: str | None = Field(
		default=None,
		max_length=140,
		description="Warehouse the items go to. Leave empty for each item's usual warehouse.",
	)
	from_warehouse: str | None = Field(
		default=None, max_length=140, description="For a transfer: the warehouse the items come from."
	)


class LineChange(_Input):
	item: str = Field(
		min_length=1,
		max_length=140,
		description="Item code such as FAS-M20-60, or part of its name, as on the draft or to add.",
	)
	quantity: float | None = Field(
		default=None, gt=0, le=1_000_000, description="The new quantity, or the quantity of a line to add."
	)
	rate: float | None = Field(
		default=None, ge=0, le=10_000_000, description="A new price per unit, only if the user gave one."
	)
	remove: bool = Field(default=False, description="True to take the line off the draft.")
	add: bool = Field(
		default=False,
		description="True only when the user asked to add this item as a new line. Never set it because "
		"the item is not on the draft.",
	)


class ProposeDraftChangesInput(_Input):
	document: str | None = Field(
		default=None,
		max_length=140,
		description="The draft's ID, e.g. PUR-ORD-2026-00041. Leave empty for the latest draft in this "
		"conversation that has the items named.",
	)
	lines: list[LineChange] = Field(default_factory=list, max_length=20, description="Lines to change.")
	required_by: str | None = Field(
		default=None, max_length=10, description=f"A new required-by date, if the user gave one. {DATE}"
	)
	valid_days: int | None = Field(
		default=None, ge=1, le=365, description="For a quotation: valid for this many days from today."
	)
	other: str | None = Field(
		default=None,
		max_length=200,
		description="Anything else the user asked to change, such as the supplier, customer or tax, in "
		"their words. Foreman cannot change it and says what to do instead.",
	)


class AddTaskInput(_Input):
	project: str = Field(min_length=1, max_length=140, description="Project name or ID.")
	subject: str = Field(min_length=3, max_length=140, description="What needs doing, in a few words.")
	due_date: str | None = Field(
		default=None, max_length=10, description=f"Only if the user gave one. {DATE}"
	)
	assignee: str | None = Field(
		default=None,
		max_length=140,
		description="Name or email of the person to assign it to, if the user said.",
	)


class AddCommentInput(_Input):
	doctype: str = Field(
		min_length=1, max_length=80, description="Record type, e.g. Project or Purchase Order."
	)
	name: str = Field(min_length=1, max_length=140, description="The record's ID or name.")
	text: str = Field(min_length=1, max_length=1000, description="The comment, in the user's words.")


@dataclass(frozen=True)
class ToolDef:
	name: str
	description: str
	input_model: type[BaseModel]
	# Present tense, filled in from the input; shown while the tool runs. Marked with N_ for
	# extraction and translated into the user's language when the tool runs.
	activity: str
	kind: ToolKind = ToolKind.READ


TOOL_DEFS: tuple[ToolDef, ...] = (
	ToolDef(
		name="get_stock_levels",
		description=(
			"Stock of one item in every warehouse: quantity on hand, reserved, on order and projected, "
			"reorder level and valuation, with totals. Use it for any question about how much of an item "
			"there is, where it is, or whether it is in stock. One call answers it."
		),
		input_model=GetStockLevelsInput,
		activity=N_("Checking stock for {item}"),
	),
	ToolDef(
		name="check_bom_shortage",
		description=(
			"Whether available stock (on hand less what other work orders and sales hold) covers building "
			"a quantity of a made item from its default BOM: a verdict, the short components, how many "
			"could be built now and what is on order. Use it for 'can we build', 'what are we short of' or "
			"'do we have the materials'. One call answers it."
		),
		input_model=CheckBomShortageInput,
		activity=N_("Checking materials to build {item}"),
	),
	ToolDef(
		name="get_project_health",
		description=(
			"Budget and schedule of projects: cost to date against the estimate, days late, percent "
			"complete and overdue tasks, with flags for over budget, late and at risk. Name a project for "
			"one project whatever its status, such as how a finished project went. Use it for any question "
			"about projects over budget, late, at risk or how a project is tracking. One call answers it."
		),
		input_model=ProjectHealthInput,
		activity=N_("Checking project budgets and dates"),
	),
	ToolDef(
		name="get_overdue_receivables",
		description=(
			"Sales invoices past their due date and still unpaid, grouped by customer with the amount "
			"overdue, the oldest days overdue and grand totals, and for each customer a sentence naming "
			"their invoices with amounts and days overdue, for drafting reminders. Use it for 'who owes us "
			"money', overdue invoices or debtors, with more_than_days 30 for 'more than 30 days overdue'. "
			"One call answers it."
		),
		input_model=OverdueReceivablesInput,
		activity=N_("Checking overdue invoices"),
	),
	ToolDef(
		name="get_purchase_orders_due",
		description=(
			"Purchase order lines still to be received, due within some days or already late: supplier, "
			"order, item, quantity outstanding and expected date. Use it for what is arriving or deliveries "
			"due this week; set only_overdue for which orders are late. One call answers it."
		),
		input_model=PurchaseOrdersDueInput,
		activity=N_("Checking purchase orders due"),
	),
	ToolDef(
		name="get_reorder_status",
		description=(
			"Items due for reordering as ERPNext decides it: projected stock (on hand plus on order, less "
			"reserved) at or below the reorder level, with why, the suggested order and preferred supplier. "
			"Use it for what needs reordering, what is running low, or items below their reorder level. One "
			"call answers it."
		),
		input_model=ReorderStatusInput,
		activity=N_("Checking reorder levels"),
	),
	ToolDef(
		name="get_purchase_price_history",
		description=(
			"Recent purchase order prices for an item, or for each item matching a word such as bolt: date, "
			"supplier, quantity and price per stock unit, the change between the latest two orders, and "
			"current price list rates. Use it for price rises, what we paid, or the last price."
		),
		input_model=PurchasePriceHistoryInput,
		activity=N_("Checking purchase prices for {item}"),
	),
	ToolDef(
		name="trace_heat",
		description=(
			"Trace steel by heat number (an ERPNext batch): from a heat, its certificate, source, stock "
			"and the work orders, projects and deliveries that used it; from a work order, project or "
			"item, the heats that went in. Use it for recalls and 'where did this steel go'. Give one input. "
			"Say in one sentence what the result's left_out or not_counted says was not shown."
		),
		input_model=TraceHeatInput,
		activity=N_("Tracing steel by heat number"),
	),
	ToolDef(
		name="search_records",
		description=(
			"Find records of one type whose ID or name contains some text. Use it to identify a customer, "
			"supplier, project, item or document the user names before reading or listing it. Returns up "
			"to 20 matches with ID, title and status."
		),
		input_model=SearchRecordsInput,
		activity=N_("Searching {doctype} for {text}"),
	),
	ToolDef(
		name="list_records",
		description=(
			"List records of one type that match filters, sorted, with chosen fields. Use it for questions "
			"no other tool answers, like open sales orders for a customer or work orders in progress. "
			"Returns at most 50 rows and how many match in total. If a field name is wrong, the error lists "
			"the valid ones."
		),
		input_model=ListRecordsInput,
		activity=N_("Listing {doctype}"),
	),
	ToolDef(
		name="get_record",
		description=(
			"Read one record by type and ID: its main fields and its table rows, such as items, taxes or "
			"tasks. Use it once you know the ID."
		),
		input_model=GetRecordInput,
		activity=N_("Reading {doctype} {name}"),
	),
	ToolDef(
		name="run_report",
		description=(
			"Run an ERPNext report and get its columns, up to 50 rows and its total row. Use it when no other "
			"tool fits: Accounts Payable for what the company owes suppliers, Accounts Receivable for ageing "
			"detail, Stock Balance or Stock Projected Qty for stock across many items."
		),
		input_model=RunReportInput,
		activity=N_("Running {report}"),
	),
	ToolDef(
		name="propose_purchase_order",
		description=(
			"Prepare a draft purchase order for the user to sign off. Use it when the user asks to order "
			"or buy, or agrees to your offer, and call it straight away: it finds items, supplier, price, "
			"warehouse, date and GST itself. Give the supplier (empty for the usual one), items and "
			"quantities; leave rates and dates empty unless the user gave them. Nothing is written until "
			"the user signs it off."
		),
		input_model=ProposePurchaseOrderInput,
		activity=N_("Preparing a purchase order"),
		kind=ToolKind.WRITE,
	),
	ToolDef(
		name="propose_quotation",
		description=(
			"Prepare a draft quotation for a customer for the user to sign off. Use it when the user asks "
			"to quote or price up, and call it straight away: it finds the customer, items, prices and GST "
			"itself. Give the customer, items and quantities, delivery true to include delivery, and "
			"valid_days if they said. Leave rates empty unless the user gave them. Nothing is written until "
			"the user signs it off."
		),
		input_model=ProposeQuotationInput,
		activity=N_("Preparing a quotation"),
		kind=ToolKind.WRITE,
	),
	ToolDef(
		name="propose_material_request",
		description=(
			"Prepare a draft material request for the user to sign off: to buy items in (purpose "
			"purchase) or move them between warehouses (transfer). Use it when the user asks to request "
			"or raise one, and call it straight away: it looks up items and warehouses itself. For a "
			"shortage check's result, use its item codes and short quantities. Nothing is written until the "
			"user signs it off."
		),
		input_model=ProposeMaterialRequestInput,
		activity=N_("Preparing a material request"),
		kind=ToolKind.WRITE,
	),
	ToolDef(
		name="propose_draft_changes",
		description=(
			"Prepare a change to a draft purchase order, quotation or material request that you prepared, "
			"for the user to sign off: quantities, rates, lines removed or (when asked) added, the "
			"required-by date or validity. Use it when the user corrects such a draft, e.g. 'make that "
			"2,500'; never prepare a second draft instead. The document stays a draft."
		),
		input_model=ProposeDraftChangesInput,
		activity=N_("Preparing a change to a draft"),
		kind=ToolKind.WRITE,
	),
	ToolDef(
		name="add_task",
		description=(
			"Prepare a new task on a project for the user to sign off, with a subject and optionally a due "
			"date and an assignee. Use it when the user asks to add a task or to note something to do on a "
			"project. Nothing is written until the user signs it off."
		),
		input_model=AddTaskInput,
		activity=N_("Preparing a task for {project}"),
		kind=ToolKind.WRITE,
	),
	ToolDef(
		name="add_comment",
		description=(
			"Prepare a comment on a record for the user to sign off. Use it when the user asks to note "
			"something on a record or add a comment to it. Write the comment in the user's words. Nothing "
			"is written until the user signs it off."
		),
		input_model=AddCommentInput,
		activity=N_("Preparing a comment on {doctype} {name}"),
		kind=ToolKind.WRITE,
	),
)
