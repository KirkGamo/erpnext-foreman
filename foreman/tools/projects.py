"""get_project_health: budget and schedule of projects in one call.

Cost to date is the Project's `total_costing_amount` (timesheet labour) plus `total_purchase_cost`
(non-stock purchases) plus `total_consumed_material_cost` (stock issued to the project), compared
with `estimated_costing`. Lateness is judged from `expected_end_date` against today in the site's
time zone. `actual_end_date` (only the last timesheet date) and `per_gross_margin` (billing against
cost) are deliberately not used. Flags, arithmetic and sentences are in `foreman.tools.domain`.

A named project is shown whatever its status; the status filter applies only to the list of all.

Built from Project, which the user must be able to read. Tasks are supplementary: when they cannot be
read, overdue tasks are left out and named in `left_out` with the reason.
"""

from datetime import date
from typing import Any

import frappe
from frappe import _

from foreman.agent.tooling import ToolContext, ToolResult, Trace
from foreman.tools import domain
from foreman.tools.base import LeftOut, count, doc_ref, expected_failures, find_record, require, site_today
from foreman.tools.inputs import ProjectHealthInput
from foreman.tools.shaping import list_route, render_condition

STATUSES = {"open": "Open", "completed": "Completed", "cancelled": "Cancelled"}
PROJECT_FIELDS = [
	"name",
	"project_name",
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
PROJECT_LIMIT = 200
TASK_LIMIT = 500
MAX_FACTS = 8


def overdue_tasks(projects: list[str], today: date) -> dict[str, dict[str, Any]]:
	"""Per project: how many open tasks are past their expected end date, and the oldest of them."""
	filters = [
		["project", "in", projects],
		["status", "not in", list(DONE_TASKS)],
		["exp_end_date", "<", today.isoformat()],
	]
	rows = frappe.get_list(
		"Task",
		filters=filters,
		fields=["name", "subject", "project", "exp_end_date"],
		order_by="exp_end_date asc",
		limit=TASK_LIMIT,
	)
	tasks: dict[str, dict[str, Any]] = {}
	for row in rows:
		entry = tasks.setdefault(row["project"], {"count": 0, "oldest": row})
		entry["count"] += 1
	if len(rows) == TASK_LIMIT:
		# The list was cut short, so count each project's tasks rather than under-report them.
		for project, entry in tasks.items():
			entry["count"] = count("Task", [*filters[1:], ["project", "=", project]])
	return tasks


def get_project_health(tool_input: ProjectHealthInput, ctx: ToolContext) -> ToolResult:
	today = site_today(ctx.now)
	currency = ctx.user.currency
	filters: list[list[Any]] = []
	conditions = []
	route: list[tuple[str, str, Any]] = []
	left_out = LeftOut()
	named = bool(tool_input.project)
	with expected_failures(_("projects")):
		require("Project")
		if named:
			project = find_record("Project", tool_input.project.strip())["name"]
			filters.append(["name", "=", project])
			conditions.append(render_condition(_("ID"), "=", project))
			route.append(("name", "=", project))
		elif tool_input.status != "all":
			status = STATUSES[tool_input.status]
			filters.append(["status", "=", status])
			conditions.append(render_condition(_("Status"), "=", status))
			route.append(("status", "=", status))
		rows = frappe.get_list(
			"Project",
			filters=filters,
			fields=PROJECT_FIELDS,
			order_by="expected_end_date asc",
			limit=PROJECT_LIMIT,
		)
		total = count("Project", filters) if len(rows) == PROJECT_LIMIT else len(rows)
		tasks: dict[str, dict[str, Any]] = {}
		see_tasks = bool(rows) and left_out.readable("Task", "overdue tasks")
		if see_tasks:
			tasks = overdue_tasks([row["name"] for row in rows], today)

	checked = []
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
		checked.append((row, figures, tasks.get(row["name"])))

	def flags(figures: domain.ProjectFigures) -> int:
		return bool(figures.over_budget) + figures.late + figures.at_risk

	# Flagged projects first, the latest of them first.
	checked.sort(key=lambda entry: (-flags(entry[1]), -entry[1].days_late, entry[0]["name"]))
	over = [row["project_name"] for row, figures, _task in checked if figures.over_budget]
	late = [row["project_name"] for row, figures, _task in checked if figures.late]
	risk = [row["project_name"] for row, figures, _task in checked if figures.at_risk]
	about = checked if named else [entry for entry in checked if flags(entry[1])]

	def fact(entry: tuple[dict[str, Any], domain.ProjectFigures, dict[str, Any] | None]) -> str:
		row, figures, task = entry
		return domain.project_fact(
			label=row["project_name"] or row["name"],
			status=row["status"],
			figures=figures,
			expected_end=row["expected_end_date"],
			overdue_tasks=(task or {}).get("count", 0) if see_tasks else None,
			oldest_task=(task["oldest"]["subject"], task["oldest"]["exp_end_date"]) if task else None,
			billed=row["total_billed_amount"] if named else None,
			today=today,
			currency=currency,
		)

	scope = "" if named or tool_input.status == "all" else f"{tool_input.status} "
	headline = f"{domain.plural(total, scope + 'project')}: {len(over)} over budget, {len(late)} late, {len(risk)} at risk."
	facts = [fact(entry) for entry in about[:MAX_FACTS]]
	if not named and checked and not about:
		facts = [
			f"None of the {domain.plural(len(checked), scope + 'project')} is over budget, late or at risk."
		]
	content: dict[str, Any] = {"summary": headline, "key_facts": facts}
	if len(checked) > 1:
		content["display"] = domain.display(
			["Project", "Cost vs estimate", "Late", "Overdue tasks" if see_tasks else "Complete"],
			[display_row(entry, today, currency, see_tasks) for entry in checked],
		)
	content["projects"] = [
		{
			"project": row["name"],
			"name": row["project_name"],
			"status": row["status"],
			"over_budget": bool(figures.over_budget),
			"late": figures.late,
			"at_risk": figures.at_risk,
		}
		for row, figures, _task in checked[: domain.DISPLAY_ROWS]
	]
	if total > len(checked):
		content["not_checked"] = (
			f"Only the first {len(checked)} of {total} projects by end date were checked; ask about one by name."
		)
	content["rules"] = (
		"Cost is labour plus purchases plus materials. Over budget: cost above the estimate. Late: open after "
		f"the expected end date. At risk: cost as a share of the estimate more than {domain.AT_RISK_MARGIN} "
		"points ahead of percent complete."
	)
	if note := left_out.note():
		content["left_out"] = note
	if not checked:
		content["summary"] = f"No {scope}project matches."
	return ToolResult(
		content=content,
		summary=_("Checked {0}: {1} over budget, {2} late, {3} at risk").format(
			domain.plural(total, "project"), len(over), len(late), len(risk)
		),
		trace=Trace(
			doctype="Project",
			report=None,
			filters=tuple(conditions),
			row_count=len(checked),
			total_count=total,
			list_route=list_route("Project", route),
		),
		refs=tuple(doc_ref("Project", row) for row, _figures, _task in about[: domain.MAX_REFS]),
	)


def display_row(
	entry: tuple[dict[str, Any], domain.ProjectFigures, dict[str, Any] | None],
	today: date,
	currency: str,
	with_tasks: bool,
) -> list[str]:
	row, figures, task = entry
	cost = f"{domain.show_money(figures.cost, currency)} of {domain.show_money(figures.estimate, currency)}"
	if figures.cost_percent is not None:
		cost += f" ({domain.rounded(figures.cost_percent, 0)}%)"
	due = domain.show_date(row["expected_end_date"], today)
	if figures.late:
		late = f"{domain.show_days(figures.days_late)} (due {due})"
	else:
		late = f"No (due {due})" if due else "No"
	if not with_tasks:
		last = f"{figures.percent_complete}%"
	elif task:
		last = f"{task['count']} (oldest due {domain.show_date(task['oldest']['exp_end_date'], today)})"
	else:
		last = "0"
	return [row["project_name"] or row["name"], cost, late, last]
