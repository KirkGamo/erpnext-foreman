"""How Foreman's stored JSON is written and read, kept free of Frappe so it can be unit-tested.

The model message payload must come back exactly as it was given (docs/contracts.md section 3):
keys stay in the order received, nothing is sorted, and non-ASCII text is kept as it is. So it is
written with `json.dumps` and never with `frappe.as_json`, which sorts keys.
"""

import json
from typing import Any

from foreman.agent.llm import Message
from foreman.agent.tooling import to_json


def dumps(value: Any) -> str:
	"""Compact JSON in the order the value was built. Tool types become plain JSON first."""
	return json.dumps(to_json(value), ensure_ascii=False, separators=(",", ":"))


def loads(text: str | None, default: Any = None) -> Any:
	if text is None or text == "":
		return default
	if not isinstance(text, str):
		# A JSON field can come back already parsed.
		return text
	return json.loads(text)


def encode_message(message: Message) -> str:
	return json.dumps(message.to_dict(), ensure_ascii=False)


def decode_message(payload: str) -> Message:
	return Message.from_dict(json.loads(payload))


def new_snapshot() -> dict[str, Any]:
	return {"last_seq": 0, "text": "", "activity": []}


def apply_event(snapshot: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
	"""Fold one event into the running turn's snapshot (section 4, "Ordering and recovery").

	The snapshot is what `get_session` returns for a running turn: the text so far, the activity so
	far, and the `seq` of the last event it includes.
	"""
	seq = event.get("seq")
	if isinstance(seq, int) and seq > snapshot["last_seq"]:
		snapshot["last_seq"] = seq
	kind = event.get("type")
	if kind == "text_delta":
		snapshot["text"] += event.get("text") or ""
	elif kind in ("text_reset", "turn_completed", "turn_failed"):
		snapshot["text"] = event.get("text") or ""
	elif kind == "activity":
		entry = {
			key: event[key]
			for key in ("call_id", "state", "label", "summary", "trace", "refs")
			if key in event
		}
		for index, existing in enumerate(snapshot["activity"]):
			if existing.get("call_id") == entry.get("call_id"):
				snapshot["activity"][index] = entry
				break
		else:
			snapshot["activity"].append(entry)
	return snapshot
