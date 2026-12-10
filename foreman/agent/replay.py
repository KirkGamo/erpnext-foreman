"""Replay mode: the demo prompts answered from a committed script, with real tool calls.

The script holds only the model's side: which tools to call with what input, and the words around
the results. The tools run as usual against the live site, and the words quote their results through
placeholders, so the figures on screen are always today's. A prompt is matched loosely (case,
punctuation and small wording changes do not matter), but every number and code in it must agree,
each prompt names the words a question must hold (the customer, the project, who owes whom), and a
question that says not to do something or to undo it is never matched. So a scripted order for 2,000
M20 bolts never answers a question about 500 bolts, M24 bolts or cancelling the order. Anything else
gets a fallback answer that suggests what to ask.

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
	typed_text,
)

MODEL = "scripted"
# How alike a question and a scripted phrasing must be (Dice coefficient over their words).
THRESHOLD = 0.6
# Words that carry no meaning for matching.
STOPWORDS = frozenset(
	"a an and are at be can do does for from have how i in is it me of on or our please show that the "
	"them these this those to us we what which who with you".split()
)
# A question that says not to do something, or to undo it, is never answered from the script.
NEGATIONS = (
	"don't",
	"dont",
	"do not",
	"does not",
	"not",
	"no longer",
	"never",
	"cancel",
	"delete",
	"remove",
	"stop",
	"undo",
	"instead of",
	"without",
)
TABLE_ROWS = 8
# Rows an {{each ...}} placeholder repeats its words for, such as one reminder per customer.
EACH_ROWS = 5
CHUNK_WORDS = 3
PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
ROW_FIELD = re.compile(r"\[\[\s*([^\[\]]+?)\s*\]\]")


def words(text: str) -> list[str]:
	"""Lower-case words and codes, with thousands separators dropped: "2,000 M20 bolts?" gives
	["2000", "m20", "bolts"]. Hyphenated codes such as PF-18 and contractions such as don't stay
	whole."""
	text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.casefold().replace("\u2019", "'"))
	return re.findall(r"[a-z0-9]+(?:[-.'][a-z0-9]+)*", text)


def identifiers(text: str) -> frozenset[str]:
	"""Every word with a digit in it: quantities, days and codes such as 310UB40, M20 or PF-18. Two
	questions about different identifiers are different questions."""
	return frozenset(word for word in words(text) if any(char.isdigit() for char in word))


def has_phrase(text: str, phrase: str) -> bool:
	"""Whether the words of `phrase` appear together, as whole words, in `text`."""
	return f" {' '.join(words(phrase))} " in f" {' '.join(words(text))} "


def negated(text: str) -> bool:
	return any(has_phrase(text, phrase) for phrase in NEGATIONS)


def similarity(asked: str, phrasing: str) -> float:
	"""How alike two questions are, from 0 to 1, ignoring stopwords. Their identifiers (numbers and
	codes) must be exactly the same, or the similarity is 0."""
	if identifiers(asked) != identifiers(phrasing):
		return 0.0
	a = {word for word in words(asked) if word not in STOPWORDS}
	b = {word for word in words(phrasing) if word not in STOPWORDS}
	if not a or not b:
		return 0.0
	return 2 * len(a & b) / (len(a) + len(b))


@dataclass(frozen=True)
class FromResult:
	"""A tool input taken from an earlier tool's result in the conversation: the list `source` of the
	latest `tool` result becomes the input `target`, each row mapped by `fields` (input field: result
	field). Without such a result the turn says `missing` instead."""

	tool: str
	source: str
	target: str
	fields: Mapping[str, str]
	missing: str

	@classmethod
	def from_data(cls, data: Mapping[str, Any]) -> FromResult:
		return cls(data["tool"], data["source"], data["target"], dict(data["fields"]), data["missing"])

	def rows(self, messages: Sequence[Message]) -> list[dict[str, Any]] | None:
		calls = {
			block.id: block.name
			for message in messages
			for block in message.blocks
			if isinstance(block, ToolCallBlock)
		}
		for message in reversed(messages):
			for block in reversed(message.blocks):
				if (
					isinstance(block, ToolResultBlock)
					and not block.is_error
					and calls.get(block.call_id) == self.tool
					and isinstance(block.content, Mapping)
				):
					found = [
						{field: row.get(key) for field, key in self.fields.items()}
						for row in block.content.get(self.source) or []
						if isinstance(row, Mapping)
					]
					return found or None
		return None


@dataclass(frozen=True)
class ReplayStep:
	"""One model reply in a scripted turn: words, then tool calls. When the previous round's tools
	returned an error, `if_error` is said instead and the turn ends."""

	say: str = ""
	tool_calls: tuple[tuple[str, Mapping[str, Any]], ...] = ()
	if_error: str | None = None
	from_result: FromResult | None = None

	@classmethod
	def from_data(cls, data: Mapping[str, Any]) -> ReplayStep:
		return cls(
			say=data.get("say", ""),
			tool_calls=tuple(
				(call["name"], dict(call.get("input", {}))) for call in data.get("tool_calls", ())
			),
			if_error=data.get("if_error"),
			from_result=FromResult.from_data(data["from_result"]) if data.get("from_result") else None,
		)


@dataclass(frozen=True)
class ReplayEntry:
	"""One demo prompt: the ways it may be asked, the words a question must hold to be this prompt
	(each group in `require` needs one of its phrases), and the steps that answer it."""

	key: str
	prompts: tuple[str, ...]
	steps: tuple[ReplayStep, ...]
	require: tuple[tuple[str, ...], ...] = ()

	@classmethod
	def from_data(cls, data: Mapping[str, Any]) -> ReplayEntry:
		return cls(
			key=data["name"],
			prompts=tuple(data["prompts"]),
			steps=tuple(ReplayStep.from_data(step) for step in data["steps"]),
			require=tuple(tuple(group) for group in data.get("require", ())),
		)

	def score(self, asked: str) -> float:
		if not all(any(has_phrase(asked, phrase) for phrase in group) for group in self.require):
			return 0.0
		return max(similarity(asked, phrasing) for phrasing in self.prompts)


@dataclass(frozen=True)
class ReplayScript:
	entries: tuple[ReplayEntry, ...]
	fallback: str
	pause_ms: int = 0
	# Follows the fallback when the asker has questions the script answers; {0} is those questions,
	# quoted with their own closing punctuation.
	suggest: str = "Try asking {0}"

	@classmethod
	def from_data(cls, data: Mapping[str, Any]) -> ReplayScript:
		return cls(
			entries=tuple(ReplayEntry.from_data(entry) for entry in data["entries"]),
			fallback=data["fallback"],
			pause_ms=int(data.get("pause_ms", 0)),
			suggest=data.get("suggest", "Try asking {0}"),
		)

	def fallback_for(self, suggestions: Sequence[str]) -> str:
		"""The fallback answer, suggesting those of the asker's own starter prompts the script
		answers, so nobody is pointed at a question they may not ask."""
		answerable = [text for text in dict.fromkeys(suggestions) if self.match(text)][:3]
		if not answerable:
			return self.fallback
		quoted = [f'"{text}"' for text in answerable]
		joined = quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " or " + quoted[-1]
		return f"{self.fallback} {self.suggest.format(joined)}"

	def match(self, asked: str) -> ReplayEntry | None:
		"""The entry the question is closest to, if it is close enough; the first on a tie. A question
		that says not to do something, or to undo it, matches nothing."""
		if negated(asked):
			return None
		best, best_score = None, 0.0
		for entry in self.entries:
			score = entry.score(asked)
			if score > best_score:
				best, best_score = entry, score
		return best if best_score >= THRESHOLD else None


def fill(template: str, result: ToolResultBlock | None) -> str:
	"""Put a tool result into the words. Placeholders: {{summary}}, {{facts}}, {{fact N}} (from 1),
	{{table}} (the result's display), {{table PATH: key=Heading, ...}} (a list in the result),
	{{each PATH: words}} (the words once for each row of a list in the result, with [[key]] for the
	row's values), {{assumed}}, {{warnings}}, {{error}}, or a dotted path such as
	{{totals.actual_qty}}. A value the result does not have becomes empty."""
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
	if name.startswith("each "):
		path, _sep, template = name[len("each ") :].partition(":")
		rows = [row for row in _path(content, path.strip()) or [] if isinstance(row, Mapping)]
		blocks = [
			ROW_FIELD.sub(lambda found, row=row: _show(_path(row, found.group(1))), template.strip())
			for row in rows[:EACH_ROWS]
		]
		if len(rows) > EACH_ROWS:
			blocks.append(f"{len(rows) - EACH_ROWS} more not shown.")
		return "\n\n".join(blocks)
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


def _cell(value: Any) -> str:
	"""A table cell: a pipe would end the cell and a line break the row."""
	return re.sub(r"\s*[\r\n]+\s*", " ", _show(value)).replace("|", "\\|")


def _table(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
	if not columns or not rows:
		return ""
	lines = ["| " + " | ".join(_cell(column) for column in columns) + " |", "|" + "---|" * len(columns)]
	lines += ["| " + " | ".join(_cell(cell) for cell in row) + " |" for row in rows[:TABLE_ROWS]]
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
	fallback), for the operator's log. `suggestions` are the asker's starter prompts, for the
	fallback."""

	script: ReplayScript
	on_play: Callable[[str, str | None], None] | None = None
	suggestions: tuple[str, ...] = ()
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
			asked = typed_text(last)
			entry = self.script.match(asked)
			if self.on_play:
				self.on_play(asked, entry.key if entry else None)
			self._steps = (
				list(entry.steps) if entry else [ReplayStep(say=self.script.fallback_for(self.suggestions))]
			)
		step = self._steps.pop(0) if self._steps else ReplayStep()
		result = results[-1] if results else None
		if result is not None and result.is_error and step.if_error is not None:
			self._steps = []
			text, calls = fill(step.if_error, result), ()
		else:
			text = fill(step.say, result)
			extra: dict[str, Any] = {}
			if step.from_result is not None:
				rows = step.from_result.rows(messages)
				if rows is None:
					self._steps = []
					text, step = step.from_result.missing, ReplayStep()
				else:
					extra = {step.from_result.target: rows}
			calls = tuple(
				ToolCallBlock(f"replay_{uuid.uuid4().hex[:12]}", name, {**args, **extra})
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


@dataclass(frozen=True)
class Switch:
	"""What `bench foreman-replay` does: the site config value to write (True on, False off, None to
	leave it), and what to tell the operator."""

	turn_on: bool | None
	message: str


def switch(state: str, site: str, on: bool, provider: str) -> Switch:
	"""Decide `bench foreman-replay on|off|status` from whether replay is on in site config and the
	provider Foreman Settings names. Replay never changes Foreman Settings."""
	scripted = provider == "scripted"
	warning = (
		" Warning: Foreman Settings names the scripted provider, so with replay off new conversations "
		"get the built-in scripted replies, not a model. Set the provider on Foreman Settings."
		if scripted
		else ""
	)
	if state == "status":
		using = "the demo script (replay)" if on else f"the {provider} provider"
		return Switch(
			None,
			f"Replay is {'on' if on else 'off'} for {site} (site config foreman_replay is "
			f"{'set' if on else 'not set'}). Foreman Settings provider: {provider}. New conversations "
			f"use {using}.{warning}",
		)
	if state == "on":
		if on:
			return Switch(None, f"Replay is already on for {site}; nothing changed.")
		return Switch(
			True,
			f"Replay is on for {site}. New conversations answer the demo prompts from the script; a "
			"conversation already open ends at its next message, with a prompt to start a new one. "
			"This applies to the next message, in every process. Each replayed question is logged to "
			"logs/foreman.log.",
		)
	if not on:
		return Switch(None, f"Replay was not on for {site}; nothing changed.{warning}")
	return Switch(
		False,
		f"Replay is off for {site}. New conversations use the {provider} provider; a replay "
		f"conversation already open ends at its next message.{warning}",
	)
