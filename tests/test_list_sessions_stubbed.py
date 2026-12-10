"""`list_sessions` against a stand-in `frappe`: only the caller's own conversations, a page at a time,
with whether each is closed and how many proposals still wait for sign-off."""

import importlib
import types
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.test_writes_stubbed import stub  # noqa: F401  (pytest fixture)

USER = "kiri@example.com"
NOW = datetime.now(UTC)


def row(**fields: Any) -> types.SimpleNamespace:
	return types.SimpleNamespace(**fields)


def session_row(name: str, **fields: Any) -> types.SimpleNamespace:
	values = {
		"name": name,
		"title": f"About {name}",
		"last_message_at": None,
		"provider": "gemini",
		"model": "m",
		"tools_fingerprint": "fp",
		"turn_count": 1,
	}
	return row(**(values | fields))


@pytest.fixture
def api(stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
	fake = stub
	fake.session = types.SimpleNamespace(user=USER)
	fake.queries = []
	fake.sessions = []
	fake.actions = []

	def get_all(doctype: str, **kwargs: Any) -> list[Any]:
		fake.queries.append((doctype, kwargs))
		if doctype == "Foreman Chat Session":
			start = kwargs["limit_start"]
			return fake.sessions[start : start + kwargs["limit_page_length"]]
		return list(fake.actions)

	fake.get_all = get_all
	module = importlib.import_module("foreman.api")
	monkeypatch.setattr(module, "_require_foreman_user", lambda: None)
	monkeypatch.setattr(module, "from_db", lambda value: value)
	config = types.SimpleNamespace(
		provider="gemini", model="m", limits=types.SimpleNamespace(max_session_turns=40)
	)
	monkeypatch.setattr(module, "load_config", lambda: config)
	monkeypatch.setattr(module, "get_registry", lambda: types.SimpleNamespace(fingerprint=lambda: "fp"))
	return module


def test_only_the_callers_sessions_are_asked_for_newest_first(api: Any) -> None:
	fake = api.frappe
	fake.sessions = [session_row("ses_a", last_message_at=NOW)]
	answer = api.list_sessions()
	doctype, query = fake.queries[0]
	assert doctype == "Foreman Chat Session"
	assert query["filters"] == {"user": USER}
	assert query["order_by"] == "last_message_at desc, name desc"
	assert answer["ok"] is True
	assert answer["sessions"][0]["session"] == "ses_a"
	assert answer["sessions"][0]["title"] == "About ses_a"
	assert answer["sessions"][0]["last_message_at"] == api.iso_utc(NOW)
	# Proposals are counted for the caller's own rows and these sessions only.
	_, actions = fake.queries[1]
	assert actions["filters"] == {"user": USER, "session": ["in", ["ses_a"]], "status": "Pending"}


def test_pages_say_whether_there_is_more(api: Any) -> None:
	fake = api.frappe
	fake.sessions = [session_row(f"ses_{index}") for index in range(5)]
	first = api.list_sessions(start=0, page_length=2)
	assert [s["session"] for s in first["sessions"]] == ["ses_0", "ses_1"]
	assert first["more"] is True
	last = api.list_sessions(start=4, page_length=2)
	assert [s["session"] for s in last["sessions"]] == ["ses_4"]
	assert last["more"] is False


def test_page_length_is_capped_and_start_cannot_go_negative(api: Any) -> None:
	fake = api.frappe
	api.list_sessions(start=-3, page_length=500)
	_, query = fake.queries[0]
	assert query["limit_start"] == 0
	assert query["limit_page_length"] == api.MAX_PAGE_LENGTH + 1


def test_waiting_proposals_are_counted_and_expired_ones_are_not(api: Any) -> None:
	fake = api.frappe
	fake.sessions = [session_row("ses_a"), session_row("ses_b")]
	fake.actions = [
		row(session="ses_a", expires_at=NOW + timedelta(minutes=10)),
		row(session="ses_a", expires_at=NOW + timedelta(minutes=20)),
		row(session="ses_b", expires_at=NOW - timedelta(minutes=1)),
	]
	sessions = api.list_sessions()["sessions"]
	assert [s["pending_actions"] for s in sessions] == [2, 0]


def test_closed_conversations_say_why_and_offer_no_sign_off(api: Any) -> None:
	fake = api.frappe
	fake.sessions = [
		session_row("ses_full", turn_count=40),
		session_row("ses_changed", model="older"),
		session_row("ses_open"),
	]
	fake.actions = [
		row(session="ses_full", expires_at=None),
		row(session="ses_changed", expires_at=None),
	]
	sessions = {s["session"]: s for s in api.list_sessions()["sessions"]}
	assert sessions["ses_full"]["closed_reason"] == "session_full"
	# A full conversation can still sign off what it proposed; a closed one cannot.
	assert sessions["ses_full"]["pending_actions"] == 1
	assert sessions["ses_changed"]["closed_reason"] == "session_closed"
	assert sessions["ses_changed"]["pending_actions"] == 0
	assert sessions["ses_open"]["closed_reason"] is None


def test_no_sessions_reads_no_actions(api: Any) -> None:
	fake = api.frappe
	assert api.list_sessions() == {"ok": True, "sessions": [], "more": False}
	assert [doctype for doctype, _ in fake.queries] == ["Foreman Chat Session"]
