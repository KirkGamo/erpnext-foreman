"""A database snapshot of the seeded site, and restoring it for rehearsals.

The snapshot lives in the site's private folder, which is on the `sites` volume, so it survives
container restarts and image rebuilds (but not `down -v`). It is kept apart from
`private/backups`, where Frappe prunes old scheduled backups.
"""

import os
import time

import frappe
from frappe.database.mariadb.setup_db import import_db_from_sql
from frappe.utils.backups import new_backup

SNAPSHOT_FOLDER = "foreman-snapshot"
SNAPSHOT_FILE = "seeded.sql.gz"


def snapshot_path() -> str:
	return frappe.get_site_path("private", SNAPSHOT_FOLDER, SNAPSHOT_FILE)


def has_snapshot() -> bool:
	return os.path.isfile(snapshot_path())


def take_snapshot() -> str:
	"""Dump the site's database to the snapshot file, replacing any earlier one."""
	path = snapshot_path()
	os.makedirs(os.path.dirname(path), exist_ok=True)
	partial = path + ".partial.sql.gz"
	new_backup(ignore_files=True, ignore_conf=True, backup_path_db=partial, force=True)
	os.replace(partial, path)
	return path


def restore_snapshot() -> float:
	"""Load the snapshot into the site's database with the site's own credentials.

	A full `bench restore` drops and re-creates the database, which needs the MariaDB root
	password; the dump already drops and re-creates every table it holds, so importing it as the
	site user is enough. Returns the seconds it took.
	"""
	path = snapshot_path()
	if not os.path.isfile(path):
		raise FileNotFoundError(
			f"No snapshot at {path}. Run the seed first: bench --site <site> foreman-seed"
		)
	started = time.monotonic()
	import_db_from_sql(source_sql=path)
	frappe.clear_cache()
	return time.monotonic() - started
