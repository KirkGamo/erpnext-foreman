"""The sign-off rules in foreman/agent/actions.py: what may be proposed, signed off, discarded or undone."""

from datetime import UTC, datetime, timedelta

import pytest

from foreman.agent import actions
from foreman.agent.actions import Caps, DraftState

NOW = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)


def test_only_the_five_record_types_can_ever_be_created() -> None:
	assert actions.CREATABLE == {"Purchase Order", "Quotation", "Material Request", "Task", "Comment"}
	for doctype in ("Sales Invoice", "Payment Entry", "Stock Entry", "Journal Entry", "User", "Item"):
		assert not actions.is_creatable(doctype)


def test_payload_hash_ignores_key_order_and_sees_any_change() -> None:
	one = {"values": {"supplier": "Pacific Fasteners Ltd", "items": [{"qty": 2000, "rate": 3.12}]}}
	same = {"values": {"items": [{"rate": 3.12, "qty": 2000}], "supplier": "Pacific Fasteners Ltd"}}
	tampered = {"values": {"supplier": "Pacific Fasteners Ltd", "items": [{"qty": 2000, "rate": 0.12}]}}
	assert actions.payload_hash(one) == actions.payload_hash(same)
	assert actions.payload_hash(one) != actions.payload_hash(tampered)
	assert len(actions.payload_hash(one)) == 64


def test_proposals_expire_after_the_set_minutes() -> None:
	expires = actions.expiry(NOW, 30)
	assert expires == NOW + timedelta(minutes=30)
	assert not actions.is_expired(actions.PENDING, expires, NOW + timedelta(minutes=29))
	assert actions.is_expired(actions.PENDING, expires, NOW + timedelta(minutes=30))
	# Only a pending proposal expires; a decided one keeps its outcome.
	assert not actions.is_expired(actions.EXECUTED, expires, NOW + timedelta(hours=2))


def test_caps_refuse_too_many_lines_or_too_much_of_one_item() -> None:
	caps = Caps(max_lines=2, max_quantity=5000)
	assert actions.cap_problem([("Bolt", 2000)], caps) is None
	assert "at most 2 lines" in actions.cap_problem([("A", 1), ("B", 1), ("C", 1)], caps)
	assert "Bolt" in actions.cap_problem([("Bolt", 20_000)], caps)


def test_value_cap_refuses_a_total_over_the_limit() -> None:
	caps = Caps(max_value=10_000)
	assert actions.value_problem(7176, "$7,176.00", "$10,000.00", caps) is None
	assert "$10,000.00" in actions.value_problem(165_657.5, "$165,657.50", "$10,000.00", caps)


def test_one_proposal_per_answer_and_a_few_per_conversation() -> None:
	caps = Caps(max_per_session=3)
	assert actions.session_problem(0, 2, caps) is None
	assert "One proposal per answer" in actions.session_problem(1, 1, caps)
	assert "new conversation" in actions.session_problem(0, 3, caps)


@pytest.mark.parametrize(
	("status", "minutes", "expected"),
	[
		(actions.PENDING, 10, None),
		(actions.PENDING, -1, "expired"),
		(actions.EXPIRED, 10, "expired"),
		(actions.EXECUTED, 10, "executed"),
		(actions.DISCARDED, 10, "not_pending"),
		(actions.FAILED, 10, "not_pending"),
		(actions.DRAFT_DISCARDED, 10, "not_pending"),
		(actions.SUPERSEDED, 10, "superseded"),
		(actions.SUPERSEDED, -1, "superseded"),
	],
)
def test_confirm_refusal(status: str, minutes: int, expected: str | None) -> None:
	assert actions.confirm_refusal(status, NOW + timedelta(minutes=minutes), NOW) == expected


@pytest.mark.parametrize(
	("status", "minutes", "expected"),
	[
		(actions.PENDING, 10, None),
		(actions.PENDING, -1, "expired"),
		(actions.DISCARDED, 10, "discarded"),
		(actions.EXECUTED, 10, "not_pending"),
		(actions.FAILED, 10, "not_pending"),
		(actions.SUPERSEDED, 10, "superseded"),
	],
)
def test_discard_refusal(status: str, minutes: int, expected: str | None) -> None:
	assert actions.discard_refusal(status, NOW + timedelta(minutes=minutes), NOW) == expected


def draft(**changes: object) -> DraftState:
	values = {
		"exists": True,
		"docstatus": 0,
		"modified": NOW,
		"created_modified": NOW,
		"owner": "priya@example.com",
		"may_delete": True,
		"creation": NOW,
		"created_at": NOW,
	}
	return DraftState(**{**values, **changes})


@pytest.mark.parametrize(
	("status", "state", "expected"),
	[
		(actions.EXECUTED, draft(), None),
		(actions.DRAFT_DISCARDED, draft(), "draft_discarded"),
		(actions.PENDING, None, "not_executed"),
		(actions.EXECUTED, None, "not_executed"),
		(actions.EXECUTED, draft(exists=False), "gone"),
		# The draft was deleted and another document took its name.
		(actions.EXECUTED, draft(creation=NOW + timedelta(hours=1)), "gone"),
		(actions.EXECUTED, draft(created_at=None), "gone"),
		(actions.EXECUTED, draft(docstatus=1), "not_draft"),
		(actions.EXECUTED, draft(docstatus=2), "not_draft"),
		(actions.EXECUTED, draft(owner="kiri@example.com"), "not_owner"),
		(actions.EXECUTED, draft(modified=NOW + timedelta(minutes=1)), "changed"),
		(actions.EXECUTED, draft(created_modified=None), "changed"),
		(actions.EXECUTED, draft(may_delete=False), "no_permission"),
	],
)
def test_only_an_untouched_draft_of_ones_own_is_deleted(
	status: str, state: DraftState | None, expected: str | None
) -> None:
	assert actions.draft_refusal(status, "priya@example.com", state) == expected


def test_a_submitted_document_is_never_deleted_even_by_its_owner() -> None:
	assert actions.draft_refusal(actions.EXECUTED, "priya@example.com", draft(docstatus=1)) == "not_draft"


def test_every_draft_refusal_has_a_wire_code() -> None:
	reasons = ["not_executed", "gone", "not_draft", "not_owner", "changed", "no_permission"]
	assert {actions.DRAFT_REFUSAL_CODES[reason] for reason in reasons} == {
		"not_executed",
		"gone",
		"not_draft",
		"no_permission",
	}


def changes(before: dict, after: dict) -> list[str]:
	return actions.value_changes(
		before,
		after,
		date_words="the order date",
		money=lambda value: f"${value:,.2f}",
		day=lambda value: {"2026-12-10": "10 Dec", "2026-12-11": "11 Dec", "2026-12-12": "12 Dec"}[value],
	)


def test_a_stale_proposal_names_what_moved_as_the_docket_shows_it() -> None:
	line = {"item_code": "FAS-M20-60", "rate": 3.12, "warehouse": "Consumables Store - TRS"}
	before = {"transaction_date": "2026-12-10", "schedule_date": "2026-12-12", "items": [line]}
	assert changes(before, {**before, "items": [{**line, "rate": 3.4}]}) == [
		"FAS-M20-60 rate $3.12 is now $3.40"
	]
	# A date-only change says so, once for the document and not again per line.
	later = {
		"transaction_date": "2026-12-11",
		"schedule_date": "2026-12-12",
		"items": [{**line, "schedule_date": "2026-12-12"}],
	}
	assert changes({**before, "items": [{**line, "schedule_date": "2026-12-12"}]}, later) == [
		"the order date is now 11 Dec"
	]
	renamed = {**before, "items": [{**line, "item_name": "M20 bolt", "description": "<p>new</p>"}]}
	assert changes(
		{**before, "items": [{**line, "item_name": "M20 x 60 bolt", "description": "x"}]}, renamed
	) == [
		"FAS-M20-60 name M20 x 60 bolt is now M20 bolt",
		"the description of FAS-M20-60 has changed",
	]
	assert changes(before, {**before, "items": []}) == ["the lines have changed"]
	assert changes(before, before) == []


def test_same_figures_allows_rounding_but_not_a_change() -> None:
	shown = {
		"totals": {"net_total": 6240.0, "grand_total": 7176.0},
		"items": [{"item_code": "FAS", "rate": 3.12}],
	}
	assert actions.same_figures(
		shown,
		{
			"totals": {"net_total": 6240.001, "grand_total": 7176},
			"items": [{"item_code": "FAS", "rate": 3.12}],
		},
	)
	assert not actions.same_figures(
		shown,
		{
			"totals": {"net_total": 6240.0, "grand_total": 7176.5},
			"items": [{"item_code": "FAS", "rate": 3.12}],
		},
	)
	assert not actions.same_figures(shown, {"totals": shown["totals"], "items": []})
	assert not actions.same_figures(
		shown, {"totals": shown["totals"], "items": [{"item_code": "FAS", "rate": 3.12, "x": 1}]}
	)
	assert not actions.same_figures({"a": True}, {"a": 1})


def test_rate_and_quantity_warnings() -> None:
	assert actions.rate_differs(3.12, 3.12) is None
	assert actions.rate_differs(3.30, 3.12) is None
	assert actions.rate_differs(3.60, 3.12) == pytest.approx(15.38, abs=0.01)
	assert actions.rate_differs(2.50, 3.12) == pytest.approx(-19.87, abs=0.01)
	assert actions.rate_differs(3.0, None) is None
	assert actions.quantity_unusual(7000, [2000, 1500])
	assert not actions.quantity_unusual(2000, [2000, 1500])
	assert not actions.quantity_unusual(10_000, [])


def test_model_content_says_nothing_was_written() -> None:
	content = actions.model_content(
		action_id="act_1",
		title="Purchase order",
		summary=["Purchase order ready for sign-off for Pacific Fasteners Ltd: 1 line, total $7,176.00."],
		assumptions=["Rate $3.12 each."],
		warnings=[],
	)
	assert content["status"] == "waiting_for_sign_off"
	assert content["action"] == "act_1"
	assert "Nothing has been created" in content["note"]
	assert "never say it was created" in content["note"]
	assert content["assumed"] == ["Rate $3.12 each."]
	assert "warnings" not in content
