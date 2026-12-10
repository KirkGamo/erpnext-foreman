"""The registry of every tool, built once per process (docs/contracts.md section 1.3)."""

from frappe import _

from foreman.agent.tooling import ToolRegistry, ToolSpec
from foreman.tools.changes import propose_draft_changes
from foreman.tools.heats import trace_heat
from foreman.tools.inputs import TOOL_DEFS
from foreman.tools.manufacturing import check_bom_shortage
from foreman.tools.projects import get_project_health
from foreman.tools.purchasing import get_purchase_orders_due, get_purchase_price_history, get_reorder_status
from foreman.tools.receivables import get_overdue_receivables
from foreman.tools.records import get_record, list_records, search_records
from foreman.tools.reports import run_report
from foreman.tools.stock import get_stock_levels
from foreman.tools.writes import (
	add_comment,
	add_task,
	propose_material_request,
	propose_purchase_order,
	propose_quotation,
)

HANDLERS = {
	"get_stock_levels": get_stock_levels,
	"check_bom_shortage": check_bom_shortage,
	"get_project_health": get_project_health,
	"get_overdue_receivables": get_overdue_receivables,
	"get_purchase_orders_due": get_purchase_orders_due,
	"get_reorder_status": get_reorder_status,
	"get_purchase_price_history": get_purchase_price_history,
	"trace_heat": trace_heat,
	"search_records": search_records,
	"list_records": list_records,
	"get_record": get_record,
	"run_report": run_report,
	"propose_purchase_order": propose_purchase_order,
	"propose_quotation": propose_quotation,
	"propose_material_request": propose_material_request,
	"propose_draft_changes": propose_draft_changes,
	"add_task": add_task,
	"add_comment": add_comment,
}

_registry: ToolRegistry | None = None


def get_registry() -> ToolRegistry:
	"""Every tool, in a fixed order, for every user: permissions are enforced inside the handlers."""
	global _registry
	if _registry is None:
		registry = ToolRegistry(translate=_)
		for tool in TOOL_DEFS:
			registry.register(
				ToolSpec(
					name=tool.name,
					description=tool.description,
					input_model=tool.input_model,
					kind=tool.kind,
					activity=tool.activity,
					handler=HANDLERS[tool.name],
				)
			)
		_registry = registry
	return _registry
