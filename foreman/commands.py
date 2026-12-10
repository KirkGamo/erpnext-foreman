"""Bench commands for the demo site. Frappe finds them through this module's `commands` list."""

import sys
import time
import traceback
from datetime import UTC, datetime

import click
import frappe
from frappe.commands import get_site, pass_context


@click.command("foreman-seed")
@click.option("--snapshot", is_flag=True, help="Take a fresh snapshot even if the seed changed nothing.")
@pass_context
def foreman_seed(context, snapshot: bool = False) -> None:
	"""Seed the Tasman Ridge demo data (safe to run again) and snapshot the result."""
	from foreman.demo import seed

	site = get_site(context)
	frappe.init(site)
	frappe.connect()
	try:
		seed.run(force_snapshot=snapshot)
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
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
@pass_context
def foreman_reset(context, skip_migrate: bool = False, yes: bool = False) -> None:
	"""Replace the database with the snapshot taken after the last seed, then migrate."""
	from frappe.migrate import SiteMigration

	from foreman.demo import seed, snapshot
	from foreman.demo.manifest import STALE_AFTER_DAYS, age_in_days

	site = get_site(context)
	started = time.monotonic()
	frappe.init(site)
	frappe.connect()
	try:
		if refusal := seed.reset_refusal():
			raise click.ClickException(refusal)
		if not snapshot.has_snapshot():
			raise click.ClickException(
				f"No snapshot for {site}. Take one with: bench --site {site} foreman-seed --snapshot"
			)
		taken_at = snapshot.snapshot_taken_at()
		age = age_in_days(taken_at, datetime.now(UTC))
		click.echo(f"Snapshot taken {taken_at:%Y-%m-%d %H:%M} UTC, {age:.1f} days ago")
		if age > STALE_AFTER_DAYS:
			click.secho(
				f"Warning: the snapshot is more than {STALE_AFTER_DAYS} days old, so overdue invoices and "
				"late projects have drifted. Re-seed a fresh site for current dates.",
				fg="yellow",
			)
		if not yes:
			click.confirm(f"Replace everything in {site} with the snapshot?", abort=True)
		seed.reset()
	finally:
		frappe.destroy()
	# The snapshot may predate the current code; migrating brings its schema up to date.
	if not skip_migrate:
		SiteMigration(skip_search_index=True).run(site=site)
	click.echo(f"Reset {site} in {time.monotonic() - started:.0f} s")


@click.command("foreman-replay")
@click.argument("state", type=click.Choice(["on", "off", "status"]))
@pass_context
def foreman_replay(context, state: str) -> None:
	"""Answer the demo prompts from the committed script (on), go back to the model (off), or say
	which is in use (status). Tools still run against the site; only the model's words are scripted.
	Replay is kept in site config only, so it survives foreman-reset and foreman-seed unchanged."""
	from frappe.installer import update_site_config

	from foreman.agent.replay import switch
	from foreman.defaults import DEFAULT_PROVIDER, REPLAY_KEY
	from foreman.settings import SETTINGS, replay_on

	site = get_site(context)
	frappe.init(site)
	frappe.connect()
	try:
		provider = frappe.db.get_single_value(SETTINGS, "provider") or DEFAULT_PROVIDER
		decided = switch(state, site, replay_on(), provider)
		if decided.turn_on is not None:
			update_site_config(REPLAY_KEY, 1 if decided.turn_on else "None")
		click.echo(decided.message)
	finally:
		frappe.destroy()


@click.command("foreman-import-d365")
@click.argument("entity", type=click.Choice(["customers", "vendors", "products"]))
@click.argument("path", required=False)
@click.option(
	"--map",
	"map_path",
	help="Mapping file from D365 codes to ERPNext values. Defaults to the one beside the samples.",
)
@click.option("--commit", is_flag=True, help="Write the records. Without it nothing is written.")
@pass_context
def foreman_import_d365(context, entity: str, path: str | None, map_path: str | None, commit: bool) -> None:
	"""Load a D365 data-entity export (Customers V3, Vendors V2 or Released products V2) from CSV.

	A dry run unless --commit is given: it checks every row against the site and reports what would
	be created, updated and rejected. With no PATH it loads the bundled sample for ENTITY."""
	from pathlib import Path

	from foreman.demo.d365 import writer
	from foreman.demo.d365.csvfile import ExportError
	from foreman.demo.d365.entities import ENTITIES
	from foreman.demo.d365.mapping import SAMPLE_MAPPING, SAMPLES, MappingError, read_mapping
	from foreman.demo.d365.report import format_report

	chosen = ENTITIES[entity]
	export = Path(path).resolve() if path else SAMPLES / chosen.sample_name
	mapping_path = Path(map_path).resolve() if map_path else SAMPLE_MAPPING
	for given in (export, mapping_path):
		if not given.is_file():
			raise click.ClickException(f"There is no file at {given}.")
	if not path:
		click.echo(f"No file given; loading the sample {export}")
	site = get_site(context)
	frappe.init(site)
	frappe.connect()
	try:
		mapping = read_mapping(mapping_path)
		report = writer.run(chosen, export, mapping, commit=commit)
	except (ExportError, MappingError, writer.LoadError) as error:
		raise click.ClickException(str(error)) from error
	finally:
		frappe.destroy()
	click.echo(format_report(report), nl=False)
	if report.failure:
		sys.exit(1)


commands = [foreman_seed, foreman_reset, foreman_replay, foreman_import_d365]
