"""A database snapshot of the seeded site, and restoring it for rehearsals.

The snapshot lives in the site's private folder, which is on the `sites` volume, so it survives
container restarts and image rebuilds (but not `down -v`). It is kept apart from
`private/backups`, where Frappe prunes old scheduled backups. Beside the dump, a manifest records
which tables existed when it was taken.
"""

import os
from datetime import UTC, datetime

import frappe
from frappe.database.mariadb.setup_db import import_db_from_sql
from frappe.query_builder.functions import Count
from frappe.utils.backups import new_backup

from foreman.demo.manifest import doctypes_to_clear, dump_manifest, load_manifest

SNAPSHOT_FOLDER = "foreman-snapshot"
SNAPSHOT_FILE = "seeded.sql.gz"
MANIFEST_FILE = "seeded.tables.json"


def snapshot_path() -> str:
	return frappe.get_site_path("private", SNAPSHOT_FOLDER, SNAPSHOT_FILE)


def manifest_path() -> str:
	return frappe.get_site_path("private", SNAPSHOT_FOLDER, MANIFEST_FILE)


def has_snapshot() -> bool:
	return os.path.isfile(snapshot_path()) and os.path.isfile(manifest_path())


def take_snapshot() -> str:
	"""Dump the site's database to the snapshot file, replacing any earlier one."""
	path = snapshot_path()
	os.makedirs(os.path.dirname(path), exist_ok=True)
	tables = frappe.db.get_tables(cached=False)
	partial = path + ".partial.sql.gz"
	new_backup(ignore_files=True, ignore_conf=True, backup_path_db=partial, force=True)
	os.replace(partial, path)
	with open(manifest_path(), "w", encoding="utf-8") as manifest:
		manifest.write(dump_manifest(tables, datetime.now(UTC)))
	return path


def snapshot_taken_at() -> datetime:
	with open(manifest_path(), encoding="utf-8") as manifest:
		return load_manifest(manifest.read())[1]


def restore_snapshot() -> None:
	"""Load the snapshot into the site's database with the site's own credentials.

	A full `bench restore` drops and re-creates the database, which needs the MariaDB root
	password; the dump already drops and re-creates every table it holds, so importing it as the
	site user is enough. Tables it does not hold are emptied by `clear_new_tables`.
	"""
	if not has_snapshot():
		raise FileNotFoundError(
			f"No snapshot at {snapshot_path()}. Take one with: bench --site <site> foreman-seed --snapshot"
		)
	# The import runs in a separate mariadb client that drops every table. Any table this connection
	# has read in its open transaction (the reset guard reads Company) holds a metadata lock that
	# would block that drop forever, so end the transaction first.
	frappe.db.rollback()
	import_db_from_sql(source_sql=snapshot_path())
	frappe.clear_cache()


def clear_new_tables() -> dict[str, int]:
	"""Delete every row from tables created after the snapshot. Returns rows deleted per DocType."""
	with open(manifest_path(), encoding="utf-8") as manifest:
		snapshot_tables = load_manifest(manifest.read())[0]
	cleared = {}
	for doctype in doctypes_to_clear(frappe.db.get_tables(cached=False), snapshot_tables):
		table = frappe.qb.DocType(doctype)
		rows = frappe.qb.from_(table).select(Count("*")).run()[0][0]
		frappe.qb.from_(table).delete().run()
		cleared[doctype] = rows
	frappe.db.commit()
	return cleared
