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
			"like open sales orders for a customer or work orders in progress. Returns at most 50 rows and "
			"how many match in total. If a field name is wrong, the error lists the valid ones."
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
			"Run an ERPNext report and get its columns, up to 50 rows and its total row. Use Accounts "
			"Receivable for who owes the company money, Accounts Payable for what it owes suppliers, "
			"Stock Balance or Stock Projected Qty for stock across many items."
		),
		input_model=RunReportInput,
		activity=N_("Running {report}"),
	),
)
