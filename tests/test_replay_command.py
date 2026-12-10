"""`bench foreman-replay` and replay in the settings, against a stand-in `frappe`: replay lives only in
site config, so turning it on or off never touches Foreman Settings, and a reset cannot split it."""

import importlib
import logging
import sys
import types
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from foreman.agent.replay import switch

SITE = "demo.test"
# Modules that import the stand-in `frappe`, imported afresh for each test.
STUBBED = ("foreman.commands", "foreman.settings", "foreman.clients")


class Site:
	"""The parts of a site the command and the settings read: its config and Foreman Settings."""

	def __init__(self, provider: str = "gemini", replay: Any = None) -> None:
		self.conf: dict[str, Any] = {} if replay is None else {"foreman_replay": replay}
		self.provider = provider
		self.writes: list[tuple[str, Any]] = []
		self.saved = False
		self.echoed: list[str] = []

	def update_site_config(self, key: str, value: Any) -> None:
		self.writes.append((key, value))
		if value == "None":
			self.conf.pop(key, None)
		else:
			self.conf[key] = value


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[Site]:
	state = Site()
	fake = types.ModuleType("frappe")
	# The cached copy a web process holds: it never sees a switch. Replay must not read it.
	fake.conf = SimpleNamespace(get=lambda key, default=None: default)
	fake.init = lambda site: None
	fake.connect = lambda: None
	fake.destroy = lambda: None
	fake.db = SimpleNamespace(get_single_value=lambda doctype, field: state.provider)
	fake.utils = SimpleNamespace(cint=lambda value: int(value or 0), flt=lambda value: float(value or 0))
	fake._dict = dict
	fake.logger = lambda *args, **kwargs: logging.getLogger("foreman-test")
	fake.session = SimpleNamespace(user="priya@example.com")
	fake.get_roles = lambda user=None: ["Purchase User"]

	def get_single(doctype: str) -> SimpleNamespace:
		return SimpleNamespace(
			provider=state.provider,
			model="",
			enabled=1,
			effort="low",
			base_url="",
			anthropic_fallbacks=0,
			max_tool_rounds=0,
			turn_timeout_seconds=0,
			max_turn_tokens=0,
			messages_per_hour=0,
			action_expiry_minutes=0,
			allowed_doctypes=[],
			allowed_reports=[],
			get=lambda field: None,
			get_password=lambda field, raise_exception=False: "a-test-key",
			save=lambda: setattr(state, "saved", True),
		)

	fake.get_single = get_single
	commands = types.ModuleType("frappe.commands")
	commands.get_site = lambda context: SITE
	commands.pass_context = lambda function: function
	# Click is bench's, not this package's: the decorators pass the function through.
	click = types.ModuleType("click")
	click.command = click.argument = click.option = lambda *args, **kwargs: lambda function: function
	click.Choice = lambda choices: choices
	click.echo = state.echoed.append
	click.ClickException = Exception
	monkeypatch.setitem(sys.modules, "click", click)
	installer = types.ModuleType("frappe.installer")
	installer.update_site_config = state.update_site_config
	# site_config.json as it is on disk now.
	config_module = types.ModuleType("frappe.config")
	config_module.get_site_config = lambda: dict(state.conf)
	fake.commands, fake.installer, fake.config = commands, installer, config_module
	monkeypatch.setitem(sys.modules, "frappe.config", config_module)
	monkeypatch.setitem(sys.modules, "frappe", fake)
	monkeypatch.setitem(sys.modules, "frappe.commands", commands)
	monkeypatch.setitem(sys.modules, "frappe.installer", installer)
	for name in STUBBED:
		monkeypatch.delitem(sys.modules, name, raising=False)
	yield state
	for name in STUBBED:
		sys.modules.pop(name, None)


def bench(site: Site, state: str) -> str:
	command = importlib.import_module("foreman.commands").foreman_replay
	command({}, state)
	return site.echoed[-1]


def test_on_sets_site_config_only(site: Site) -> None:
	assert "Replay is on" in bench(site, "on")
	assert site.writes == [("foreman_replay", 1)]
	assert not site.saved


def test_on_twice_changes_nothing(site: Site) -> None:
	site.conf["foreman_replay"] = 1
	assert "already on" in bench(site, "on")
	assert site.writes == []


def test_off_when_never_on_is_a_no_op_with_a_message(site: Site) -> None:
	assert "Replay was not on" in bench(site, "off")
	assert site.writes == []
	assert not site.saved


def test_off_removes_the_key_and_leaves_the_provider(site: Site) -> None:
	site.conf["foreman_replay"] = 1
	assert "Replay is off for demo.test. New conversations use the gemini provider" in bench(site, "off")
	assert site.writes == [("foreman_replay", "None")]
	assert site.provider == "gemini"
	assert not site.saved


def test_status_reports_the_site_config_and_the_settings_provider(site: Site) -> None:
	off = bench(site, "status")
	assert "Replay is off" in off and "not set" in off and "Foreman Settings provider: gemini" in off
	site.conf["foreman_replay"] = 1
	on = bench(site, "status")
	assert "Replay is on" in on and "is set" in on and "use the demo script" in on
	assert site.writes == []


def test_status_flags_a_scripted_provider_left_in_the_settings(site: Site) -> None:
	site.provider = "scripted"
	assert "Warning: Foreman Settings names the scripted provider" in bench(site, "status")
	assert "Warning" not in switch("status", SITE, False, "gemini").message


def test_replay_overrides_the_settings_without_changing_them(site: Site) -> None:
	settings = importlib.import_module("foreman.settings")
	assert (settings.load_config().provider, settings.load_config().model) == (
		"gemini",
		"gemini-3.5-flash-lite",
	)
	site.conf["foreman_replay"] = 1
	config = settings.load_config()
	assert (config.provider, config.model, config.settings_provider) == ("scripted", "replay", "gemini")
	assert config.configured
	assert not site.saved


def test_a_turn_accepted_on_either_side_of_the_switch_can_still_run(site: Site) -> None:
	settings = importlib.import_module("foreman.settings")
	site.conf["foreman_replay"] = 1
	on = settings.load_config()
	# A Gemini conversation accepted just before replay went on still has its key.
	assert on.can_run("gemini", "gemini-3.5-flash-lite")
	assert on.can_run("scripted", "replay")
	del site.conf["foreman_replay"]
	off = settings.load_config()
	assert off.can_run("scripted", "replay")
	assert not off.can_run("anthropic", "claude-opus-5-5")
	site.provider = "anthropic"
	assert not settings.load_config().can_run("gemini", "gemini-3.5-flash-lite")


def test_the_worker_builds_what_was_accepted_whatever_it_reads_now(site: Site) -> None:
	settings = importlib.import_module("foreman.settings")
	clients = importlib.import_module("foreman.clients")
	site.conf["foreman_replay"] = 1
	on = settings.load_config()
	# Accepted for Gemini a moment before the switch: still Gemini, never "not set up".
	assert not isinstance(
		clients.build_client("gemini", "gemini-3.5-flash-lite", on), clients.UnavailableClient
	)
	del site.conf["foreman_replay"]
	off = settings.load_config()
	# Accepted for replay a moment before it went off: still the replay script.
	assert not isinstance(clients.build_client("scripted", "replay", off), clients.UnavailableClient)
