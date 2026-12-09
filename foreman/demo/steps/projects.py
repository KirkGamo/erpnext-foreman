"""Projects, their tasks and the masters the history needs: activity types, lost reasons, site stores."""

from datetime import datetime, time

import frappe

from foreman.demo.context import SeedContext
from foreman.demo.data import history as history_data
from foreman.demo.data import projects as data
from foreman.demo.plan import on
from foreman.demo.records import ensure, require, update_doc, update_single
from foreman.demo.runner import Tally

DAY_START = time(7, 0)
DAY_END = time(15, 30)


OPERATING_COST_ACCOUNT = "Operating Costs"


def create_project_masters(ctx: SeedContext, tally: Tally) -> None:
	# Manufacture entries book workstation time to this account; the setup wizard leaves it empty.
	update_doc(
		tally,
		"Company",
		ctx.company,
		{
			"default_operating_cost_account": require(
				"Account", {"company": ctx.company, "account_name": OPERATING_COST_ACCOUNT, "is_group": 0}
			)
		},
	)
	# One office user enters the timesheets for every crew, so the same user logs overlapping hours.
	update_single(tally, "Projects Settings", {"ignore_user_time_overlap": 1})
	# The workshop's time is booked on job cards as it is worked. Capacity planning would also reserve
	# slots for orders not yet started (the Harbour frames), which then clash with the booked time.
	update_single(tally, "Manufacturing Settings", {"disable_capacity_planning": 1})
	for activity in data.ACTIVITY_TYPES:
		ensure(
			tally,
			"Activity Type",
			activity.name,
			{
				"activity_type": activity.name,
				"costing_rate": activity.costing_rate,
				"billing_rate": activity.billing_rate,
			},
		)
	for reason in history_data.LOST_REASONS:
		ensure(tally, "Quotation Lost Reason", reason, {"order_lost_reason": reason})
	root = require(
		"Warehouse", {"company": ctx.company, "is_group": 1, "parent_warehouse": ("in", ("", None))}
	)
	for project in data.PROJECTS:
		if project.site_store:
			ensure(
				tally,
				"Warehouse",
				ctx.named(project.site_store),
				{
					"warehouse_name": project.site_store,
					"parent_warehouse": root,
					"company": ctx.company,
					"is_group": 0,
				},
			)


def project_name(project: str) -> str:
	"""The Project record's name, which ERPNext may give from a naming series."""
	return require("Project", {"project_name": project})


def task_name(project: str, subject: str) -> str:
	return require("Task", {"project": project_name(project), "subject": subject})


def create_projects(ctx: SeedContext, tally: Tally) -> None:
	for project in data.PROJECTS:
		name = ensure(
			tally,
			"Project",
			{"project_name": project.name},
			{
				"project_name": project.name,
				"customer": project.customer,
				"company": ctx.company,
				"status": "Open",
				"priority": project.priority,
				"expected_start_date": on(ctx.today, project.start),
				"expected_end_date": on(ctx.today, project.end),
				"estimated_costing": project.estimate,
				"percent_complete_method": "Task Weight",
				"notes": project.notes,
			},
		)
		for task in project.tasks:
			ensure(
				tally,
				"Task",
				{"project": name, "subject": task.subject},
				{
					"subject": task.subject,
					"project": name,
					"company": ctx.company,
					"status": "Open",
					"priority": project.priority,
					"task_weight": task.weight,
					"exp_start_date": datetime.combine(on(ctx.today, task.start), DAY_START),
					"exp_end_date": datetime.combine(on(ctx.today, task.end), DAY_END),
					"description": data.TASK_DESCRIPTIONS[task.subject],
				},
			)


def task_progress(ctx: SeedContext, task: data.Task) -> dict:
	"""A task's status, progress and completion date on the day of the seed."""
	end = on(ctx.today, task.end)
	if task.done >= 1:
		finished = on(ctx.today, task.finished if task.finished is not None else task.end)
		return {"status": "Completed", "progress": 100.0, "completed_on": finished}
	if end < ctx.today:
		status = "Overdue"
	elif task.done > 0:
		status = "Working"
	else:
		status = "Open"
	return {"status": status, "progress": float(round(task.done * 100)), "completed_on": None}


def update_project_progress(ctx: SeedContext, tally: Tally) -> None:
	"""Set each task's status and progress for today; ERPNext then works out percent complete."""
	for project in data.PROJECTS:
		name = project_name(project.name)
		for task in project.tasks:
			values = task_progress(ctx, task)
			if not values["completed_on"]:
				values.pop("completed_on")
			update_doc(tally, "Task", task_name(project.name, task.subject), values)
		frappe.get_doc("Project", name).update_project()
