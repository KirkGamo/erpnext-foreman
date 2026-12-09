"""Bench commands for the demo site. Frappe finds them through this module's `commands` list."""

import sys
import time
import traceback

import click
import frappe
from frappe.commands import get_site, pass_context


@click.command("foreman-seed")
@pass_context
def foreman_seed(context) -> None:
	"""Seed the Tasman Ridge demo data (safe to run again) and snapshot the result."""
	from foreman.demo import seed

	site = get_site(context)
	frappe.init(site)
	frappe.connect()
	try:
		seed.run()
	except seed.SeedError as error:
		traceback.print_exception(error.__cause__ or error, file=sys.stderr)
		raise click.ClickException(frappe.utils.strip_html_tags(str(error))) from error
	finally:
		frappe.destroy()


@click.command("foreman-reset")
@click.option(
	"--skip-migrate",
	is_flag=True,
	help="Do not migrate after restoring. Faster, but only safe if the app code has not changed since the seed.",
)
@pass_context
def foreman_reset(context, skip_migrate: bool = False) -> None:
	"""Restore the snapshot taken after the last seed, then migrate."""
	from frappe.migrate import SiteMigration

	from foreman.demo import seed

	site = get_site(context)
	started = time.monotonic()
	frappe.init(site)
	frappe.connect()
	try:
		seed.reset()
	except FileNotFoundError as error:
		raise click.ClickException(str(error)) from error
	finally:
		frappe.destroy()
	# The snapshot may predate the current code; migrating brings its schema up to date.
	if not skip_migrate:
		SiteMigration(skip_search_index=True).run(site=site)
	click.echo(f"Reset {site} in {time.monotonic() - started:.0f} s")


commands = [foreman_seed, foreman_reset]
