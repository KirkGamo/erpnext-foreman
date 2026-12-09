from datetime import UTC, datetime

from foreman.demo.manifest import age_in_days, doctypes_to_clear, dump_manifest, load_manifest


def test_manifest_round_trips() -> None:
	taken_at = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
	tables, when = load_manifest(dump_manifest(["tabItem", "tabBOM", "__global_search"], taken_at))
	assert tables == {"tabItem", "tabBOM", "__global_search"}
	assert when == taken_at


def test_only_doctype_tables_newer_than_the_snapshot_are_cleared() -> None:
	snapshot = {"tabItem", "tabBOM", "__Auth"}
	current = ["tabItem", "tabBOM", "__Auth", "tabReset Probe", "__new_internal", "tabForeman Session"]
	assert doctypes_to_clear(current, snapshot) == ["Foreman Session", "Reset Probe"]
	assert doctypes_to_clear(sorted(snapshot), snapshot) == []


def test_snapshot_age() -> None:
	taken_at = datetime(2026, 12, 1, tzinfo=UTC)
	assert age_in_days(taken_at, datetime(2026, 12, 10, 12, tzinfo=UTC)) == 9.5
