"""Which tables a reset must empty, and how old a snapshot is. No Frappe imports."""

import json
from datetime import datetime

# Frappe stores each DocType's rows in a table named "tab" + the DocType name.
TABLE_PREFIX = "tab"

# A snapshot older than this has story dates (overdue invoices, late projects) that have drifted.
STALE_AFTER_DAYS = 7


def dump_manifest(tables: list[str], taken_at: datetime) -> str:
	return json.dumps({"taken_at": taken_at.isoformat(), "tables": sorted(tables)}, indent=1)


def load_manifest(text: str) -> tuple[set[str], datetime]:
	data = json.loads(text)
	return set(data["tables"]), datetime.fromisoformat(data["taken_at"])


def doctypes_to_clear(current_tables: list[str], snapshot_tables: set[str]) -> list[str]:
	"""DocTypes whose table appeared after the snapshot.

	Restoring a dump re-creates only the tables it holds, so a table created later keeps its rows.
	Tables that do not belong to a DocType are left alone.
	"""
	return sorted(
		table.removeprefix(TABLE_PREFIX)
		for table in current_tables
		if table not in snapshot_tables and table.startswith(TABLE_PREFIX)
	)


def age_in_days(taken_at: datetime, now: datetime) -> float:
	return (now - taken_at).total_seconds() / 86400
