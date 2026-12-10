"""The write tools against a stand-in `frappe`: permission first, the hard list, the always-undone dry
run, and the sign-off that refuses anything different from what the user saw."""

import importlib
import sys
import types
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from foreman.agent import actions
from foreman.agent.actions import Caps
from foreman.agent.tooling import ToolContext, ToolError, UserContext

MODULES = (
	"foreman.tools.writes",
	"foreman.tools.base",
	"foreman.store",
	"foreman.settings",
	"foreman.access",
	"foreman.times",
	"foreman.realtime",
	"foreman.api",
	"foreman.context",
	"foreman.tools.registry",
	"foreman.tools.manufacturing",
	"foreman.tools.projects",
	"foreman.tools.purchasing",
	"foreman.tools.receivables",
	"foreman.tools.records",
	"foreman.tools.reports",
	"foreman.tools.stock",
)


class FakeDb:
	def __init__(self) -> None:
		self.calls: list[tuple[str, Any]] = []
		self.counts: dict[str, int] = {}

	def count(self, doctype: str, filters: dict[str, Any]) -> int:
		key = "turn" if "turn" in filters else "session"
		return self.counts.get(key, 0)

	def savepoint(self, name: str) -> None:
		self.calls.append(("savepoint", name))

	def rollback(self, save_point: str | None = None) -> None:
		self.calls.append(("rollback", save_point))

	def release_savepoint(self, name: str) -> None:
		self.calls.append(("release", name))


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	yield from fake_frappe(monkeypatch)


def fake_frappe(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
	"""Install the stand-in `frappe` and drop the modules that import it; shared with other files."""
	fake = types.ModuleType("frappe")
	fake._ = lambda text, *args, **kwargs: text
	fake.db = FakeDb()
	fake.allowed = {"Purchase Order", "Quotation", "Material Request", "Task", "Comment", "Sales Invoice"}
	fake.permitted: set[str] = set()
	fake.has_permission = lambda doctype, ptype="read", **kwargs: doctype in fake.permitted
	fake.local = SimpleNamespace(
		foreman_config=SimpleNamespace(
			allowed_doctypes={
				name: SimpleNamespace(allow_create=name != "Sales Invoice") for name in fake.allowed
			}
			| {"Sales Invoice": SimpleNamespace(allow_create=True)},
			caps=Caps(),
			action_expiry_minutes=30,
		)
	)
	fake.session = SimpleNamespace(user="priya@example.com")
	fake.cleared = 0

	def clear_messages() -> None:
		fake.cleared += 1

	fake.clear_messages = clear_messages
	fake.whitelist = lambda **kwargs: lambda function: function
	fake.PermissionError = type("PermissionError", (Exception,), {})
	fake.DoesNotExistError = type("DoesNotExistError", (Exception,), {})
	fake.ValidationError = type("ValidationError", (Exception,), {})

	def get_list(*args: Any, **kwargs: Any) -> list[Any]:
		raise AssertionError("nothing may be read before the permission check")

	fake.get_list = get_list
	fake.get_all = get_list
	model = types.ModuleType("frappe.model")
	model.default_fields = ("doctype", "name", "owner", "creation", "modified", "docstatus", "idx")
	model.no_value_fields = ("Section Break", "Column Break")
	model.display_fieldtypes = ("Section Break", "Column Break", "Heading")
	model.table_fields = ("Table", "Table MultiSelect")
	utils = types.ModuleType("frappe.utils")
	utils.strip_html = lambda text: text
	utils.escape_html = lambda text: text.replace("<", "&lt;").replace(">", "&gt;")
	utils.get_system_timezone = lambda: "Pacific/Auckland"
	utils.get_datetime = lambda value: datetime.fromisoformat(str(value))
	utils.add_months = lambda value, months: value
	utils.today = lambda: "2026-12-10"
	fake.utils = utils
	fake.model = model
	desk = types.ModuleType("frappe.desk")
	form = types.ModuleType("frappe.desk.form")
	linked_with = types.ModuleType("frappe.desk.form.linked_with")
	fake.effects: list[str] = []
	linked_with.capture_pending_side_effects = lambda: fake.effects.append("capture") or {"n": 0}
	linked_with.discard_side_effects_since = lambda counts: fake.effects.append("discard")
	for name, module in (
		("frappe", fake),
		("frappe.model", model),
		("frappe.utils", utils),
		("frappe.desk", desk),
		("frappe.desk.form", form),
		("frappe.desk.form.linked_with", linked_with),
	):
		monkeypatch.setitem(sys.modules, name, module)
	for name in MODULES:
		monkeypatch.delitem(sys.modules, name, raising=False)
	yield fake
	for name in MODULES:
		sys.modules.pop(name, None)


def ctx() -> ToolContext:
	return ToolContext(
		user=UserContext(
			user="priya@example.com",
			full_name="Priya Sharma",
			roles=("Purchase User",),
			company="Tasman Ridge Structures Ltd",
			currency="NZD",
			time_zone="Pacific/Auckland",
		),
		session_id="ses_1",
		turn_id="turn_1",
		call_id="call_1",
		page=None,
		now=datetime(2026, 12, 10, 1, 0, tzinfo=UTC),
	)


def writes() -> types.ModuleType:
	return importlib.import_module("foreman.tools.writes")


def order_input() -> Any:
	from foreman.tools.inputs import ProposePurchaseOrderInput

	return ProposePurchaseOrderInput.model_validate(
		{"supplier": "Pacific Fasteners Ltd", "lines": [{"item": "FAS-M20-60", "quantity": 2000}]}
	)


def test_without_create_permission_the_tool_refuses_before_reading_anything(stub: types.ModuleType) -> None:
	# get_list raises if called: the refusal must come first.
	with pytest.raises(ToolError, match="permission to create purchase orders") as raised:
		writes().build_purchase_order(order_input(), ctx())
	assert raised.value.refusal == "permission"


def test_a_doctype_off_the_hard_list_is_refused_whatever_the_settings_say(stub: types.ModuleType) -> None:
	stub.permitted = {"Sales Invoice"}
	with pytest.raises(ToolError, match="not allowed to create") as raised:
		writes().require_create("Sales Invoice", "sales invoices")
	assert raised.value.refusal == "allowlist"


def test_a_doctype_the_settings_do_not_let_foreman_create_is_refused(stub: types.ModuleType) -> None:
	stub.permitted = {"Purchase Order"}
	stub.local.foreman_config.allowed_doctypes["Purchase Order"] = SimpleNamespace(allow_create=False)
	with pytest.raises(ToolError, match="not allowed to create"):
		writes().require_create("Purchase Order", "purchase orders")
	del stub.local.foreman_config.allowed_doctypes["Purchase Order"]
	with pytest.raises(ToolError, match="not allowed to create"):
		writes().require_create("Purchase Order", "purchase orders")


def test_one_proposal_per_answer(stub: types.ModuleType) -> None:
	stub.db.counts = {"turn": 1, "session": 1}
	with pytest.raises(ToolError, match="One proposal per answer"):
		writes().check_limits(ctx())
	stub.db.counts = {"turn": 0, "session": 10}
	with pytest.raises(ToolError, match="new conversation"):
		writes().check_limits(ctx())


def draft(module: types.ModuleType, **changes: Any) -> Any:
	values = {
		"doctype": "Purchase Order",
		"supplier": "Pacific Fasteners Ltd",
		"items": [{"item_code": "FAS-M20-60", "rate": 3.12}],
	}
	return module.Draft(
		doctype="Purchase Order",
		values=changes.pop("values", values),
		title="Purchase order",
		noun="purchase order",
		primary_label="Create draft purchase order",
		done_label="Draft purchase order created",
		**changes,
	)


def test_the_dry_run_is_rolled_back_and_its_side_effects_dropped_even_when_erpnext_refuses(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()

	def refuse(draft: Any, *, preview: bool) -> Any:
		assert preview
		raise stub.ValidationError("Supplier is disabled")

	monkeypatch.setattr(module, "write", refuse)
	with pytest.raises(stub.ValidationError):
		module.dry_run(draft(module))
	assert stub.db.calls == [("savepoint", "foreman_proposal"), ("rollback", "foreman_proposal")]
	assert stub.effects == ["capture", "discard"]


def test_the_dry_run_names_the_preview_so_no_naming_series_is_touched(stub: types.ModuleType) -> None:
	module = writes()
	inserted: dict[str, Any] = {}

	class Doc:
		doctype = "Purchase Order"

		def insert(self, set_name: str | None = None) -> None:
			inserted["set_name"] = set_name

	stub.get_doc = lambda values: Doc()
	stub.generate_hash = lambda length=10: "abc123"
	module.dry_run(draft(module))
	assert inserted["set_name"] == "foreman-preview-abc123"


def stored(module: types.ModuleType, shown: Any, **row: Any) -> SimpleNamespace:
	from foreman.codec import dumps

	payload = {"tool": "propose_purchase_order", "input": {}, **shown.saved(), "check": {"totals": 7176}}
	values = {
		"payload": dumps(payload),
		"payload_hash": actions.payload_hash(shown.saved()),
		"tool_name": "propose_purchase_order",
	}
	return SimpleNamespace(**(values | row))


class Registry:
	def get(self, name: str) -> Any:
		from foreman.tools.inputs import ProposePurchaseOrderInput

		return SimpleNamespace(
			input_model=SimpleNamespace(model_validate=lambda data: ProposePurchaseOrderInput)
		)


def test_a_tampered_payload_is_refused_without_writing(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()
	shown = draft(module)
	row = stored(module, shown, payload_hash="0" * 64)
	monkeypatch.setattr(module, "write", lambda *args, **kwargs: pytest.fail("wrote a tampered payload"))
	with pytest.raises(module.Changed, match="does not match"):
		module.execute(row, ctx(), Registry())


def test_a_price_change_since_the_proposal_is_refused_without_writing(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()
	shown = draft(module)
	row = stored(module, shown)
	now = draft(
		module,
		values={
			"doctype": "Purchase Order",
			"supplier": "Pacific Fasteners Ltd",
			"items": [{"item_code": "FAS-M20-60", "rate": 3.4}],
		},
	)
	monkeypatch.setitem(module.BUILDERS, "propose_purchase_order", lambda tool_input, context: now)
	monkeypatch.setattr(module, "write", lambda *args, **kwargs: pytest.fail("wrote a stale proposal"))
	# Said as the docket shows it.
	with pytest.raises(module.Changed, match=r"FAS-M20-60 rate \$3\.12 is now \$3\.40\. Nothing was created"):
		module.execute(row, ctx(), Registry())


def test_an_item_renamed_since_the_proposal_is_refused_without_writing(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()
	line = {"item_code": "FAS-M20-60", "item_name": "M20 x 60 bolt", "description": "Bolt", "rate": 3.12}
	shown = draft(module, values={"doctype": "Purchase Order", "items": [line]})
	row = stored(module, shown)
	renamed = draft(
		module,
		values={
			"doctype": "Purchase Order",
			"items": [{**line, "item_name": "M20 bolt", "description": "New"}],
		},
	)
	monkeypatch.setitem(module.BUILDERS, "propose_purchase_order", lambda tool_input, context: renamed)
	monkeypatch.setattr(module, "write", lambda *args, **kwargs: pytest.fail("wrote a stale proposal"))
	with pytest.raises(
		module.Changed, match="name M20 x 60 bolt is now M20 bolt; the description of FAS-M20-60"
	):
		module.execute(row, ctx(), Registry())


def test_losing_permission_before_sign_off_is_said_as_a_permission_problem(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()
	shown = draft(module)
	row = stored(module, shown)

	def refuse(tool_input: Any, context: Any) -> Any:
		raise module.no_create_permission("purchase orders")

	monkeypatch.setitem(module.BUILDERS, "propose_purchase_order", refuse)
	with pytest.raises(module.Denied, match=r"No permission to create purchase orders. Nothing was created."):
		module.execute(row, ctx(), Registry())


def test_a_refusal_of_a_linked_record_names_the_record(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()
	stub.permitted = {"Item", "Purchase Order"}
	shown = draft(module, links=[("Item", "FAS-M20-60"), ("Supplier", "Pacific Fasteners Ltd")])
	found = module.access_problem(shown)
	assert found == ("Supplier", "Pacific Fasteners Ltd")
	error = module.no_access(*found, "purchase order")
	assert error.summary == "You don't have access to Pacific Fasteners Ltd"


def test_an_erpnext_message_gets_its_full_stop(stub: types.ModuleType) -> None:
	sentence = writes().sentence
	assert sentence("Item FAS-M20-60 is disabled") == "Item FAS-M20-60 is disabled."
	assert sentence("Done.") == "Done."
	assert sentence("") == ""


class LockingDb(FakeDb):
	"""Rows as two transactions see them: `snapshot` is this transaction's earlier consistent read,
	`latest` what another transaction has since committed. Only a locking read sees `latest`."""

	def __init__(self, snapshot: dict[str, Any], latest: dict[str, Any]) -> None:
		super().__init__()
		self.snapshot = snapshot
		self.latest = latest
		self.writes: list[dict[str, Any]] = []

	def get_value(self, doctype: str, name: str, fields: Any = None, **kwargs: Any) -> Any:
		row = self.latest if kwargs.get("for_update") else self.snapshot
		if fields == "*" or isinstance(fields, list):
			return SimpleNamespace(**row) if kwargs.get("as_dict") else row
		return row[fields]

	def set_value(self, doctype: str, name: str, field: Any, value: Any = None) -> None:
		self.writes.append(field if isinstance(field, dict) else {field: value})

	def commit(self) -> None:
		self.calls.append(("commit", None))


class Row(SimpleNamespace):
	def update(self, values: Any) -> None:
		self.__dict__.update(vars(values) if isinstance(values, SimpleNamespace) else values)


def test_the_expiry_sweep_never_marks_a_signed_off_proposal_expired(stub: types.ModuleType) -> None:
	# The sweep read the action as pending and past its time; meanwhile it was signed off.
	pending = {
		"name": "act_1",
		"status": "Pending",
		"expires_at": "2020-01-01 00:00:00",
		"reported_in_turn": None,
		"kind": "Create",
		"reference_doctype": "Purchase Order",
		"result_doctype": None,
		"result_name": None,
		"error": None,
	}
	signed = {**pending, "status": "Executed", "result_doctype": "Purchase Order", "result_name": "PO-1"}
	stub.db = LockingDb(pending, signed)
	stub.get_all = lambda doctype, **kwargs: [] if doctype == "Foreman Chat Turn" else [Row(**pending)]
	stub.get_meta = lambda doctype: SimpleNamespace(is_submittable=True)
	store = importlib.import_module("foreman.store")
	outcomes = store.FrappeStore(live=None).take_action_outcomes("ses_1", "turn_2")
	assert {"status": "Expired"} not in stub.db.writes
	assert [outcome.status for outcome in outcomes] == ["executed"]
	assert "PO-1" in outcomes[0].description


def test_a_second_sign_off_answers_from_the_locked_row_not_a_stale_read(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	# The first sign-off committed while this request waited for the lock; its earlier consistent
	# read still says pending. The answer must be the draft that exists, and nothing written twice.
	pending = {"name": "act_1", "user": "priya@example.com", "status": "Pending", "expires_at": None}
	signed = {**pending, "status": "Executed", "result_name": "PO-1"}
	stub.db = LockingDb(pending, signed)
	stub.get_doc = lambda *args, **kwargs: pytest.fail("read the action without its lock")
	api = importlib.import_module("foreman.api")
	monkeypatch.setattr(api, "_require_foreman_user", lambda: None)
	monkeypatch.setattr(api, "action_dict", lambda row: {"status": row.status, "name": row.result_name})
	monkeypatch.setattr(api.writes, "execute", lambda *args: pytest.fail("wrote a second draft"))
	answer = api.confirm_action(action="act_1")
	assert answer == {"ok": True, "action": {"status": "Executed", "name": "PO-1"}}
	assert stub.db.writes == []


def test_different_totals_after_the_insert_are_rolled_back(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()
	shown = draft(module)
	row = stored(module, shown)
	monkeypatch.setitem(module.BUILDERS, "propose_purchase_order", lambda tool_input, context: draft(module))
	monkeypatch.setattr(module, "write", lambda *args, **kwargs: SimpleNamespace(doctype="Purchase Order"))
	monkeypatch.setattr(module, "digest", lambda doc: {"totals": 7200})
	with pytest.raises(module.Changed, match="works this document out differently"):
		module.execute(row, ctx(), Registry())
	assert stub.db.calls == [("savepoint", "foreman_write"), ("rollback", "foreman_write")]
	assert stub.effects == ["capture", "discard"]


def test_a_matching_sign_off_writes_once_and_keeps_the_insert(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()
	shown = draft(module)
	row = stored(module, shown)
	written: list[bool] = []
	monkeypatch.setitem(module.BUILDERS, "propose_purchase_order", lambda tool_input, context: draft(module))

	def write(draft: Any, *, preview: bool) -> Any:
		written.append(preview)
		return SimpleNamespace(doctype="Purchase Order", name="PUR-ORD-2026-00041")

	monkeypatch.setattr(module, "write", write)
	monkeypatch.setattr(module, "digest", lambda doc: {"totals": 7176.001})
	doc = module.execute(row, ctx(), Registry())
	assert doc.name == "PUR-ORD-2026-00041"
	assert written == [False]
	assert stub.db.calls == [("savepoint", "foreman_write"), ("release", "foreman_write")]


YARD, STORE, SITE = "Raw Steel Yard - TRS", "Consumables Store - TRS", "Harbour Site Store - TRS"


def stock_item(code: str, unit: str, warehouse: str) -> dict[str, Any]:
	return {
		"name": code,
		"item_name": code,
		"description": code,
		"stock_uom": unit,
		"is_stock_item": 1,
		"default_warehouse": warehouse,
		"reorder_warehouse": None,
		"lead_time_days": 3,
	}


ITEMS = {
	"410UB54": stock_item("410UB54", "Metre", YARD),
	"360UB45": stock_item("360UB45", "Metre", YARD),
	"FAS-M20-60": stock_item("FAS-M20-60", "Nos", STORE),
	"PNT-ZP-PRIMER": stock_item("PNT-ZP-PRIMER", "Litre", STORE),
}


@pytest.fixture
def request_tool(stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
	"""`build_material_request` with the reads it makes replaced: what each returns is set per test
	through `module.reads`."""
	module = writes()
	module.reads = {"orders": {}, "components": {}, "packs": {}, "store": SITE}
	stub.permitted = {"Material Request"}
	monkeypatch.setattr(module, "require", lambda *doctypes: None)
	monkeypatch.setattr(module, "unreadable", lambda doctype: None)
	monkeypatch.setattr(module, "site_today", lambda now: datetime(2026, 12, 10).date())
	monkeypatch.setattr(
		module,
		"find_record",
		lambda doctype, text, fields=None: {"name": "PROJ-0002", "project_name": "Harbour Warehouse"},
	)
	monkeypatch.setattr(module, "project_site_store", lambda project: module.reads["store"])
	monkeypatch.setattr(
		module, "resolve_items", lambda texts, company, hints, assumptions: [ITEMS[text] for text in texts]
	)
	monkeypatch.setattr(module, "work_order_sources", lambda codes, company, project: module.reads["orders"])
	monkeypatch.setattr(module, "bom_components", lambda codes: module.reads["components"])
	monkeypatch.setattr(module, "purchase_packs", lambda codes: module.reads["packs"])
	monkeypatch.setattr(module, "reorder_check", lambda item, quantity, this: (None, None))
	return module


def request_input(*lines: tuple[str, float]) -> Any:
	from foreman.tools.inputs import ProposeMaterialRequestInput

	return ProposeMaterialRequestInput.model_validate(
		{
			"project": "Harbour Warehouse",
			"lines": [{"item": item, "quantity": quantity} for item, quantity in lines],
		}
	)


def placed(result: Any) -> dict[str, tuple[str, float]]:
	return {row["item_code"]: (row["warehouse"], row["qty"]) for row in result.values["items"]}


def test_a_material_request_sends_each_line_where_its_work_or_bill_takes_it(
	request_tool: types.ModuleType,
) -> None:
	request_tool.reads["orders"] = {"410UB54": ("MFG-WO-2026-00018", YARD)}
	request_tool.reads["components"] = {"360UB45": YARD, "FAS-M20-60": None}
	result = request_tool.build_material_request(
		request_input(("410UB54", 72), ("360UB45", 264), ("FAS-M20-60", 200), ("PNT-ZP-PRIMER", 40)),
		ctx(),
	)
	assert placed(result) == {
		"410UB54": (YARD, 72),
		"360UB45": (YARD, 264),
		"FAS-M20-60": (STORE, 200),
		"PNT-ZP-PRIMER": (SITE, 40),
	}
	assert result.assumptions[1:] == [
		f"For {YARD}, the source warehouse of work order MFG-WO-2026-00018: 410UB54.",
		f"For {YARD}, the source warehouse in its bill of materials: 360UB45.",
		f"For {STORE}, the item's default warehouse, as its bill of materials names no source warehouse: "
		"FAS-M20-60.",
		f"For {SITE}, the site store of Harbour Warehouse, where its stock transfers go: PNT-ZP-PRIMER.",
	]


def test_a_purchase_request_rounds_up_to_whole_lengths_and_the_minimum(
	request_tool: types.ModuleType,
) -> None:
	request_tool.reads["components"] = {"410UB54": YARD, "FAS-M20-60": STORE}
	request_tool.reads["packs"] = {"410UB54": (12.0, "Length", 0.0), "FAS-M20-60": (None, None, 200.0)}
	result = request_tool.build_material_request(request_input(("410UB54", 71.6), ("FAS-M20-60", 174)), ctx())
	assert placed(result) == {"410UB54": (YARD, 72), "FAS-M20-60": (STORE, 200)}
	assert "410UB54 rounded up from 71.6 m to 72 m: 6 lengths of 12 m." in result.assumptions
	assert "FAS-M20-60 rounded up from 174 to 200, the minimum order quantity." in result.assumptions


def test_a_pack_that_is_not_a_whole_number_of_stock_units(request_tool: types.ModuleType) -> None:
	request_tool.reads["components"] = {"360UB45": YARD}
	request_tool.reads["packs"] = {"360UB45": (6.1, "Length", 0.0)}
	result = request_tool.build_material_request(request_input(("360UB45", 20)), ctx())
	assert placed(result) == {"360UB45": (YARD, 24.4)}
	assert "360UB45 rounded up from 20 m to 24.4 m: 4 lengths of 6.1 m." in result.assumptions


def item_uom(name: str, stock: str, buy: str, minimum: float, uom: str, factor: float) -> dict[str, Any]:
	return {
		"name": name,
		"stock_uom": stock,
		"purchase_uom": buy,
		"min_order_qty": minimum,
		"uom": uom,
		"factor": factor,
	}


def test_the_reads_turn_frappe_rows_into_sources_and_packs(
	stub: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
	module = writes()
	monkeypatch.setattr(module, "unreadable", lambda doctype: None)
	answers = {
		"Work Order": [
			{"name": "WO-1", "source_warehouse": YARD, "item_code": "410UB54", "item_warehouse": None},
			{"name": "WO-2", "source_warehouse": STORE, "item_code": "410UB54", "item_warehouse": STORE},
		],
		"BOM": [
			{"item_code": "FAS-M20-60", "warehouse": None},
			{"item_code": "FAS-M20-60", "warehouse": STORE},
			{"item_code": "360UB45", "warehouse": None},
		],
		"Item": [
			item_uom("360UB45", "Metre", "Length", 0, "Metre", 1),
			item_uom("360UB45", "Metre", "Length", 0, "Length", 6.1),
			item_uom("FAS-M20-60", "Nos", "Nos", 200, "Nos", 1),
		],
	}
	monkeypatch.setattr(module.frappe, "get_list", lambda doctype, **kwargs: answers[doctype])
	assert module.work_order_sources(["410UB54"], "TRS", None) == {"410UB54": ("WO-1", YARD)}
	assert module.bom_components(["FAS-M20-60", "360UB45"]) == {"FAS-M20-60": STORE, "360UB45": None}
	assert module.purchase_packs(["360UB45", "FAS-M20-60"]) == {
		"360UB45": (6.1, "Length", 0.0),
		"FAS-M20-60": (None, None, 200.0),
	}
	monkeypatch.setattr(module, "unreadable", lambda doctype: "no permission")
	assert module.work_order_sources(["410UB54"], "TRS", None) == {}
	assert module.bom_components(["FAS-M20-60"]) == {}
