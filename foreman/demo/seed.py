"""Seed the demo site with Tasman Ridge Structures Ltd, and reset it to the seeded snapshot.

Run it with `bench --site <site> foreman-seed` (or `bench --site <site> execute foreman.demo.seed.run`).
Each step creates only what is missing and commits, so the seed can be run again at any time; a
second run reports that nothing changed. After a run that changed something, the database is
snapshotted so `foreman-reset` can return to this state in seconds.

After the masters come the projects and six months of trading, dated back from today (the history
step is skipped once any sales order exists), the branding and home workspace, and a last step that
checks the story the demo relies on and fails loudly if any part of it is missing. A site seeded
before these steps existed picks them up on a manual `foreman-seed`, which snapshots again.
"""

import time

import frappe

from foreman.demo import snapshot
from foreman.demo.context import SeedContext
from foreman.demo.data.company import COMPANY
from foreman.demo.runner import SeedError, Step, Tally, run_steps
from foreman.demo.steps import heats, history, masters, production, projects, setup, site, story, usage, users

# Set in the site config by the Compose stack's create-site service; reset refuses without it.
DEMO_SITE_FLAG = "foreman_demo_site"


def check_site(ctx: SeedContext, tally: Tally) -> None:
	"""Fail before changing anything if this site cannot become the demo site."""
	if frappe.is_setup_complete() and not frappe.db.exists("Company", ctx.company):
		raise RuntimeError(
			f"setup was already completed for another company; the demo needs a fresh site for {COMPANY}"
		)
	if users.missing_users():
		users.demo_password()


STEPS: list[Step] = [
	Step("Check the site", check_site),
	Step("Complete the setup wizard", setup.complete_setup_wizard),
	Step("Configure the site", setup.configure_site),
	Step("Create fiscal years", setup.create_fiscal_years),
	Step("Create the workshop calendar", setup.create_workshop_calendar),
	Step("Create cost centres", setup.create_cost_centres),
	Step("Create warehouses", setup.create_warehouses),
	Step("Create GST templates", setup.create_gst_templates),
	Step("Create the opening balances account", setup.create_opening_account),
	Step("Create units, groups and territories", masters.create_groups),
	Step("Create payment terms", masters.create_payment_terms),
	Step("Create suppliers", masters.create_suppliers),
	Step("Create customers", masters.create_customers),
	Step("Turn on heat tracking", heats.turn_on_heat_tracking),
	Step("Create items", masters.create_items),
	Step("Create price lists", masters.create_prices),
	Step("Create the opening heats", heats.create_opening_heats),
	Step("Post opening stock", production.post_opening_stock),
	Step("Create workstations and operations", production.create_workstations),
	Step("Create bills of materials", production.create_boms),
	Step("Create users", users.create_users),
	Step("Create project masters", projects.create_project_masters),
	Step("Create projects and tasks", projects.create_projects),
	Step("Post six months of history", history.post_history),
	Step("Update project progress", projects.update_project_progress),
	Step("Buy sections in stock lengths", masters.set_purchase_lengths),
	Step("Set the company branding", site.set_branding),
	Step("Create the home workspace", site.create_home_workspace),
	Step("Create the usage dashboard", usage.create_usage_dashboard),
	Step("Arrange the sidebar", site.arrange_sidebar),
	Step("Let Foreman draft documents", site.allow_foreman_writes),
	Step("Let stock users trace heats", heats.let_stock_users_trace_heats),
	Step("Let MCP clients connect to Foreman only", site.allow_mcp_clients),
	Step("Check the demo story", story.check_story),
]


def run(force_snapshot: bool = False) -> None:
	"""Seed the current site. Raises SeedError, naming the failed step, if anything goes wrong.

	Takes a snapshot when the seed changed something, when there is none, or when asked to.
	"""
	started = time.monotonic()
	ctx = SeedContext()
	print(f"Seeding {frappe.local.site} for {ctx.company} (today is {ctx.today.isoformat()} in New Zealand)")
	frappe.flags.mute_emails = True
	tally = run_steps(STEPS, ctx, commit=frappe.db.commit, rollback=frappe.db.rollback)
	for line in tally.summary_lines():
		print(line)
	if force_snapshot or tally.changed or not snapshot.has_snapshot():
		path = snapshot.take_snapshot()
		print(f"Snapshot saved to {path}")
	print(f"Done in {time.monotonic() - started:.0f} s")


def reset_refusal() -> str | None:
	"""Why this site must not be reset, or None. The reset replaces the whole database."""
	if not frappe.conf.get(DEMO_SITE_FLAG):
		return (
			f"{frappe.local.site} is not marked as a demo site ({DEMO_SITE_FLAG} is not set in its "
			"site config), so it will not be reset"
		)
	# No companies at all only happens mid-restore, after an interrupted reset; running it again is the fix.
	companies = (
		frappe.get_all("Company", pluck="name") if frappe.db.table_exists("Company", cached=False) else []
	)
	if companies and COMPANY not in companies:
		return f"{frappe.local.site} has no company {COMPANY}, so it will not be reset"
	return None


def reset() -> dict[str, int]:
	"""Restore the snapshot taken after the last seed and empty tables created since.

	Returns the rows deleted per DocType from those newer tables.
	"""
	started = time.monotonic()
	snapshot.restore_snapshot()
	print(f"Restored {frappe.local.site} from the seeded snapshot in {time.monotonic() - started:.0f} s")
	cleared = snapshot.clear_new_tables()
	for doctype, rows in cleared.items():
		print(f"Cleared {rows} rows from {doctype}, which is newer than the snapshot")
	return cleared


__all__ = ["DEMO_SITE_FLAG", "STEPS", "SeedError", "reset", "reset_refusal", "run"]
