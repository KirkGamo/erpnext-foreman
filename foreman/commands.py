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


REPLAY_KEY = "foreman_replay"


@click.command("foreman-replay")
@click.argument("state", type=click.Choice(["on", "off", "status"]))
@pass_context
def foreman_replay(context, state: str) -> None:
	"""Answer the demo prompts from the committed script (on), go back to the model (off), or say
	which is in use (status). Tools still run against the site; only the model's words are scripted."""
	from frappe.installer import update_site_config

	from foreman.defaults import DEFAULT_PROVIDER, SCRIPTED
	from foreman.settings import SETTINGS

	site = get_site(context)
	frappe.init(site)
	frappe.connect()
	try:
		settings = frappe.get_single(SETTINGS)
		saved = frappe.conf.get(REPLAY_KEY)
		if state == "status":
			if saved:
				click.echo(f"Replay is on for {site}: new conversations answer from the script.")
			else:
				click.echo(f"Replay is off for {site}: Foreman uses the {settings.provider} provider.")
			return
		if state == "on":
			if not saved:
				previous = {"provider": settings.provider or DEFAULT_PROVIDER, "model": settings.model or ""}
				update_site_config(REPLAY_KEY, previous)
			settings.provider, settings.model = SCRIPTED, ""
		else:
			previous = saved if isinstance(saved, dict) else {}
			settings.provider = previous.get("provider") or DEFAULT_PROVIDER
			settings.model = previous.get("model") or ""
			update_site_config(REPLAY_KEY, "None")
		settings.save()
		frappe.db.commit()
		if state == "on":
			click.echo(
				f"Replay is on for {site}. New conversations answer the demo prompts from the script; "
				"a conversation already open keeps its model, so start a new one. Workers pick this up "
				"within a minute. Each replayed question is logged to logs/foreman.log."
			)
		else:
			click.echo(
				f"Replay is off for {site}. New conversations use the {settings.provider} provider; "
				"start a new one to leave replay."
			)
	finally:
		frappe.destroy()


commands = [foreman_seed, foreman_reset, foreman_replay]
