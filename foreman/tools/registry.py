"""The registry of every tool, built once per process (docs/contracts.md section 1.3)."""

from frappe import _

from foreman.agent.tooling import ToolKind, ToolRegistry, ToolSpec
from foreman.tools.inputs import TOOL_DEFS
from foreman.tools.records import get_record, list_records, search_records
from foreman.tools.reports import run_report
from foreman.tools.stock import get_stock_levels

HANDLERS = {
	"get_stock_levels": get_stock_levels,
	"search_records": search_records,
	"list_records": list_records,
	"get_record": get_record,
	"run_report": run_report,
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
					kind=ToolKind.READ,
					activity=tool.activity,
					handler=HANDLERS[tool.name],
				)
			)
		_registry = registry
	return _registry
