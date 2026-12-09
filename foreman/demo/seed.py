"""Seed the demo site with Tasman Ridge Structures Ltd, and reset it to the seeded snapshot.

Run it with `bench --site <site> foreman-seed` (or `bench --site <site> execute foreman.demo.seed.run`).
Each step creates only what is missing and commits, so the seed can be run again at any time; a
second run reports that nothing changed. After a run that changed something, the database is
snapshotted so `foreman-reset` can return to this state in seconds.

The transactions package adds its steps to the end of STEPS.
"""

import time

import frappe

from foreman.demo import snapshot
from foreman.demo.context import SeedContext
from foreman.demo.data.company import COMPANY
from foreman.demo.runner import SeedError, Step, Tally, run_steps
from foreman.demo.steps import masters, production, setup, users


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
	Step("Create cost centres", setup.create_cost_centres),
	Step("Create warehouses", setup.create_warehouses),
	Step("Create GST templates", setup.create_gst_templates),
	Step("Create the opening balances account", setup.create_opening_account),
	Step("Create units, groups and territories", masters.create_groups),
	Step("Create payment terms", masters.create_payment_terms),
	Step("Create suppliers", masters.create_suppliers),
	Step("Create customers", masters.create_customers),
	Step("Create items", masters.create_items),
	Step("Create price lists", masters.create_prices),
	Step("Post opening stock", production.post_opening_stock),
	Step("Create workstations and operations", production.create_workstations),
	Step("Create bills of materials", production.create_boms),
	Step("Create users", users.create_users),
]


def run() -> None:
	"""Seed the current site. Raises SeedError, naming the failed step, if anything goes wrong."""
	started = time.monotonic()
	ctx = SeedContext()
	print(f"Seeding {frappe.local.site} for {ctx.company} (today is {ctx.today.isoformat()} in New Zealand)")
	frappe.flags.mute_emails = True
	tally = run_steps(STEPS, ctx, commit=frappe.db.commit, rollback=frappe.db.rollback)
	for line in tally.summary_lines():
		print(line)
	if tally.changed or not snapshot.has_snapshot():
		path = snapshot.take_snapshot()
		print(f"Snapshot saved to {path}")
	print(f"Done in {time.monotonic() - started:.0f} s")


def reset() -> None:
	"""Restore the snapshot taken after the last seed."""
	seconds = snapshot.restore_snapshot()
	print(f"Restored {frappe.local.site} from the seeded snapshot in {seconds:.0f} s")


__all__ = ["STEPS", "SeedError", "reset", "run"]
