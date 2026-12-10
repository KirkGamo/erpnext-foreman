"""Replay mode: the demo prompts answered from a committed script, with real tool calls.

The script holds only the model's side: which tools to call with what input, and the words around
the results. The tools run as usual against the live site, and the words quote their results through
placeholders, so the figures on screen are always today's. A prompt is matched loosely (case,
punctuation and small wording changes do not matter), but its numbers must agree, so a scripted
order for 2,000 bolts never answers a question about 500. Anything else gets a fallback answer that
suggests what to ask.

No Frappe imports: the matcher and the template filling are unit-tested on their own.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from foreman.agent.llm import (
	AssistantTurn,
	Message,
	ToolCallBlock,
	ToolResultBlock,
	ToolSchema,
	Usage,
	_typed_text,
)

MODEL = "scripted"
# How alike a question and a scripted phrasing must be (Dice coefficient over their words).
THRESHOLD = 0.6
# Words that carry no meaning for matching.
STOPWORDS = frozenset(
	"a an and are at be can do does for from have how i in is it me of on or our please show that the "
	"them these this those to us we what which who with you".split()
)
TABLE_ROWS = 8
CHUNK_WORDS = 3
PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def words(text: str) -> list[str]:
	"""Lower-case words and codes, with thousands separators dropped: "2,000 M20 bolts?" gives
	["2000", "m20", "bolts"]. Hyphenated codes such as PF-18 stay whole."""
	text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.casefold())
	return re.findall(r"[a-z0-9]+(?:[-.][a-z0-9]+)*", text)


def numbers(text: str) -> frozenset[str]:
	return frozenset(word for word in words(text) if word.replace(".", "").isdigit())


def similarity(asked: str, phrasing: str) -> float:
	"""How alike two questions are, from 0 to 1, ignoring stopwords. Their numbers must be the same,
	or the similarity is 0."""
	if numbers(asked) != numbers(phrasing):
		return 0.0
	a = {word for word in words(asked) if word not in STOPWORDS}
	b = {word for word in words(phrasing) if word not in STOPWORDS}
	if not a or not b:
		return 0.0
	return 2 * len(a & b) / (len(a) + len(b))


@dataclass(frozen=True)
class ReplayStep:
	"""One model reply in a scripted turn: words, then tool calls. When the previous round's tools
	returned an error, `if_error` is said instead and the turn ends."""

	say: str = ""
	tool_calls: tuple[tuple[str, Mapping[str, Any]], ...] = ()
	if_error: str | None = None

	@classmethod
	def from_data(cls, data: Mapping[str, Any]) -> ReplayStep:
		return cls(
			say=data.get("say", ""),
			tool_calls=tuple(
				(call["name"], dict(call.get("input", {}))) for call in data.get("tool_calls", ())
			),
			if_error=data.get("if_error"),
		)


@dataclass(frozen=True)
class ReplayEntry:
	"""One demo prompt: the ways it may be asked and the steps that answer it."""

	key: str
	prompts: tuple[str, ...]
	steps: tuple[ReplayStep, ...]

	@classmethod
	def from_data(cls, data: Mapping[str, Any]) -> ReplayEntry:
		return cls(
			key=data["name"],
			prompts=tuple(data["prompts"]),
			steps=tuple(ReplayStep.from_data(step) for step in data["steps"]),
		)

	def score(self, asked: str) -> float:
		return max(similarity(asked, phrasing) for phrasing in self.prompts)


@dataclass(frozen=True)
class ReplayScript:
	entries: tuple[ReplayEntry, ...]
	fallback: str
	pause_ms: int = 0

	@classmethod
	def from_data(cls, data: Mapping[str, Any]) -> ReplayScript:
		return cls(
			entries=tuple(ReplayEntry.from_data(entry) for entry in data["entries"]),
			fallback=data["fallback"],
			pause_ms=int(data.get("pause_ms", 0)),
		)

	def match(self, asked: str) -> ReplayEntry | None:
		"""The entry the question is closest to, if it is close enough; the first on a tie."""
		best, best_score = None, 0.0
		for entry in self.entries:
			score = entry.score(asked)
			if score > best_score:
				best, best_score = entry, score
		return best if best_score >= THRESHOLD else None


def fill(template: str, result: ToolResultBlock | None) -> str:
	"""Put a tool result into the words. Placeholders: {{summary}}, {{facts}}, {{fact N}} (from 1),
	{{table}} (the result's display), {{table PATH: key=Heading, ...}} (a list in the result),
	{{assumed}}, {{warnings}}, {{error}}, or a dotted path such as {{totals.actual_qty}}. A value the
	result does not have becomes empty."""
	content = result.content if result is not None and isinstance(result.content, Mapping) else {}
	filled = PLACEHOLDER.sub(lambda found: _value(found.group(1), content), template)
	return re.sub(r"\n{3,}", "\n\n", filled).strip()


def placeholders(template: str) -> list[str]:
	return [found.group(1) for found in PLACEHOLDER.finditer(template)]


def _value(name: str, content: Mapping[str, Any]) -> str:
	facts = [str(fact) for fact in content.get("key_facts") or []]
	if name == "summary":
		return str(content.get("summary") or content.get("verdict") or (facts[0] if facts else ""))
	if name == "facts":
		return " ".join(facts)
	if name.startswith("fact "):
		index = int(name.split()[1]) - 1
		return facts[index] if 0 <= index < len(facts) else ""
	if name == "table":
		display = content.get("display") or {}
		return _table(display.get("columns") or [], display.get("rows") or [])
	if name.startswith("table "):
		path, _sep, spec = name[len("table ") :].partition(":")
		pairs = [part.split("=", 1) for part in spec.split(",") if "=" in part]
		rows = _path(content, path.strip()) or []
		return _table(
			[heading.strip() for _key, heading in pairs],
			[
				[_show(row.get(key.strip())) for key, _heading in pairs]
				for row in rows
				if isinstance(row, Mapping)
			],
		)
	if name in ("assumed", "warnings"):
		return " ".join(str(line) for line in content.get(name) or [])
	if name == "error":
		return str(content.get("message") or "")
	return _show(_path(content, name))


def _path(content: Mapping[str, Any], path: str) -> Any:
	value: Any = content
	for part in path.split("."):
		if isinstance(value, Mapping):
			value = value.get(part)
		elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
			value = value[int(part)]
		else:
			return None
	return value


def _show(value: Any) -> str:
	if value is None:
		return ""
	if isinstance(value, bool):
		return "Yes" if value else "No"
	if isinstance(value, int | float):
		return f"{value:,.2f}".rstrip("0").rstrip(".")
	return str(value)


def _table(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
	if not columns or not rows:
		return ""
	lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
	lines += ["| " + " | ".join(_show(cell) for cell in row) + " |" for row in rows[:TABLE_ROWS]]
	if len(rows) > TABLE_ROWS:
		lines.append(f"\n{len(rows) - TABLE_ROWS} more not shown.")
	return "\n".join(lines)


def chunks(text: str) -> list[str]:
	"""Split text into a few words at a time, so it streams like a model's reply."""
	pieces = re.findall(r"\S+\s*|\s+", text)
	return ["".join(pieces[i : i + CHUNK_WORDS]) for i in range(0, len(pieces), CHUNK_WORDS)]


@dataclass
class ReplayClient:
	"""Answers from a `ReplayScript`. `on_play` hears which entry each question matched (None for the
	fallback), for the operator's log."""

	script: ReplayScript
	on_play: Callable[[str, str | None], None] | None = None
	_steps: list[ReplayStep] = field(default_factory=list)

	def stream_turn(
		self,
		*,
		system: str,
		messages: Sequence[Message],
		tools: Sequence[ToolSchema],
		on_text: Callable[[str], None],
		on_reset: Callable[[], None],
		should_stop: Callable[[], bool],
		timeout: float | None = None,
	) -> AssistantTurn:
		last = messages[-1] if messages else None
		results = [block for block in (last.blocks if last else ()) if isinstance(block, ToolResultBlock)]
		if last is not None and last.role == "user" and not results:
			asked = _typed_text(last)
			entry = self.script.match(asked)
			if self.on_play:
				self.on_play(asked, entry.key if entry else None)
			self._steps = list(entry.steps) if entry else [ReplayStep(say=self.script.fallback)]
		step = self._steps.pop(0) if self._steps else ReplayStep()
		result = results[-1] if results else None
		if result is not None and result.is_error and step.if_error is not None:
			self._steps = []
			text, calls = fill(step.if_error, result), ()
		else:
			text = fill(step.say, result)
			calls = tuple(
				ToolCallBlock(f"replay_{uuid.uuid4().hex[:12]}", name, dict(args))
				for name, args in step.tool_calls
			)
		spoken: list[str] = []
		for piece in chunks(text):
			if should_stop():
				return AssistantTurn("".join(spoken), (), "stopped", Usage(), MODEL, None)
			spoken.append(piece)
			on_text(piece)
		return AssistantTurn(
			"".join(spoken), calls, "tool_use" if calls else "end_turn", Usage(), MODEL, None
		)
