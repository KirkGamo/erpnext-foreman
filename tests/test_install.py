"""`foreman.install` against a stand-in for the frappe names it uses."""

import importlib
import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from foreman import hooks

SETTINGS_MODULE = "frappe.core.doctype.system_settings.system_settings"
SWITCH_OFF = "foreman.install.switch_off_frappe_mcp"


class FakeSite:
	"""System Settings as stored in Singles, and what was written to it."""

	def __init__(self, stored: dict[str, Any], has_field: bool = True) -> None:
		self.stored = stored
		self.has_field = has_field
		self.writes: list[tuple[str, str, Any]] = []
		self.cache_cleared = 0


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[types.ModuleType, FakeSite]]:
	site = FakeSite({})
	fake = types.ModuleType("frappe")

	def get_meta(doctype: str) -> types.SimpleNamespace:
		assert doctype == "System Settings"
		return types.SimpleNamespace(has_field=lambda field: site.has_field and field == "enable_mcp")

	def get_singles_dict(doctype: str) -> dict[str, Any]:
		assert doctype == "System Settings"
		return dict(site.stored)

	def set_single_value(doctype: str, field: str, value: Any) -> None:
		site.writes.append((doctype, field, value))
		site.stored[field] = str(value)

	def clear_cache() -> None:
		site.cache_cleared += 1

	fake.get_meta = get_meta
	fake.db = types.SimpleNamespace(get_singles_dict=get_singles_dict, set_single_value=set_single_value)
	settings_module = types.ModuleType(SETTINGS_MODULE)
	settings_module.clear_system_settings_cache = clear_cache
	monkeypatch.setitem(sys.modules, "frappe", fake)
	parts = SETTINGS_MODULE.split(".")
	for depth in range(2, len(parts)):
		monkeypatch.setitem(sys.modules, ".".join(parts[:depth]), types.ModuleType(".".join(parts[:depth])))
	monkeypatch.setitem(sys.modules, SETTINGS_MODULE, settings_module)
	monkeypatch.delitem(sys.modules, "foreman.install", raising=False)
	module = importlib.import_module("foreman.install")
	yield module, site
	sys.modules.pop("foreman.install", None)


def test_an_install_with_frappe_mcp_on_switches_it_off_and_says_so(
	install: tuple[types.ModuleType, FakeSite], capsys: pytest.CaptureFixture[str]
) -> None:
	module, site = install
	site.stored.update({"enable_mcp": "1", "time_zone": "Pacific/Auckland"})
	module.switch_off_frappe_mcp()
	assert site.writes == [("System Settings", "enable_mcp", 0)]
	assert site.cache_cleared == 1
	out = capsys.readouterr().out
	assert out == module.FRAPPE_MCP_OFF_MESSAGE + "\n"
	assert "Enable MCP" in out and "docs/mcp.md" in out


def test_no_stored_value_counts_as_on_because_the_field_defaults_to_on(
	install: tuple[types.ModuleType, FakeSite], capsys: pytest.CaptureFixture[str]
) -> None:
	module, site = install
	module.switch_off_frappe_mcp()
	assert site.writes == [("System Settings", "enable_mcp", 0)]
	assert capsys.readouterr().out == module.FRAPPE_MCP_OFF_MESSAGE + "\n"


def test_already_off_writes_nothing_and_says_nothing(
	install: tuple[types.ModuleType, FakeSite], capsys: pytest.CaptureFixture[str]
) -> None:
	module, site = install
	site.stored["enable_mcp"] = "0"
	module.switch_off_frappe_mcp()
	module.switch_off_frappe_mcp()
	assert site.writes == []
	assert site.cache_cleared == 0
	assert capsys.readouterr().out == ""


def test_a_second_run_after_switching_off_writes_nothing(
	install: tuple[types.ModuleType, FakeSite], capsys: pytest.CaptureFixture[str]
) -> None:
	module, site = install
	site.stored["enable_mcp"] = "1"
	module.switch_off_frappe_mcp()
	module.switch_off_frappe_mcp()
	assert len(site.writes) == 1
	assert capsys.readouterr().out.count(module.FRAPPE_MCP_OFF_MESSAGE) == 1


def test_a_frappe_without_the_field_is_left_alone(
	install: tuple[types.ModuleType, FakeSite], capsys: pytest.CaptureFixture[str]
) -> None:
	module, site = install
	site.has_field = False
	site.stored["enable_mcp"] = "1"
	module.switch_off_frappe_mcp()
	assert site.writes == []
	assert capsys.readouterr().out == ""


def _registered(hook: object) -> list[str]:
	return [hook] if isinstance(hook, str) else list(hook)


def test_install_hook_registers_the_switch_and_nothing_runs_it_again() -> None:
	assert _registered(hooks.after_install) == ["foreman.settings.ensure_defaults", SWITCH_OFF]
	for name in ("after_migrate", "before_migrate", "after_sync", "after_app_install"):
		assert SWITCH_OFF not in _registered(getattr(hooks, name, []))
	# An administrator who turns it back on is not overruled on save or by a patch.
	assert "System Settings" not in getattr(hooks, "doc_events", {})
	patches = Path(__file__).resolve().parent.parent / "foreman" / "patches.txt"
	assert "mcp" not in patches.read_text(encoding="utf-8")
