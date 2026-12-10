"""`foreman.boot` against a stand-in for the frappe names it uses."""

import importlib
import sys
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from foreman import hooks


@pytest.fixture
def boot(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	fake = types.ModuleType("frappe")
	fake.workspaces = set()
	fake.db = types.SimpleNamespace(
		exists=lambda doctype, name: doctype == "Workspace" and name in fake.workspaces
	)
	fake.session = types.SimpleNamespace(user="accounts@example.com")
	fake.get_roles = lambda user: ["Accounts User", "All"]
	monkeypatch.setitem(sys.modules, "frappe", fake)
	for name in ("foreman.boot", "foreman.access", "foreman.settings", "foreman.demo.steps.site"):
		monkeypatch.delitem(sys.modules, name, raising=False)
	before = set(sys.modules)
	module = importlib.import_module("foreman.boot")
	yield module
	# Modules imported against the stand-in must not outlive it.
	for name in set(sys.modules) - before:
		sys.modules.pop(name, None)


def _bootinfo() -> dict:
	[tile] = hooks.add_to_apps_screen
	return {
		"app_data": [
			{"app_name": "erpnext", "app_title": "ERPNext", "app_logo_url": "/assets/erpnext/logo.svg"},
			{"app_name": "foreman", "app_title": tile["title"], "app_logo_url": tile["logo"]},
		]
	}


def test_a_demo_site_shows_the_home_app_with_the_company_mark_and_name(boot: types.ModuleType) -> None:
	sys.modules["frappe"].workspaces.add("Tasman Ridge")
	bootinfo = _bootinfo()
	boot.extend_bootinfo(bootinfo)
	erpnext, foreman = bootinfo["app_data"]
	assert foreman["app_logo_url"] == "/assets/foreman/images/tasman-ridge-mark.svg"
	assert foreman["app_title"] == "Tasman Ridge"
	assert erpnext == _bootinfo()["app_data"][0]
	# The assistant's own boot data is still only for users who may use it.
	assert "foreman" not in bootinfo


def test_a_site_without_the_demo_keeps_foremans_name_and_mark(boot: types.ModuleType) -> None:
	bootinfo = _bootinfo()
	boot.extend_bootinfo(bootinfo)
	assert bootinfo == _bootinfo()
	assert bootinfo["app_data"][1]["app_logo_url"] == "/assets/foreman/images/foreman-mark.svg"


def test_the_company_mark_ships_with_the_app(boot: types.ModuleType) -> None:
	site = importlib.import_module("foreman.demo.steps.site")
	asset = site.MARK.removeprefix("/assets/foreman/")
	assert asset == "images/tasman-ridge-mark.svg"
	assert (Path(hooks.__file__).parent / "public" / asset).is_file()
	assert boot.APP == hooks.add_to_apps_screen[0]["name"]
