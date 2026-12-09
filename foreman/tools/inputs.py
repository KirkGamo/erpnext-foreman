"""What the model sees of each read tool: name, description, input model and activity line.

Runs without Frappe so the schemas can be checked under plain pytest. Names, descriptions and
schemas are never translated: they must be the same bytes for every user (docs/contracts.md 1.3).
The model behind Foreman can be a small one, so the tools are few, the inputs are flat and
forgiving, and each description says when to use the tool.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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


@dataclass(frozen=True)
class ToolDef:
	name: str
	description: str
	input_model: type[BaseModel]
	# Present tense, filled in from the input; shown while the tool runs. Marked with N_ for
	# extraction and translated into the user's language when the tool runs.
	activity: str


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
			"overdue, the oldest days overdue and grand totals. Use it for 'who owes us money', overdue "
			"invoices or debtors, with more_than_days 30 for 'more than 30 days overdue'. One call answers it."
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
)
