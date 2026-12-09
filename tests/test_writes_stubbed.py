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
	with pytest.raises(ToolError, match="permission to create purchase orders"):
		writes().build_purchase_order(order_input(), ctx())


def test_a_doctype_off_the_hard_list_is_refused_whatever_the_settings_say(stub: types.ModuleType) -> None:
	stub.permitted = {"Sales Invoice"}
	with pytest.raises(ToolError, match="not allowed to create"):
		writes().require_create("Sales Invoice", "sales invoices")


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
	with pytest.raises(module.Changed, match=r"FAS-M20-60 rate 3.12 is now 3.4"):
		module.execute(row, ctx(), Registry())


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
