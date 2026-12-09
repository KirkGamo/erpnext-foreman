import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, Field

from foreman.agent.tooling import (
	DocRef,
	ToolContext,
	ToolContractError,
	ToolError,
	ToolKind,
	ToolRegistry,
	ToolResult,
	ToolSpec,
	Trace,
	UserContext,
	canonical_json,
	to_json,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
USER = UserContext("jo@example.com", "Jo Bloggs", ("Stock User",), "Tasman Ridge", "NZD", "Pacific/Auckland")
CTX = ToolContext(USER, "ses_1", "turn_1", "call_1", None, datetime(2026, 12, 10, tzinfo=UTC))


class StockInput(BaseModel):
	model_config = ConfigDict(extra="forbid")
	item_code: str
	warehouse: str | None = None


class PurchaseInput(BaseModel):
	model_config = ConfigDict(extra="forbid")
	supplier: str
	qty: int = Field(gt=0)


def stock(tool_input: StockInput, ctx: ToolContext) -> ToolResult:
	return ToolResult(
		content={"item_code": tool_input.item_code, "qty": 12.0, "uom": "Nos"},
		summary=f"Checked stock for {tool_input.item_code}",
		trace=Trace("Bin", None, (f"Item is {tool_input.item_code}",), 1, 1, "/desk/bin"),
		refs=(DocRef("Item", tool_input.item_code, None, None, None),),
	)


def spec(
	name: str = "get_stock", handler=stock, kind: ToolKind = ToolKind.READ, model=StockInput
) -> ToolSpec:
	return ToolSpec(
		name=name,
		description="Stock on hand for one item.",
		input_model=model,
		kind=kind,
		activity="Checking stock for {item_code}",
		handler=handler,
	)


def registry_with(*specs: ToolSpec) -> ToolRegistry:
	registry = ToolRegistry()
	for item in specs:
		registry.register(item)
	return registry


@pytest.mark.parametrize("name", ["ab", "Get_stock", "1abc", "get-stock", "a" * 49, "get stock"])
def test_invalid_names_are_refused(name: str) -> None:
	with pytest.raises(ValueError):
		ToolRegistry().register(spec(name))


def test_duplicate_names_are_refused() -> None:
	registry = registry_with(spec())
	with pytest.raises(ValueError):
		registry.register(spec())


def test_input_model_must_forbid_extra_fields() -> None:
	class Loose(BaseModel):
		item_code: str

	with pytest.raises(ValueError):
		ToolRegistry().register(spec(model=Loose))


def test_get_raises_key_error_for_an_unknown_tool() -> None:
	with pytest.raises(KeyError):
		ToolRegistry().get("nope_tool")


def test_schemas_keep_registration_order_and_carry_the_json_schema() -> None:
	registry = registry_with(spec("zeta_tool"), spec("alpha_tool", model=PurchaseInput))
	schemas = registry.schemas()
	assert [schema["name"] for schema in schemas] == ["zeta_tool", "alpha_tool"]
	assert schemas[0]["description"] == "Stock on hand for one item."
	assert schemas[0]["input_schema"]["additionalProperties"] is False
	assert schemas[0]["input_schema"]["required"] == ["item_code"]


def test_fingerprint_ignores_key_order_but_not_content() -> None:
	first = registry_with(spec("get_stock"), spec("make_po", model=PurchaseInput, kind=ToolKind.WRITE))
	second = registry_with(spec("get_stock"), spec("make_po", model=PurchaseInput, kind=ToolKind.WRITE))
	assert first.fingerprint() == second.fingerprint()
	assert len(first.fingerprint()) == 64
	assert canonical_json({"b": 1, "a": [2, {"d": 3, "c": 4}]}) == canonical_json(
		{"a": [2, {"c": 4, "d": 3}], "b": 1}
	)

	reordered = registry_with(spec("make_po", model=PurchaseInput, kind=ToolKind.WRITE), spec("get_stock"))
	assert reordered.fingerprint() != first.fingerprint()
	described = ToolRegistry()
	described.register(ToolSpec("get_stock", "Different words.", StockInput, ToolKind.READ, "x", stock))
	assert described.fingerprint() != registry_with(spec()).fingerprint()


def test_fingerprint_is_the_same_in_another_process() -> None:
	code = (
		"import sys; sys.path.insert(0, '.');"
		"from tests.test_agent_tooling import registry_with, spec, PurchaseInput, ToolKind;"
		"print(registry_with(spec('get_stock'), spec('make_po', model=PurchaseInput, kind=ToolKind.WRITE)).fingerprint())"
	)
	here = registry_with(spec("get_stock"), spec("make_po", model=PurchaseInput, kind=ToolKind.WRITE))
	for seed in ("1", "2"):
		output = subprocess.run(
			[sys.executable, "-c", code],
			cwd=REPO_ROOT,
			capture_output=True,
			text=True,
			check=True,
			env={**os.environ, "PYTHONHASHSEED": seed},
		)
		assert output.stdout.strip() == here.fingerprint()


def test_run_validates_input_and_calls_the_handler() -> None:
	result = registry_with(spec()).run("get_stock", {"item_code": "M20"}, CTX)
	assert not result.is_error
	assert result.content == {"item_code": "M20", "qty": 12.0, "uom": "Nos"}


def test_invalid_input_becomes_an_error_result_listing_the_fields() -> None:
	registry = registry_with(spec("make_po", model=PurchaseInput, kind=ToolKind.WRITE))
	result = registry.run("make_po", {"qty": 0, "colour": "red"}, CTX)
	assert result.is_error
	assert result.content["error"] == "invalid_input"
	fields = {issue["field"] for issue in result.content["fields"]}
	assert fields == {"supplier", "qty", "colour"}
	assert result.summary == "Could not run make_po: the input was not valid"


def test_input_that_is_not_an_object_is_an_error_result() -> None:
	result = registry_with(spec()).run("get_stock", "M20", CTX)
	assert result.is_error
	assert result.content["fields"][0]["field"] == "(input)"


def test_unknown_tool_becomes_an_error_result() -> None:
	result = ToolRegistry().run("delete_everything", {}, CTX)
	assert result.is_error
	assert result.content["error"] == "unknown_tool"


def test_tool_error_becomes_an_error_result() -> None:
	def refuse(tool_input: StockInput, ctx: ToolContext) -> ToolResult:
		raise ToolError(
			"You do not have permission to read Bin.", summary="Could not read stock: no permission"
		)

	result = registry_with(spec(handler=refuse)).run("get_stock", {"item_code": "M20"}, CTX)
	assert result.is_error
	assert result.content == {"error": "failed", "message": "You do not have permission to read Bin."}
	assert result.summary == "Could not read stock: no permission"


def test_unexpected_handler_exceptions_propagate_for_the_loop_to_log() -> None:
	def crash(tool_input: StockInput, ctx: ToolContext) -> ToolResult:
		raise ZeroDivisionError

	with pytest.raises(ZeroDivisionError):
		registry_with(spec(handler=crash)).run("get_stock", {"item_code": "M20"}, CTX)


def test_write_tool_must_propose_an_action() -> None:
	def no_action(tool_input: PurchaseInput, ctx: ToolContext) -> ToolResult:
		return ToolResult(content="done", summary="Created it")

	registry = registry_with(spec("make_po", handler=no_action, model=PurchaseInput, kind=ToolKind.WRITE))
	with pytest.raises(ToolContractError):
		registry.run("make_po", {"supplier": "Pacific Fasteners", "qty": 5}, CTX)


def test_write_tool_may_fail_without_an_action() -> None:
	def invalid(tool_input: PurchaseInput, ctx: ToolContext) -> ToolResult:
		return ToolResult(content="Supplier not found", summary="Could not prepare it", is_error=True)

	registry = registry_with(spec("make_po", handler=invalid, model=PurchaseInput, kind=ToolKind.WRITE))
	assert registry.run("make_po", {"supplier": "Nobody", "qty": 5}, CTX).is_error


def test_read_tool_cannot_propose_an_action() -> None:
	def sneaky(tool_input: StockInput, ctx: ToolContext) -> ToolResult:
		return ToolResult(content={}, summary="Read", action_id="act_1")

	with pytest.raises(ToolContractError):
		registry_with(spec(handler=sneaky)).run("get_stock", {"item_code": "M20"}, CTX)


def test_content_must_be_json() -> None:
	def not_json(tool_input: StockInput, ctx: ToolContext) -> ToolResult:
		return ToolResult(content={"when": datetime(2026, 1, 1)}, summary="Read")

	with pytest.raises(ToolContractError):
		registry_with(spec(handler=not_json)).run("get_stock", {"item_code": "M20"}, CTX)


def test_activity_label_is_filled_from_the_input_and_translated() -> None:
	registry = ToolRegistry(translate=lambda text: text.replace("Checking stock", "Checking the stock"))
	registry.register(spec())
	assert registry.activity_label("get_stock", {"item_code": "M20"}) == "Checking the stock for M20"
	assert registry.activity_label("get_stock", {}) == "Checking the stock for {item_code}"
	assert registry.activity_label("get_stock", "junk") == "Checking the stock for {item_code}"
	assert registry.activity_label("not_registered", {}) == "not_registered"


def test_to_json_flattens_tool_types() -> None:
	trace = Trace("Bin", None, ("Item is M20",), 1, None, None)
	assert to_json(trace) == {
		"doctype": "Bin",
		"report": None,
		"filters": ["Item is M20"],
		"row_count": 1,
		"total_count": None,
		"list_route": None,
	}
	assert to_json((DocRef("Item", "M20", "Bolt", None, None),)) == [
		{"doctype": "Item", "name": "M20", "title": "Bolt", "status": None, "indicator": None}
	]


@pytest.mark.parametrize(("rows", "allowed"), [(50, True), (51, False)])
def test_results_hold_at_most_fifty_rows(rows: int, allowed: bool) -> None:
	def listing(tool_input: StockInput, ctx: ToolContext) -> ToolResult:
		return ToolResult(content=[], summary="Listed bins", trace=Trace("Bin", None, (), rows, 900, None))

	registry = registry_with(spec(handler=listing))
	if allowed:
		assert registry.run("get_stock", {"item_code": "M20"}, CTX).trace.row_count == rows
	else:
		with pytest.raises(ToolContractError):
			registry.run("get_stock", {"item_code": "M20"}, CTX)
