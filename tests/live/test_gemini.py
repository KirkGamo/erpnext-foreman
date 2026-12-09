"""Live checks against Google's Gemini API. They spend free-tier quota, so they never run by default.

Run with `pytest tests/live -s`, or `python -m tests.live.run` where pytest is not installed. Both need
GEMINI_API_KEY in the environment. Each test prints how long it took and how many requests it sent.
"""

import os
import time
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from foreman.agent.llm import Message, TextBlock
from foreman.agent.loop import Limits, run_turn
from foreman.agent.openai_client import GEMINI, OpenAICompatibleClient
from foreman.agent.prompts import build_system_prompt
from foreman.agent.tooling import ToolContext, ToolKind, ToolRegistry, ToolResult, ToolSpec, UserContext
from tests.fakes.store import FakeClock, MemoryStore

MODEL = "gemini-3.5-flash-lite"
USER = UserContext("jo@example.com", "Jo Bloggs", ("Stock User",), "Tasman Ridge", "NZD", "Pacific/Auckland")
STOCK = {"M20": 12.0, "M24": 340.0}


class StockInput(BaseModel):
	model_config = ConfigDict(extra="forbid")
	item_code: str = Field(..., description="The item code, such as M20.")


class CountingTransport(httpx.HTTPTransport):
	"""Counts requests, because the free tier allows only a few hundred a day."""

	sent = 0

	def handle_request(self, request: httpx.Request) -> httpx.Response:
		CountingTransport.sent += 1
		return super().handle_request(request)


def client() -> OpenAICompatibleClient:
	key = os.environ.get("GEMINI_API_KEY", "")
	assert key, "GEMINI_API_KEY is not set"
	return OpenAICompatibleClient(api_key=key, model=MODEL, provider=GEMINI, transport=CountingTransport())


def stock(tool_input: StockInput, ctx: ToolContext) -> ToolResult:
	return ToolResult(
		content={
			"item_code": tool_input.item_code,
			"qty": STOCK.get(tool_input.item_code, 0.0),
			"uom": "Nos",
		},
		summary=f"Checked stock for {tool_input.item_code}",
	)


def registry() -> ToolRegistry:
	tools = ToolRegistry()
	tools.register(
		ToolSpec(
			"get_stock", "Stock on hand for one item.", StockInput, ToolKind.READ, "Checking stock", stock
		)
	)
	return tools


def turn(
	question: str, store: MemoryStore | None = None, turn_id: str = "turn_1"
) -> tuple[Any, MemoryStore, float]:
	store = store or MemoryStore()
	started = time.monotonic()
	outcome = run_turn(
		session_id="ses_live",
		turn_id=turn_id,
		user=USER,
		system=build_system_prompt(USER, "Steel fabrication in Nelson."),
		user_text=question,
		page=None,
		llm=client(),
		registry=registry(),
		store=store,
		emit=lambda event: None,
		limits=Limits(),
		clock=FakeClock(),
	)
	return outcome, store, time.monotonic() - started


def test_plain_answer() -> None:
	before = CountingTransport.sent
	texts: list[str] = []
	started = time.monotonic()
	first: list[float] = []

	def on_text(text: str) -> None:
		if not first:
			first.append(time.monotonic() - started)
		texts.append(text)

	reply = client().stream_turn(
		system="You are a concise assistant.",
		messages=(Message("user", (TextBlock("In one sentence, what is a purchase order?"),)),),
		tools=(),
		on_text=on_text,
		on_reset=lambda: None,
		should_stop=lambda: False,
		timeout=90.0,
	)
	took = time.monotonic() - started
	print(f"plain answer: first text {first[0]:.2f}s, whole reply {took:.2f}s, usage {reply.usage}")
	assert reply.stop_reason == "end_turn"
	assert reply.text.strip() and "".join(texts) == reply.text
	assert reply.model.startswith("gemini")
	assert reply.usage.input_tokens > 0 and reply.usage.output_tokens > 0
	assert CountingTransport.sent - before == 1


def test_tool_round_trip_replays_the_thought_signature() -> None:
	before = CountingTransport.sent
	outcome, store, took = turn("How many M20 bolts do we have on hand?")
	print(f"tool round trip: {took:.2f}s, {CountingTransport.sent - before} requests, usage {outcome.usage}")
	assert outcome.status == "completed", (outcome.error_code, store.errors)
	assert [entry.tool_name for entry in store.tool_log] == ["get_stock"]
	assert "12" in outcome.text
	assistant = next(m.message for m in store.messages if m.message.role == "assistant")
	# The second request was accepted, so the signature went back as it came.
	assert assistant.raw["tool_calls"][0]["extra_content"]["google"]["thought_signature"]


def test_parallel_calls_answer_together() -> None:
	before = CountingTransport.sent
	outcome, store, took = turn("Check stock for M20 and M24 at the same time, then tell me both.")
	print(f"parallel calls: {took:.2f}s, {CountingTransport.sent - before} requests, usage {outcome.usage}")
	assert outcome.status == "completed", (outcome.error_code, store.errors)
	assert sorted(entry.input["item_code"] for entry in store.tool_log) == ["M20", "M24"]
	replies = [m.message.raw for m in store.messages if m.message.role == "assistant"]
	calls = [raw["tool_calls"] for raw in replies if "tool_calls" in raw]
	print(f"tool calls per reply: {[len(c) for c in calls]}")
	assert [len(c) for c in calls] == [2]
	# Gemini signs only the first of parallel calls.
	assert "extra_content" in calls[0][0] and "extra_content" not in calls[0][1]
	assert "340" in outcome.text and "12" in outcome.text


def test_text_reply_signature_is_accepted_on_replay() -> None:
	before = CountingTransport.sent
	first, store, took_first = turn("In one sentence, what is a purchase order? Do not use any tools.")
	assert first.status == "completed", (first.error_code, store.errors)
	reply = next(m.message for m in store.messages if m.message.role == "assistant")
	print(f"first turn: {took_first:.2f}s, message-level extra_content: {'extra_content' in reply.raw}")
	second, store, took_second = turn("And in one sentence, what is a goods receipt?", store, "turn_2")
	print(f"second turn: {took_second:.2f}s, {CountingTransport.sent - before} requests")
	assert second.status == "completed", (second.error_code, store.errors)
	assert CountingTransport.sent - before == 2
