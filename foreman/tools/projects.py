"""get_project_health: budget and schedule of projects in one call.

Cost to date is the Project's `total_costing_amount` (timesheet labour) plus `total_purchase_cost`
(non-stock purchases) plus `total_consumed_material_cost` (stock issued to the project), compared
with `estimated_costing`. Lateness is judged from `expected_end_date` against today in the site's
time zone. `actual_end_date` (only the last timesheet date) and `per_gross_margin` (billing against
cost) are deliberately not used. Flags and arithmetic are in `foreman.tools.domain`.

Built from Project, which the user must be able to read. Tasks are supplementary: when the user
cannot read Task, overdue tasks are left out and named in `left_out`.
"""

from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import MAX_ROWS, ToolContext, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import (
	doc_ref,
	expected_failures,
	find_record,
	left_out_note,
	may_read,
	require,
	site_today,
)
from foreman.tools.inputs import ProjectHealthInput
from foreman.tools.shaping import list_route, render_condition

STATUSES = {"open": "Open", "completed": "Completed", "cancelled": "Cancelled"}
PROJECT_FIELDS = [
	"name",
	"project_name",
	"customer",
	"status",
	"estimated_costing",
	"total_costing_amount",
	"total_purchase_cost",
	"total_consumed_material_cost",
	"percent_complete",
	"expected_end_date",
	"total_billed_amount",
]
DONE_TASKS = ("Completed", "Cancelled", "Template")


def _overdue_tasks(projects: list[str], today: Any) -> dict[str, list[dict[str, Any]]]:
	"""Open tasks past their expected end date, oldest first, by project."""
	rows = frappe.get_list(
		"Task",
		filters=[
			["project", "in", projects],
			["status", "not in", list(DONE_TASKS)],
			["exp_end_date", "<", today.isoformat()],
		],
		fields=["name", "subject", "project", "exp_end_date", "status"],
		order_by="exp_end_date asc",
		limit=500,
	)
	tasks: dict[str, list[dict[str, Any]]] = {}
	for row in rows:
		tasks.setdefault(row["project"], []).append(row)
	return tasks


def get_project_health(tool_input: ProjectHealthInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	filters: list[list[Any]] = []
	conditions = []
	route: list[tuple[str, str, Any]] = []
	with expected_failures(_("projects")):
		require("Project")
		if tool_input.project:
			project = find_record("Project", tool_input.project.strip())["name"]
			filters.append(["name", "=", project])
			conditions.append(render_condition(_("ID"), "=", project))
			route.append(("name", "=", project))
		if tool_input.status != "all":
			status = STATUSES[tool_input.status]
			filters.append(["status", "=", status])
			conditions.append(render_condition(_("Status"), "=", status))
			route.append(("status", "=", status))
		rows = frappe.get_list(
			"Project", filters=filters, fields=PROJECT_FIELDS, order_by="expected_end_date asc", limit=500
		)
		left_out = []
		tasks: dict[str, list[dict[str, Any]]] = {}
		if rows and may_read("Task"):
			tasks = _overdue_tasks([row["name"] for row in rows], today)
		elif rows:
			left_out.append("overdue tasks (Task)")

	projects = []
	for row in rows:
		figures = domain.project_figures(
			estimate=row["estimated_costing"],
			labour=row["total_costing_amount"],
			purchases=row["total_purchase_cost"],
			materials=row["total_consumed_material_cost"],
			percent_complete=row["percent_complete"],
			expected_end=row["expected_end_date"],
			today=today,
			is_open=row["status"] == "Open",
		)
		entry: dict[str, Any] = {
			"name": row["project_name"],
			"project": row["name"],
			"customer": row["customer"],
			"status": row["status"],
			"estimate": figures.estimate,
			"cost_to_date": figures.cost,
			"cost_percent_of_estimate": figures.cost_percent,
			"percent_complete": figures.percent_complete,
			"expected_end": domain.as_date(row["expected_end_date"]).isoformat()
			if row["expected_end_date"]
			else None,
			"days_late": figures.days_late,
			"billed": domain.money(row["total_billed_amount"]),
			"over_budget": figures.over_budget,
			"late": figures.late,
			"at_risk": figures.at_risk,
		}
		if figures.over_budget:
			entry["over_budget_by"] = domain.money(figures.cost - figures.estimate)
		if "overdue tasks (Task)" not in left_out:
			overdue = tasks.get(row["name"], [])
			entry["overdue_tasks"] = len(overdue)
			if overdue:
				oldest = overdue[0]
				entry["oldest_overdue_task"] = {
					"task": oldest["name"],
					"subject": oldest["subject"],
					"due": domain.as_date(oldest["exp_end_date"]).isoformat(),
					"days_overdue": domain.days_after(today, oldest["exp_end_date"]),
				}
		projects.append(entry)

	# Flagged projects first, the latest of them first.
	projects.sort(
		key=lambda entry: (
			-(bool(entry["over_budget"]) + entry["late"] + entry["at_risk"]),
			-entry["days_late"],
			entry["project"],
		)
	)
	shown = projects[:MAX_ROWS]
	over = [entry["name"] for entry in projects if entry["over_budget"]]
	late = [entry["name"] for entry in projects if entry["late"]]
	risk = [entry["name"] for entry in projects if entry["at_risk"]]
	scope = "open " if tool_input.status == "open" else ""
	headline = (
		f"{len(projects)} {scope}project{'s' if len(projects) != 1 else ''}: {len(over)} over budget, "
		f"{len(late)} late, {len(risk)} at risk"
	)
	with_tasks = "overdue tasks (Task)" not in left_out
	table = domain.display(
		["Project", "Cost vs estimate", "Late", "Overdue tasks" if with_tasks else "Complete"],
		[_display_row(entry, today, ctx.user.currency, with_tasks) for entry in shown],
	)
	content: dict[str, Any] = {
		"summary": headline,
		"today": today.isoformat(),
		"currency": ctx.user.currency,
		"projects": shown,
		"over_budget": over,
		"late": late,
		"at_risk": risk,
		"display": table,
		"rules": (
			"Cost to date is labour plus purchases plus materials. Over budget: cost to date above the "
			"estimate. Late: still open after the expected end date. At risk: cost as a percentage of the "
			f"estimate more than {domain.AT_RISK_MARGIN} points ahead of percent complete."
		),
	}
	if len(projects) > len(shown):
		content["note"] = f"Only the first {len(shown)} of {len(projects)} projects are shown."
	if left_out:
		content["left_out"] = left_out_note(left_out)
	if not projects:
		content["note"] = "No project matches."
	return ToolResult(
		content=content,
		summary=_("Checked {0} projects: {1} over budget, {2} late, {3} at risk").format(
			len(projects), len(over), len(late), len(risk)
		),
		trace=Trace(
			doctype="Project",
			report=None,
			filters=tuple(conditions),
			row_count=len(shown),
			total_count=len(projects),
			list_route=list_route("Project", route),
		),
		refs=tuple(
			doc_ref(
				"Project",
				{"name": entry["project"], "project_name": entry["name"], "status": entry["status"]},
			)
			for entry in _flagged(shown, single=bool(tool_input.project))
		),
	)


def _flagged(projects: list[dict[str, Any]], *, single: bool) -> list[dict[str, Any]]:
	"""The projects an answer is about: the flagged ones, or the one project asked about."""
	flagged = [entry for entry in projects if entry["over_budget"] or entry["late"] or entry["at_risk"]]
	return (projects if single else flagged)[: domain.MAX_REFS]


def _display_row(entry: dict[str, Any], today: Any, currency: str, with_tasks: bool) -> list[str]:
	cost = f"{domain.show_money(entry['cost_to_date'], currency)} of {domain.show_money(entry['estimate'], currency)}"
	if entry["cost_percent_of_estimate"] is not None:
		cost += f" ({domain.rounded(entry['cost_percent_of_estimate'], 0)}%)"
	due = domain.show_date(entry["expected_end"], today)
	if entry["late"]:
		late = f"{domain.show_days(entry['days_late'])} (due {due})"
	else:
		late = f"No (due {due})" if due else "No"
	if not with_tasks:
		last = f"{entry['percent_complete']}%"
	elif entry.get("oldest_overdue_task"):
		last = f"{entry['overdue_tasks']} (oldest due {domain.show_date(entry['oldest_overdue_task']['due'], today)})"
	else:
		last = str(entry["overdue_tasks"])
	return [entry["name"], cost, late, last]
