"""Changing a draft Foreman prepared: the arithmetic of the before-and-after docket, every refusal,
and the sign-off that refuses a draft someone changed since the docket was prepared."""

import importlib
import sys
import types
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest

from foreman.agent import actions
from foreman.agent.tooling import ToolError
from foreman.tools import diff
from foreman.tools.inputs import ProposeDraftChangesInput
from tests.test_writes_stubbed import ctx, fake_frappe

BOLT = diff.Line("row1", "FAS-M20-60", "M20 x 60 bolt, grade 8.8", 2000, "ea", 3.12, 6240)
NUT = diff.Line("row2", "FAS-M20-NUT", "M20 nut", 2000, "ea", 0.45, 900)
PLATE = diff.Line("row3", "PL-10", "Plate 10 mm", 4, "sheet", 410, 1640)


# The arithmetic and wording, without Frappe.


def test_a_changed_line_shows_its_figures_before_and_after() -> None:
	after = [replace(BOLT, qty=2500, amount=7800), NUT]
	rows, unchanged = diff.line_rows([BOLT, NUT], after, set(), priced=True)
	assert rows == [
		{
			"item": "M20 x 60 bolt, grade 8.8",
			"code": "FAS-M20-60",
			"unit": "ea",
			"qty": 2500.0,
			"rate": 3.12,
			"amount": 7800.0,
			"change": "changed",
			"previous": {"qty": 2000, "amount": 6240},
		}
	]
	assert unchanged == 1


def test_added_and_removed_lines_are_marked_and_keep_the_draft_order() -> None:
	washer = diff.Line("row9", "FAS-M20-WSH", "M20 washer", 2000, "ea", 0.2, 400)
	rows, unchanged = diff.line_rows([BOLT, NUT, PLATE], [BOLT, PLATE, washer], {"row2"}, priced=True)
	assert [(row["code"], row["change"]) for row in rows] == [
		("FAS-M20-NUT", "removed"),
		("FAS-M20-WSH", "added"),
	]
	# A removed line shows what it had; neither carries earlier figures.
	assert rows[0]["qty"] == 2000 and rows[0]["amount"] == 900
	assert "previous" not in rows[0] and "previous" not in rows[1]
	assert unchanged == 2


def test_a_material_request_compares_quantities_only() -> None:
	before = diff.Line("row1", "FAS-M20-60", "M20 bolt", 500, "ea")
	rows, _ = diff.line_rows([before], [replace(before, qty=800)], set(), priced=False)
	assert rows[0]["previous"] == {"qty": 500}
	assert set(rows[0]) == {"item", "code", "unit", "qty", "change", "previous"}


def test_a_rate_change_within_tolerance_is_no_change() -> None:
	rows, unchanged = diff.line_rows([BOLT], [replace(BOLT, rate=3.1200001)], set(), priced=True)
	assert rows == [] and unchanged == 1


def test_totals_pair_by_label_and_the_grand_total_comes_last() -> None:
	before = [("Subtotal", 6240.0), ("GST 15%", 936.0), ("Total", 7176.0)]
	after = [("Subtotal", 7800.0), ("GST 15%", 1170.0), ("Total", 8970.0)]
	assert diff.total_rows(before, after) == [
		{"label": "Subtotal", "value": 7800.0, "previous": 6240.0, "type": "currency"},
		{"label": "GST 15%", "value": 1170.0, "previous": 936.0, "type": "currency"},
		{"label": "Total", "value": 8970.0, "previous": 7176.0, "type": "currency", "emphasis": True},
	]


def test_a_tax_line_on_one_side_only_is_zero_on_the_other() -> None:
	before = [("Subtotal", 100.0), ("Freight", 20.0), ("Total", 120.0)]
	after = [("Subtotal", 100.0), ("GST 15%", 15.0), ("Total", 115.0)]
	rows = diff.total_rows(before, after)
	assert [(row["label"], row["previous"], row["value"]) for row in rows] == [
		("Subtotal", 100.0, 100.0),
		("GST 15%", 0.0, 15.0),
		("Freight", 20.0, 0.0),
		("Total", 120.0, 115.0),
	]
	assert diff.total_rows(before, []) == []


def test_the_model_reads_each_change_in_words() -> None:
	rows = [
		{"code": "FAS-M20-60", "unit": "ea", "qty": 2500, "rate": 3.5, "change": "changed"}
		| {"previous": {"qty": 2000, "rate": 3.12}},
		{"code": "FAS-M20-WSH", "unit": "ea", "qty": 2000, "change": "added"},
		{"code": "FAS-M20-NUT", "unit": "ea", "qty": 2000, "change": "removed"},
	]
	words = diff.describe(rows, "NZD")
	assert words[0] == "FAS-M20-60 from 2,000 ea to 2,500 ea"
	assert words[1].startswith("FAS-M20-60 rate from $3.12")
	assert words[2] == "FAS-M20-WSH added, 2,000 ea"
	assert words[3] == "FAS-M20-NUT removed"


def test_lines_are_matched_by_code_or_loose_words() -> None:
	assert diff.match_lines("FAS-M20-60", [BOLT, NUT]) == [BOLT]
	assert diff.match_lines("M20 bolts", [BOLT, PLATE]) == [BOLT]
	assert diff.match_lines("FAS-M16-60", [BOLT, PLATE]) == []


@pytest.mark.parametrize(
	("request_", "found", "priced", "words"),
	[
		(diff.Request("bolts"), [BOLT], True, "gives no new quantity or rate"),
		(diff.Request("bolts", quantity=5, remove=True), [BOLT], True, "both removes the line"),
		(diff.Request("bolts", rate=3.0), [BOLT], False, "has no rates"),
		(diff.Request("bolts", quantity=5), [BOLT, replace(BOLT, row="row7")], True, "is on 2 lines"),
		(diff.Request("washers", remove=True), [], True, "nothing to remove"),
		(diff.Request("washers", rate=1.0), [], True, "ask the user for a quantity"),
	],
)
def test_a_line_change_foreman_will_not_make_is_refused(
	request_: diff.Request, found: list[diff.Line], priced: bool, words: str
) -> None:
	with pytest.raises(ToolError, match=words):
		diff.check_request(request_, found, priced=priced, noun="material request")


def test_a_line_change_that_makes_sense_passes() -> None:
	diff.check_request(diff.Request("bolts", quantity=2500), [BOLT], priced=True, noun="purchase order")
	diff.check_request(diff.Request("bolts", remove=True), [BOLT], priced=True, noun="purchase order")
	diff.check_request(diff.Request("washers", quantity=10), [], priced=True, noun="purchase order")


def test_the_last_line_is_never_removed() -> None:
	with pytest.raises(ToolError, match="never empties a draft"):
		diff.check_remaining([BOLT, NUT], {"row1", "row2"}, 0, "purchase order")
	diff.check_remaining([BOLT, NUT], {"row1"}, 0, "purchase order")
	diff.check_remaining([BOLT], {"row1"}, 1, "purchase order")


@pytest.mark.parametrize(
	("asked", "words"),
	[
		("Change the supplier to Steel & Tube", "another supplier or customer"),
		("move it to another customer", "another supplier or customer"),
		("drop the GST", "taxes"),
		("take the taxes off", "taxes"),
		("make it in AUD currency", "currency"),
		("put it under another company", "another company"),
		("use the PO naming series", "naming series"),
		("submit it", "never submits"),
		("approve the order", "never submits"),
		("cancel it", "never submits"),
		("change the payment terms", "only the quantities, rates and lines"),
	],
)
def test_changes_foreman_does_not_make_are_refused_with_what_to_do_in_erpnext(asked: str, words: str) -> None:
	message = diff.unsupported_message(asked)
	assert words in message
	assert "ERPNext" in message


# The tool against a stand-in `frappe`.


class Row(SimpleNamespace):
	def get(self, key: str, default: Any = None) -> Any:
		return getattr(self, key, default)


class Doc(SimpleNamespace):
	def get(self, key: str, default: Any = None) -> Any:
		return getattr(self, key, default)


CREATED = datetime(2026, 12, 10, 14, 0, 0)
MODIFIED = "2026-12-10 14:00:01.000000"


def order_doc(**changes: Any) -> Doc:
	values = {
		"doctype": "Purchase Order",
		"name": "PUR-ORD-2026-00041",
		"creation": CREATED,
		"modified": MODIFIED,
		"docstatus": 0,
		"supplier": "Pacific Fasteners Ltd",
		"company": "Tasman Ridge Structures Ltd",
		"currency": "NZD",
		"schedule_date": "2026-12-12",
		"items": [
			Row(
				name="row1",
				item_code="FAS-M20-60",
				item_name="M20 x 60 bolt, grade 8.8",
				qty=2000,
				uom="Nos",
				rate=3.12,
				amount=6240,
			)
		],
		"meta": SimpleNamespace(has_field=lambda field: True),
	}
	return Doc(**(values | changes))


def allowed_row(**flags: bool) -> SimpleNamespace:
	return SimpleNamespace(**({"allow_create": True, "allow_update": True} | flags))


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	installed = fake_frappe(monkeypatch)
	fake = next(installed)
	allowed = {name: allowed_row() for name in ("Purchase Order", "Quotation", "Material Request")}
	fake.local.foreman_config = replace_config(fake, allowed)
	fake.permitted = {"Purchase Order"}
	fake.writable = {"Purchase Order"}
	fake.has_permission = lambda doctype, ptype="read", **kwargs: (
		doctype in (fake.writable if ptype == "write" else fake.permitted)
	)
	fake.doc = order_doc()
	# Executed Foreman Actions: the ones that created a draft, and the conversation's latest draft.
	fake.created = [{"result_creation": CREATED}]
	fake.latest = [{"result_doctype": "Purchase Order", "result_name": "PUR-ORD-2026-00041"}]

	def get_all(doctype: str, filters: dict[str, Any] | None = None, **kwargs: Any) -> list[Any]:
		assert doctype == "Foreman Action"
		return fake.created if (filters or {}).get("kind") == "Create" else fake.latest

	fake.get_all = get_all
	fake.get_doc = lambda doctype, name=None: fake.doc
	fake.db.exists = lambda doctype, name: doctype == fake.doc.doctype and name == fake.doc.name

	def get_value(doctype: str, name: str, fields: Any, as_dict: bool = False) -> Any:
		if name != fake.doc.name:
			return None
		return SimpleNamespace(docstatus=fake.doc.docstatus, modified=fake.doc.modified)

	fake.db.get_value = get_value
	sys.modules.pop("foreman.tools.changes", None)
	yield fake
	sys.modules.pop("foreman.tools.changes", None)
	next(installed, None)


def replace_config(fake: types.ModuleType, allowed: dict[str, SimpleNamespace]) -> Any:
	current = fake.local.foreman_config
	return SimpleNamespace(**(vars(current) | {"allowed_doctypes": allowed}))


def changes() -> types.ModuleType:
	return importlib.import_module("foreman.tools.changes")


def change(**fields: Any) -> ProposeDraftChangesInput:
	return ProposeDraftChangesInput.model_validate(
		{"lines": [{"item": "FAS-M20-60", "quantity": 2500}]} | fields
	)


def test_the_change_is_resolved_against_the_conversation_draft(stub: types.ModuleType) -> None:
	result = changes().build_change(change(), ctx())
	assert (result.doctype, result.name, result.modified) == (
		"Purchase Order",
		"PUR-ORD-2026-00041",
		MODIFIED,
	)
	assert result.lines == [{"op": "set", "row": "row1", "item_code": "FAS-M20-60", "qty": 2500}]
	assert result.assumptions == ["The draft signed off last in this conversation, PUR-ORD-2026-00041."]
	# What is signed off is the change and the draft's modified time, never the model's words.
	assert set(result.saved()) == set(changes().SAVED_KEYS)


@pytest.mark.parametrize(
	("other", "words"),
	[
		("change the supplier", "another supplier"),
		("remove the GST", "taxes"),
		("submit it", "never submits"),
	],
)
def test_unsupported_changes_are_refused_before_anything_is_read(
	stub: types.ModuleType, other: str, words: str
) -> None:
	stub.get_doc = lambda *args: pytest.fail("the draft was read")
	with pytest.raises(ToolError, match=words):
		changes().build_change(change(other=other), ctx())


def test_with_drafting_or_changing_off_the_tool_refuses(stub: types.ModuleType) -> None:
	stub.get_doc = lambda *args: pytest.fail("the draft was read")
	for flags in ({"allow_create": False}, {"allow_update": False}):
		allowed = {name: allowed_row(**flags) for name in stub.local.foreman_config.allowed_doctypes}
		stub.local.foreman_config = replace_config(stub, allowed)
		with pytest.raises(ToolError, match="not allowed to change"):
			changes().build_change(change(), ctx())


def test_a_type_off_in_settings_is_refused_while_others_stay_on(stub: types.ModuleType) -> None:
	allowed = dict(stub.local.foreman_config.allowed_doctypes)
	allowed["Purchase Order"] = allowed_row(allow_update=False)
	stub.local.foreman_config = replace_config(stub, allowed)
	with pytest.raises(ToolError, match="not allowed to change purchase orders"):
		changes().build_change(change(), ctx())


def test_no_draft_in_the_conversation_asks_which(stub: types.ModuleType) -> None:
	stub.latest = []
	with pytest.raises(ToolError, match="Ask the user which draft"):
		changes().build_change(change(), ctx())


def test_another_record_type_is_refused(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="no purchase order, quotation or material request"):
		changes().build_change(change(document="ACC-SINV-2026-00030"), ctx())


def test_without_read_permission_nothing_is_read(stub: types.ModuleType) -> None:
	stub.permitted = set()
	stub.get_doc = lambda *args: pytest.fail("the draft was read")
	with pytest.raises(ToolError, match="does not have access"):
		changes().build_change(change(document="PUR-ORD-2026-00041"), ctx())


def test_a_draft_foreman_did_not_prepare_is_refused(stub: types.ModuleType) -> None:
	stub.created = []
	with pytest.raises(ToolError, match="did not prepare"):
		changes().build_change(change(), ctx())
	# A later document that took the name of a deleted Foreman draft does not count.
	stub.created = [{"result_creation": datetime(2026, 12, 9, 9, 0, 0)}]
	with pytest.raises(ToolError, match="did not prepare"):
		changes().build_change(change(), ctx())


@pytest.mark.parametrize(("docstatus", "words"), [(1, "cancel and amend it"), (2, "has been cancelled")])
def test_submitted_and_cancelled_documents_are_refused(
	stub: types.ModuleType, docstatus: int, words: str
) -> None:
	stub.doc = order_doc(docstatus=docstatus)
	with pytest.raises(ToolError, match=words):
		changes().build_change(change(), ctx())


def test_without_write_permission_the_change_is_refused(stub: types.ModuleType) -> None:
	stub.writable = set()
	with pytest.raises(ToolError, match="does not have permission to change"):
		changes().build_change(change(), ctx())


def test_a_change_to_what_the_draft_already_has_is_refused(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="changes nothing"):
		changes().build_change(change(lines=[{"item": "FAS-M20-60", "quantity": 2000}]), ctx())


def test_removing_the_only_line_is_refused(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="never empties a draft"):
		changes().build_change(change(lines=[{"item": "FAS-M20-60", "remove": True}]), ctx())


def test_the_same_line_twice_is_refused(stub: types.ModuleType) -> None:
	lines = [{"item": "FAS-M20-60", "quantity": 2500}, {"item": "M20 bolts", "quantity": 3000}]
	with pytest.raises(ToolError, match="named twice"):
		changes().build_change(change(lines=lines), ctx())


def test_dates_go_only_where_the_document_has_them(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="has no validity"):
		changes().build_change(change(lines=[], valid_days=30), ctx())
	result = changes().build_change(change(lines=[], required_by="2026-12-20"), ctx())
	assert result.header == {"schedule_date": "2026-12-20"}
	stub.permitted = stub.writable = {"Quotation"}
	stub.doc = order_doc(doctype="Quotation", party_name="Coastal Developments", valid_till="2026-12-24")
	stub.latest = [{"result_doctype": "Quotation", "result_name": "PUR-ORD-2026-00041"}]
	with pytest.raises(ToolError, match="no required-by date"):
		changes().build_change(change(lines=[], required_by="2026-12-20"), ctx())


def test_a_material_request_takes_no_rate(stub: types.ModuleType) -> None:
	stub.permitted = stub.writable = {"Material Request"}
	stub.doc = order_doc(doctype="Material Request", meta=SimpleNamespace(has_field=lambda field: False))
	stub.latest = [{"result_doctype": "Material Request", "result_name": "PUR-ORD-2026-00041"}]
	with pytest.raises(ToolError, match="has no rates"):
		changes().build_change(change(lines=[{"item": "FAS-M20-60", "rate": 3.0}]), ctx())


# Signing off: the draft must be the one the docket was prepared from.


def pending_row(stub: types.ModuleType, **saved: Any) -> SimpleNamespace:
	from foreman.codec import dumps

	payload = {
		"tool": "propose_draft_changes",
		"input": {"lines": [{"item": "FAS-M20-60", "quantity": 2500}]},
		"doctype": "Purchase Order",
		"name": "PUR-ORD-2026-00041",
		"modified": MODIFIED,
		"lines": [{"op": "set", "row": "row1", "item_code": "FAS-M20-60", "qty": 2500}],
		"header": {},
	} | saved
	digest = actions.payload_hash({key: payload[key] for key in changes().SAVED_KEYS})
	return SimpleNamespace(
		payload=dumps(payload), payload_hash=digest, tool_name="propose_draft_changes", kind="Update"
	)


def writes_module() -> types.ModuleType:
	# The module `changes` uses: an earlier test may have left another on the `foreman.tools` package.
	return changes().writes


def test_a_draft_modified_since_the_docket_is_refused_and_nothing_is_saved(stub: types.ModuleType) -> None:
	row = pending_row(stub)
	stub.doc = order_doc(modified="2026-12-10 14:05:00.000000")
	stub.get_doc = lambda *args: pytest.fail("the draft was loaded to change")
	with pytest.raises(writes_module().Changed, match="Someone changed PUR-ORD-2026-00041"):
		changes().execute(row, ctx(), None)
	assert ("savepoint", "foreman_change") not in stub.db.calls


@pytest.mark.parametrize(("docstatus", "words"), [(1, "no longer a draft"), (2, "no longer a draft")])
def test_a_draft_submitted_or_cancelled_since_the_docket_is_refused(
	stub: types.ModuleType, docstatus: int, words: str
) -> None:
	row = pending_row(stub)
	stub.doc = order_doc(docstatus=docstatus)
	with pytest.raises(writes_module().Changed, match=words):
		changes().execute(row, ctx(), None)


def test_a_deleted_draft_is_refused(stub: types.ModuleType) -> None:
	row = pending_row(stub, name="PUR-ORD-2026-00099")
	with pytest.raises(writes_module().Changed, match="no longer exists"):
		changes().execute(row, ctx(), None)


def test_a_stored_change_that_does_not_match_its_hash_is_refused(stub: types.ModuleType) -> None:
	row = pending_row(stub)
	row.payload_hash = "0" * 64
	with pytest.raises(writes_module().Changed, match="does not match"):
		changes().execute(row, ctx(), None)


def test_the_tool_never_has_a_confirming_or_submitting_name() -> None:
	from foreman.tools.inputs import TOOL_DEFS

	names = [tool.name for tool in TOOL_DEFS]
	assert "propose_draft_changes" in names
	description = next(tool.description for tool in TOOL_DEFS if tool.name == "propose_draft_changes")
	assert "stays a draft" in description
