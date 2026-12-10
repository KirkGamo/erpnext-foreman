"""Changing a draft Foreman prepared: the arithmetic of the before-and-after docket, every refusal,
and the sign-off that refuses a draft someone changed since the docket was prepared."""

import importlib
import sys
import types
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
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
		(diff.Request("washers", rate=1.0, add=True), [], True, "ask the user for a quantity"),
		(diff.Request("washers", quantity=5), [], True, "call again with add"),
		(diff.Request("bolts", quantity=5, add=True), [BOLT], True, "already on the draft"),
		(diff.Request("bolts", remove=True, add=True), [BOLT], True, "both removes the line"),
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
	diff.check_request(diff.Request("washers", quantity=10, add=True), [], priced=True, noun="purchase order")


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
	"""A draft as far as the tool uses one: ERPNext's own recalculation on save is 15% GST."""

	def get(self, key: str, default: Any = None) -> Any:
		return getattr(self, key, default)

	def set(self, key: str, value: Any) -> None:
		setattr(self, key, value)

	def append(self, table: str, values: dict[str, Any]) -> Row:
		row = Row(name=f"new{len(self.items) + 1}", amount=0, **values)
		self.items.append(row)
		return row

	def remove(self, row: Row) -> None:
		self.items.remove(row)

	def save(self) -> None:
		self.saved = True
		for row in self.items:
			row.amount = round(float(row.qty) * float(row.get("rate") or 0), 2)
		self.net_total = sum(row.amount for row in self.items)
		tax = round(self.net_total * 0.15, 2)
		self.taxes = [Row(description="GST 15%", account_head="GST", tax_amount=tax)] if self.priced else []
		self.grand_total = self.net_total + (tax if self.priced else 0)


CREATED = datetime(2026, 12, 10, 14, 0, 0)
MODIFIED = "2026-12-10 14:00:01.000000"
ORDER = "PUR-ORD-2026-00041"


def bolt_row(**changes: Any) -> Row:
	values = {
		"name": "row1",
		"item_code": "FAS-M20-60",
		"item_name": "M20 x 60 bolt, grade 8.8",
		"qty": 2000,
		"uom": "Nos",
		"rate": 3.12,
		"amount": 6240,
		"warehouse": "Consumables Store - TRS",
	}
	return Row(**(values | changes))


def order_doc(**changes: Any) -> Doc:
	priced = changes.get("doctype", "Purchase Order") != "Material Request"
	values = {
		"doctype": "Purchase Order",
		"name": ORDER,
		"creation": CREATED,
		"modified": MODIFIED,
		"docstatus": 0,
		"status": "Draft",
		"supplier": "Pacific Fasteners Ltd",
		"company": "Tasman Ridge Structures Ltd",
		"currency": "NZD",
		"schedule_date": "2026-12-12",
		"buying_price_list": "Standard Buying",
		"items": [bolt_row()],
		"priced": priced,
		"meta": SimpleNamespace(has_field=lambda field: priced or field != "grand_total"),
	}
	doc = Doc(**(values | changes))
	doc.save()
	doc.saved = False
	return doc


def item(code: str, **changes: Any) -> dict[str, Any]:
	values = {
		"name": code,
		"item_name": f"{code} item",
		"description": f"{code} item",
		"stock_uom": "Nos",
		"lead_time_days": 2,
		"is_stock_item": True,
		"is_purchase_item": True,
		"is_sales_item": True,
		"default_warehouse": None,
		"default_supplier": None,
		"buying_cost_center": None,
		"selling_cost_center": None,
		"reorder_warehouse": None,
		"reorder_level": None,
	}
	return values | changes


def order_price(rate: float, stock_qty: float = 2000) -> Any:
	from foreman.tools.domain import OrderPrice

	return OrderPrice("PUR-ORD-2026-00031", date(2026, 11, 2), "Pacific Fasteners Ltd", stock_qty, rate)


def allowed_row(**flags: bool) -> SimpleNamespace:
	return SimpleNamespace(**({"allow_create": True, "allow_update": True} | flags))


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	installed = fake_frappe(monkeypatch)
	fake = next(installed)
	allowed = {name: allowed_row() for name in ("Purchase Order", "Quotation", "Material Request")}
	fake.local.foreman_config = replace_config(fake, allowed)
	fake.permitted = {"Purchase Order", "Item"}
	fake.writable = {"Purchase Order"}
	fake.has_permission = lambda doctype, ptype="read", **kwargs: (
		doctype in (fake.writable if ptype == "write" else fake.permitted)
	)
	fake.docs = {ORDER: order_doc()}
	# Executed Foreman Actions: the ones that created a draft, and the conversation's drafts, newest first.
	fake.created = [{"result_creation": CREATED}]
	fake.latest = [{"result_doctype": "Purchase Order", "result_name": ORDER, "result_creation": CREATED}]

	def get_all(doctype: str, filters: dict[str, Any] | None = None, **kwargs: Any) -> list[Any]:
		assert doctype == "Foreman Action"
		return fake.created if (filters or {}).get("kind") == "Create" else fake.latest

	fake.get_all = get_all
	fake.get_doc = lambda doctype, name=None: fake.docs[name]
	fake.db.exists = lambda doctype, name: name in fake.docs and fake.docs[name].doctype == doctype

	def get_value(doctype: str, name: str, fields: Any, as_dict: bool = False) -> Any:
		doc = fake.docs.get(name)
		if doc is None or doc.doctype != doctype:
			return None
		if fields == "creation":
			return doc.creation
		return SimpleNamespace(docstatus=doc.docstatus, modified=doc.modified)

	fake.db.get_value = get_value
	fake.cleared_cache: list[str] = []
	fake.clear_document_cache = lambda doctype, name: fake.cleared_cache.append(name)
	sys.modules.pop("foreman.tools.changes", None)
	module = changes()
	# What the tool reads besides the draft: items, prices, past orders and stock levels.
	fake.items = {"FAS-M20-60": item("FAS-M20-60", item_name="M20 x 60 bolt, grade 8.8")}
	fake.history: list[Any] | None = [order_price(3.12)]
	fake.prices: dict[str, tuple[float, str | None]] = {}
	fake.reorder: tuple[str | None, str | None] = (None, None)
	monkeypatch.setattr(module, "require", lambda doctype: None)
	monkeypatch.setattr(
		module, "resolve_item", lambda text, hints=None: ({"name": text.strip().upper()}, None)
	)
	monkeypatch.setattr(
		module.writes,
		"item_details",
		lambda codes, company: {c: fake.items[c] for c in codes if c in fake.items},
	)
	monkeypatch.setattr(module.writes, "recent_orders", lambda code, supplier: fake.history)
	monkeypatch.setattr(
		module.writes, "price_list_rate", lambda code, unit, price_list, today, party: fake.prices.get(code)
	)
	monkeypatch.setattr(module.writes, "reorder_check", lambda item, adding, this: fake.reorder)
	monkeypatch.setattr(module.writes, "digest", lambda doc: {"grand_total": doc.grand_total})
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


def build(**fields: Any) -> Any:
	return changes().build_change(change(**fields), ctx())


def test_the_change_is_resolved_against_the_conversation_draft(stub: types.ModuleType) -> None:
	result = build()
	assert (result.doctype, result.name, result.modified) == ("Purchase Order", ORDER, MODIFIED)
	assert result.lines == [{"op": "set", "row": "row1", "item_code": "FAS-M20-60", "qty": 2500}]
	assert result.assumptions == [f"The draft signed off last in this conversation, {ORDER}."]
	# What is signed off is the change and the draft's modified time, never the model's words.
	assert set(result.saved()) == set(changes().SAVED_KEYS)


def material_request(name: str = "MAT-MR-2026-00001", **changes: Any) -> Doc:
	values = {
		"doctype": "Material Request",
		"name": name,
		"items": [
			bolt_row(name="mr1", item_code="410UB54", item_name="410UB53.7 universal beam", qty=72, rate=None)
		],
	}
	return order_doc(**(values | changes))


def test_a_correction_goes_to_the_latest_draft_that_has_the_item(stub: types.ModuleType) -> None:
	# A purchase order for bolts, then a material request for steel: "make that 2,500 bolts" is about
	# the order, never a new line on the request.
	stub.permitted |= {"Material Request"}
	stub.docs["MAT-MR-2026-00001"] = material_request()
	stub.latest.insert(
		0,
		{
			"result_doctype": "Material Request",
			"result_name": "MAT-MR-2026-00001",
			"result_creation": CREATED,
		},
	)
	result = build(lines=[{"item": "M20 bolts", "quantity": 2500}])
	assert (result.doctype, result.name) == ("Purchase Order", ORDER)
	assert result.assumptions == [f"The latest draft in this conversation with M20 bolts, {ORDER}."]


def test_with_no_draft_holding_the_item_it_asks_which_rather_than_adding(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="No draft from this conversation has washers"):
		build(lines=[{"item": "washers", "quantity": 500}])


def test_an_item_not_on_a_named_draft_is_added_only_when_asked(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="call again with add"):
		build(document=ORDER, lines=[{"item": "FAS-M20-NUT", "quantity": 500}])


def test_a_discarded_or_replaced_draft_is_not_the_default(stub: types.ModuleType) -> None:
	# Discarded from its create receipt: the name is gone.
	del stub.docs[ORDER]
	with pytest.raises(ToolError, match="There is no draft from this conversation to change"):
		build()
	# Another document took the name since.
	stub.docs[ORDER] = order_doc(creation=datetime(2026, 12, 10, 15, 0, 0))
	with pytest.raises(ToolError, match="There is no draft from this conversation to change"):
		build()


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
		build(other=other)


def test_with_drafting_or_changing_off_the_tool_refuses(stub: types.ModuleType) -> None:
	stub.get_doc = lambda *args: pytest.fail("the draft was read")
	for flags in ({"allow_create": False}, {"allow_update": False}):
		allowed = {name: allowed_row(**flags) for name in stub.local.foreman_config.allowed_doctypes}
		stub.local.foreman_config = replace_config(stub, allowed)
		with pytest.raises(ToolError, match="not allowed to change") as refused:
			build()
		assert refused.value.refusal == "allowlist"


def test_a_type_off_in_settings_is_refused_while_others_stay_on(stub: types.ModuleType) -> None:
	allowed = dict(stub.local.foreman_config.allowed_doctypes)
	allowed["Purchase Order"] = allowed_row(allow_update=False)
	stub.local.foreman_config = replace_config(stub, allowed)
	with pytest.raises(ToolError, match="not allowed to change purchase orders") as refused:
		build()
	assert refused.value.refusal == "allowlist"


def test_no_draft_in_the_conversation_asks_which(stub: types.ModuleType) -> None:
	stub.latest = []
	with pytest.raises(ToolError, match="Ask the user which draft"):
		build()


def test_another_record_type_is_refused(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="no purchase order, quotation or material request"):
		build(document="ACC-SINV-2026-00030")


def test_an_unreadable_draft_gets_the_same_answer_as_a_missing_one(stub: types.ModuleType) -> None:
	stub.permitted = set()
	stub.get_doc = lambda *args: pytest.fail("the draft was read")
	with pytest.raises(ToolError) as unreadable:
		build(document=ORDER)
	with pytest.raises(ToolError) as missing:
		build(document="PUR-ORD-2026-00099")
	assert unreadable.value.message == missing.value.message.replace("PUR-ORD-2026-00099", ORDER)


def test_a_draft_foreman_did_not_prepare_is_refused(stub: types.ModuleType) -> None:
	stub.created = []
	with pytest.raises(ToolError, match="did not prepare"):
		build()
	# A later document that took the name of a deleted Foreman draft does not count.
	stub.created = [{"result_creation": datetime(2026, 12, 9, 9, 0, 0)}]
	with pytest.raises(ToolError, match="did not prepare"):
		build(document=ORDER)


@pytest.mark.parametrize(("docstatus", "words"), [(1, "cancel and amend it"), (2, "has been cancelled")])
def test_submitted_and_cancelled_documents_are_refused(
	stub: types.ModuleType, docstatus: int, words: str
) -> None:
	stub.docs[ORDER] = order_doc(docstatus=docstatus)
	with pytest.raises(ToolError, match=words):
		build()


def test_without_write_permission_the_change_is_refused(stub: types.ModuleType) -> None:
	stub.writable = set()
	with pytest.raises(ToolError, match="does not have permission to change") as refused:
		build()
	assert refused.value.refusal == "permission"


def test_a_change_to_what_the_draft_already_has_is_refused(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="changes nothing"):
		build(lines=[{"item": "FAS-M20-60", "quantity": 2000}])


def test_removing_the_only_line_is_refused(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="never empties a draft"):
		build(lines=[{"item": "FAS-M20-60", "remove": True}])


def test_the_same_line_twice_is_refused(stub: types.ModuleType) -> None:
	lines = [{"item": "FAS-M20-60", "quantity": 2500}, {"item": "M20 bolts", "quantity": 3000}]
	with pytest.raises(ToolError, match="named twice"):
		build(lines=lines)


def test_adding_an_item_already_on_the_draft_is_refused(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="already on the draft"):
		build(lines=[{"item": "FAS-M20-60", "quantity": 500, "add": True}])


def test_dates_go_only_where_the_document_has_them(stub: types.ModuleType) -> None:
	with pytest.raises(ToolError, match="has no validity"):
		build(lines=[], valid_days=30)
	assert build(lines=[], required_by="2026-12-20").header == {"schedule_date": "2026-12-20"}
	stub.permitted = stub.writable = {"Quotation"}
	stub.docs[ORDER] = order_doc(
		doctype="Quotation", party_name="Coastal Developments", valid_till="2026-12-24"
	)
	stub.latest[0]["result_doctype"] = "Quotation"
	with pytest.raises(ToolError, match="no required-by date"):
		build(lines=[], required_by="2026-12-20")


def test_a_material_request_takes_no_rate(stub: types.ModuleType) -> None:
	stub.permitted = stub.writable = {"Material Request"}
	stub.docs[ORDER] = order_doc(doctype="Material Request")
	stub.latest[0]["result_doctype"] = "Material Request"
	with pytest.raises(ToolError, match="has no rates"):
		build(lines=[{"item": "FAS-M20-60", "rate": 3.0}])


# Adding a line: its rate and its warehouse, found as the create tools find them.


def add_nuts(**line: Any) -> Any:
	stub_line = {"item": "FAS-M20-NUT", "quantity": 500, "add": True} | line
	return build(document=ORDER, lines=[stub_line])


def nut(**changes: Any) -> dict[str, Any]:
	return item("FAS-M20-NUT", item_name="M20 nut", **changes)


@pytest.mark.parametrize(
	("given", "prices", "history", "kind", "rate"),
	[
		(0.5, {"FAS-M20-NUT": (0.4, "Pacific Fasteners Ltd")}, [order_price(0.45)], "given", 0.5),
		(None, {"FAS-M20-NUT": (0.4, "Pacific Fasteners Ltd")}, [order_price(0.45)], "party_price", 0.4),
		(None, {"FAS-M20-NUT": (0.42, None)}, [order_price(0.45)], "last_order", 0.45),
		(None, {"FAS-M20-NUT": (0.42, None)}, [], "list_price", 0.42),
	],
)
def test_an_added_order_line_takes_its_rate_as_a_new_order_would(
	stub: types.ModuleType,
	given: float | None,
	prices: dict[str, Any],
	history: list[Any],
	kind: str,
	rate: float,
) -> None:
	stub.items["FAS-M20-NUT"] = nut()
	stub.prices = prices
	stub.history = history
	result = add_nuts(**({"rate": given} if given is not None else {}))
	assert result.lines[0]["op"] == "add"
	assert result.lines[0]["values"]["rate"] == rate
	assert result.rate_sources[0].kind == kind
	assert result.lines[0]["values"]["schedule_date"] == "2026-12-12"


def test_an_added_line_with_no_price_asks_for_the_rate(stub: types.ModuleType) -> None:
	stub.items["FAS-M20-NUT"] = nut()
	stub.history = []
	with pytest.raises(ToolError, match="Ask the user for the rate"):
		add_nuts()


def test_an_added_line_goes_where_the_draft_s_lines_go_and_says_why(stub: types.ModuleType) -> None:
	stub.items["FAS-M20-NUT"] = nut(default_warehouse="Raw Steel Yard - TRS")
	stub.prices = {"FAS-M20-NUT": (0.4, "Pacific Fasteners Ltd")}
	result = add_nuts()
	assert result.lines[0]["values"]["warehouse"] == "Consumables Store - TRS"
	assert "FAS-M20-NUT goes to Consumables Store - TRS, as the draft's other lines do." in result.assumptions


def test_without_a_shared_warehouse_an_added_line_takes_the_item_default(stub: types.ModuleType) -> None:
	doc = stub.docs[ORDER]
	doc.items.append(
		bolt_row(name="row2", item_code="PL-10", item_name="Plate", warehouse="Raw Steel Yard - TRS")
	)
	stub.items["FAS-M20-NUT"] = nut(default_warehouse="Consumables Store - TRS")
	stub.prices = {"FAS-M20-NUT": (0.4, "Pacific Fasteners Ltd")}
	result = add_nuts()
	assert result.lines[0]["values"]["warehouse"] == "Consumables Store - TRS"
	assert "FAS-M20-NUT goes to Consumables Store - TRS, the item's default warehouse." in result.assumptions
	assert not any("other lines" in line for line in result.assumptions)


def test_without_any_warehouse_an_added_stock_line_asks_which(stub: types.ModuleType) -> None:
	stub.docs[ORDER].items[0].warehouse = None
	stub.items["FAS-M20-NUT"] = nut()
	stub.prices = {"FAS-M20-NUT": (0.4, "Pacific Fasteners Ltd")}
	with pytest.raises(ToolError, match="Ask the user which warehouse"):
		add_nuts()


def test_an_added_line_must_be_bought_in_for_an_order(stub: types.ModuleType) -> None:
	stub.items["FAS-M20-NUT"] = nut(is_purchase_item=False)
	with pytest.raises(ToolError, match="not bought in"):
		add_nuts()


# Quantities and rates on lines already on the draft.


def test_a_rate_far_from_the_last_order_is_warned(stub: types.ModuleType) -> None:
	result = build(lines=[{"item": "FAS-M20-60", "rate": 4.5}])
	assert result.lines == [{"op": "set", "row": "row1", "item_code": "FAS-M20-60", "rate": 4.5}]
	assert result.given_rates == {"FAS-M20-60": 4.5}
	assert len(result.warnings) == 1
	assert "above the last order from Pacific Fasteners Ltd" in result.warnings[0]


def test_an_unusual_quantity_is_warned_as_on_a_new_order(stub: types.ModuleType) -> None:
	stub.history = [order_price(3.12, 2000), order_price(3.12, 1500)]
	result = build(lines=[{"item": "FAS-M20-60", "quantity": 20000}])
	assert any("more than three times the largest of the last 2 orders" in w for w in result.warnings)
	assert not build().warnings


def test_the_reorder_check_runs_for_a_changed_order_quantity(stub: types.ModuleType) -> None:
	stub.reorder = (None, "This order brings projected stock above the reorder level.")
	assert build().notes == ["This order brings projected stock above the reorder level."]
	stub.reorder = ("Still below the reorder level.", None)
	assert build().warnings == ["Still below the reorder level."]


def two_line_order(stub: types.ModuleType) -> None:
	stub.docs[ORDER] = order_doc(
		items=[
			bolt_row(),
			bolt_row(name="row2", item_code="FAS-M20-NUT", item_name="M20 nut", qty=2000, rate=0.45),
		]
	)


def test_removing_a_line_keeps_the_others(stub: types.ModuleType) -> None:
	two_line_order(stub)
	result = build(lines=[{"item": "FAS-M20-NUT", "remove": True}])
	assert result.lines == [{"op": "remove", "row": "row2", "item_code": "FAS-M20-NUT"}]


# The dry run and the docket.


def test_the_dry_run_rolls_back_and_the_docket_shows_before_and_after(stub: types.ModuleType) -> None:
	two_line_order(stub)
	stub.items["FAS-M20-WSH"] = item("FAS-M20-WSH", item_name="M20 washer")
	stub.prices = {"FAS-M20-WSH": (0.2, "Pacific Fasteners Ltd")}
	lines = [
		{"item": "FAS-M20-60", "quantity": 2500},
		{"item": "FAS-M20-NUT", "remove": True},
		{"item": "FAS-M20-WSH", "quantity": 2500, "add": True},
	]
	module = changes()
	result = module.build_change(change(lines=lines), ctx())
	copy_of = stub.docs[ORDER]
	run = module.dry_run(result)
	assert stub.db.calls[-2:] == [
		("savepoint", "foreman_change_proposal"),
		("rollback", "foreman_change_proposal"),
	]
	assert stub.cleared_cache == [ORDER]
	assert copy_of.saved  # saved inside the savepoint, which was rolled back
	docket = module.preview(result, run, "a" * 64, date(2026, 12, 10))
	rows = docket["items"]["rows"]
	assert [(row["code"], row["change"]) for row in rows] == [
		("FAS-M20-60", "changed"),
		("FAS-M20-NUT", "removed"),
		("FAS-M20-WSH", "added"),
	]
	assert rows[0]["previous"] == {"qty": 2000, "amount": 6240}
	assert docket["totals"][-1] == {
		"label": "Total",
		"value": 9545.0,
		"previous": 8211.0,
		"type": "currency",
		"emphasis": True,
	}
	assert docket["kind"] == "update" and docket["primary_label"] == "Update draft purchase order"
	assert docket["target"]["name"] == ORDER
	assert any(line.startswith("Rate $0.20 for FAS-M20-WSH") for line in docket["assumptions"])


def test_a_rate_erpnext_did_not_keep_is_said_without_guessing_why(stub: types.ModuleType) -> None:
	module = changes()
	result = module.build_change(change(lines=[{"item": "FAS-M20-60", "rate": 3.0}]), ctx())
	original = stub.docs[ORDER].save

	def save_keeping_the_rate() -> None:
		stub.docs[ORDER].items[0].rate = 3.12
		original()

	stub.docs[ORDER].save = save_keeping_the_rate
	run = module.dry_run(result)
	docket = module.preview(result, run, "a" * 64, date(2026, 12, 10))
	assert "ERPNext kept the rate for FAS-M20-60 at $3.12, not the $3.00 asked for." in docket["warnings"]


def test_apply_renumbers_lines_and_moves_every_date(stub: types.ModuleType) -> None:
	two_line_order(stub)
	module = changes()
	result = module.build_change(
		change(lines=[{"item": "FAS-M20-60", "remove": True}], required_by="2026-12-20"), ctx()
	)
	doc = module.apply(result, stub.docs[ORDER])
	assert [(row.item_code, row.idx, row.schedule_date) for row in doc.items] == [
		("FAS-M20-NUT", 1, "2026-12-20")
	]
	assert doc.schedule_date == "2026-12-20" and doc.saved


def test_a_quotation_line_rate_and_an_added_line_use_the_selling_price(stub: types.ModuleType) -> None:
	stub.permitted = stub.writable = {"Quotation", "Item"}
	stub.docs[ORDER] = order_doc(
		doctype="Quotation",
		party_name="Coastal Developments Ltd",
		selling_price_list="Standard Selling",
		valid_till="2026-12-24",
		items=[bolt_row(item_code="PF-18", item_name="Portal frame", qty=12, rate=11950)],
	)
	stub.latest[0]["result_doctype"] = "Quotation"
	stub.items["SVC-DELIVERY"] = item("SVC-DELIVERY", is_stock_item=False)
	stub.prices = {"PF-18": (11950, None), "SVC-DELIVERY": (650, None)}
	result = build(
		lines=[{"item": "PF-18", "rate": 13500}, {"item": "SVC-DELIVERY", "quantity": 1, "add": True}],
		valid_days=21,
	)
	assert result.lines[0] == {"op": "set", "row": "row1", "item_code": "PF-18", "rate": 13500}
	assert result.lines[1]["values"]["rate"] == 650 and "warehouse" not in result.lines[1]["values"]
	assert result.rate_sources[0].kind == "list_price"
	assert any("above the Standard Selling price" in w for w in result.warnings)
	assert result.header == {"valid_till": "2026-12-31"}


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
	stub.docs[ORDER] = order_doc(modified="2026-12-10 14:05:00.000000")
	stub.get_doc = lambda *args: pytest.fail("the draft was loaded to change")
	with pytest.raises(writes_module().Changed, match="Someone changed PUR-ORD-2026-00041"):
		changes().execute(row, ctx(), None)
	assert ("savepoint", "foreman_change") not in stub.db.calls


@pytest.mark.parametrize(("docstatus", "words"), [(1, "no longer a draft"), (2, "no longer a draft")])
def test_a_draft_submitted_or_cancelled_since_the_docket_is_refused(
	stub: types.ModuleType, docstatus: int, words: str
) -> None:
	row = pending_row(stub)
	stub.docs[ORDER] = order_doc(docstatus=docstatus)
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
