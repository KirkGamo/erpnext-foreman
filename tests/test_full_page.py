"""The full-page view: the Desk page the app ships, and its row in the Foreman sidebar."""

import importlib
import json
import sys
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from foreman import hooks

PAGE = Path(hooks.__file__).parent / "foreman" / "page" / "foreman"


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	monkeypatch.setitem(sys.modules, "frappe", types.ModuleType("frappe"))
	before = set(sys.modules)
	monkeypatch.delitem(sys.modules, "foreman.demo.steps.site", raising=False)
	yield importlib.import_module("foreman.demo.steps.site")
	for name in set(sys.modules) - before:
		sys.modules.pop(name, None)


def test_the_page_is_for_foreman_users_and_opens_in_the_foreman_sidebar() -> None:
	page = json.loads((PAGE / "foreman.json").read_text(encoding="utf-8"))
	assert page["doctype"] == "Page"
	assert page["name"] == page["page_name"] == "foreman"
	assert page["module"] == "Foreman"
	assert page["standard"] == "Yes"
	assert [row["role"] for row in page["roles"]] == ["Foreman User"]
	# A system page opens in no sidebar; this one belongs to the Foreman module's.
	assert not page["system_page"]
	assert (PAGE / "__init__.py").is_file()
	assert (PAGE.parent / "__init__.py").is_file()


def test_the_page_script_only_hands_over_to_the_bundle() -> None:
	# Desk caches page scripts in the browser; anything that changes lives in the bundle.
	script = (PAGE / "foreman.js").read_text(encoding="utf-8")
	assert 'frappe.pages["foreman"].on_page_load' in script
	assert "foreman.show_page(wrapper)" in script


BASE = [
	{"key": "Link|Workspace|Tasman Ridge||", "link_type": "Workspace", "link_to": "Tasman Ridge"},
	{"key": "Link|DocType|Foreman Action||", "link_type": "DocType", "link_to": "Foreman Action"},
]


def test_conversations_come_straight_after_home(site: types.ModuleType) -> None:
	rows = site.sidebar_rows(BASE, with_records=False)
	assert rows[0]["label"] == "Home"
	assert rows[1] == {
		"added": 1,
		"type": "Link",
		"label": "Conversations",
		"link_type": "Page",
		"link_to": "foreman",
	}


def test_the_modules_own_page_row_is_reused_when_it_has_one(site: types.ModuleType) -> None:
	base = [*BASE, {"key": "Link|Page|foreman||", "link_type": "Page", "link_to": "foreman"}]
	rows = site.sidebar_rows(base, with_records=True)
	assert rows[1] == {"key": "Link|Page|foreman||", "label": "Conversations", "hidden": 0, "child": 0}
	assert sum(1 for row in rows if row.get("link_to") == "foreman") == 0


def test_the_usage_dashboard_shows_in_the_sidebar_for_system_managers_only(site: types.ModuleType) -> None:
	key = "Link|Workspace|Foreman usage||"
	base = [*BASE, {"key": key, "link_type": "Workspace", "link_to": "Foreman usage"}]
	row = {"key": key, "label": "Usage dashboard"}
	everyone = site.sidebar_rows(base, with_records=False)
	managers = site.sidebar_rows(base, with_records=True)
	assert {**row, "hidden": 1, "child": 0} in everyone
	section = next(index for index, item in enumerate(managers) if item.get("type") == "Section Break")
	assert managers[section + 1] == {**row, "hidden": 0, "child": 1}
