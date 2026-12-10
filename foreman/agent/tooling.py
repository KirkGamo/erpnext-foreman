"""Tool types and the tool registry (docs/contracts.md section 1).

Handlers that touch Frappe live in `foreman/tools/`; this module only describes them and runs them.
"""

import dataclasses
import hashlib
import json
import re
import string
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, Literal, TypedDict

from pydantic import BaseModel, JsonValue, ValidationError

TOOL_NAME: Final = re.compile(r"^[a-z][a-z0-9_]{2,47}$")
# Rows a tool may return to the model in one result (section 1.2, rule 3).
MAX_ROWS: Final = 50


class ToolKind(StrEnum):
	READ = "read"
	# Never executes: a write tool stores a pending action for a person to sign off.
	WRITE = "write"


@dataclass(frozen=True)
class UserContext:
	user: str
	full_name: str
	roles: tuple[str, ...]
	company: str
	currency: str
	time_zone: str


@dataclass(frozen=True)
class PageContext:
	view: Literal["form", "list", "workspace", "other"]
	doctype: str | None
	docname: str | None
	route: str


@dataclass(frozen=True)
class ToolContext:
	user: UserContext
	session_id: str
	turn_id: str
	call_id: str
	page: PageContext | None
	now: datetime


@dataclass(frozen=True)
class Trace:
	doctype: str | None
	report: str | None
	filters: tuple[str, ...]
	row_count: int
	total_count: int | None
	list_route: str | None


@dataclass(frozen=True)
class DocRef:
	doctype: str
	name: str
	title: str | None
	status: str | None
	indicator: str | None


@dataclass(frozen=True)
class ToolResult:
	content: JsonValue
	summary: str
	trace: Trace | None = None
	refs: tuple[DocRef, ...] = ()
	action_id: str | None = None
	is_error: bool = False
	# Why an error result is a refusal, for counting: "permission" (the user's ERPNext permission) or
	# "allowlist" (Foreman's settings). None for every other result. The model never sees it.
	refusal: str | None = None


@dataclass(frozen=True)
class ToolSpec:
	name: str
	description: str
	input_model: type[BaseModel]
	kind: ToolKind
	activity: str
	handler: Callable[[BaseModel, ToolContext], ToolResult]


class ToolSchema(TypedDict):
	name: str
	description: str
	input_schema: dict[str, JsonValue]


class ToolError(Exception):
	"""An expected failure a handler can raise instead of building the error result itself.

	`message` goes to the model; `summary` is the line the user sees in the trace; `refusal` says
	when the failure is a refusal ("permission" or "allowlist", see `ToolResult.refusal`).
	"""

	def __init__(self, message: str, *, summary: str | None = None, refusal: str | None = None) -> None:
		super().__init__(message)
		self.message = message
		self.summary = summary
		self.refusal = refusal


class ToolContractError(RuntimeError):
	"""A handler broke a rule of section 1.2. This is a bug in the handler, not something the model did."""


def to_json(value: Any) -> Any:
	"""Turn tool types (dataclasses, tuples) into plain JSON values for events and storage."""
	if dataclasses.is_dataclass(value) and not isinstance(value, type):
		return {field.name: to_json(getattr(value, field.name)) for field in dataclasses.fields(value)}
	if isinstance(value, list | tuple):
		return [to_json(item) for item in value]
	if isinstance(value, dict):
		return {key: to_json(item) for key, item in value.items()}
	return value


def canonical_json(value: Any) -> str:
	"""The same bytes for the same value in every process, whatever order its keys were built in."""
	return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class _KeepMissing(dict):
	def __missing__(self, key: str) -> str:
		return "{" + key + "}"


def _identity(text: str) -> str:
	return text


class ToolRegistry:
	"""Every tool the model can use, in registration order.

	`translate` turns the user-facing strings this registry writes itself (activity labels and the
	summaries of error results) into the user's language. The Frappe side passes `frappe._`.
	"""

	def __init__(self, translate: Callable[[str], str] = _identity) -> None:
		self.translate = translate
		self._specs: dict[str, ToolSpec] = {}

	def __len__(self) -> int:
		return len(self._specs)

	def __contains__(self, name: object) -> bool:
		return name in self._specs

	def register(self, spec: ToolSpec) -> None:
		if not TOOL_NAME.match(spec.name):
			raise ValueError(f"invalid tool name: {spec.name!r}")
		if spec.name in self._specs:
			raise ValueError(f"tool already registered: {spec.name}")
		if not spec.description.strip():
			raise ValueError(f"tool {spec.name} has no description")
		if not (isinstance(spec.input_model, type) and issubclass(spec.input_model, BaseModel)):
			raise ValueError(f"tool {spec.name} needs a Pydantic input model")
		if spec.input_model.model_config.get("extra") != "forbid":
			raise ValueError(f"the input model of {spec.name} must set extra='forbid'")
		if not isinstance(spec.kind, ToolKind):
			raise ValueError(f"tool {spec.name} has an unknown kind: {spec.kind!r}")
		self._specs[spec.name] = spec

	def get(self, name: str) -> ToolSpec:
		return self._specs[name]

	def schemas(self) -> list[ToolSchema]:
		return [
			ToolSchema(
				name=spec.name,
				description=spec.description,
				input_schema=spec.input_model.model_json_schema(),
			)
			for spec in self._specs.values()
		]

	def fingerprint(self) -> str:
		"""SHA-256 of the schemas as canonical JSON. A session records it and closes when it changes."""
		return hashlib.sha256(canonical_json(self.schemas()).encode("utf-8")).hexdigest()

	def activity_label(self, name: str, raw_input: JsonValue) -> str:
		"""The present-tense line shown while a tool runs, filled in from the model's input.

		A placeholder the input does not supply stays as written, so a bad input never breaks the label.
		"""
		spec = self._specs.get(name)
		if spec is None:
			return name
		values = _KeepMissing(raw_input) if isinstance(raw_input, Mapping) else _KeepMissing()
		try:
			return string.Formatter().vformat(self.translate(spec.activity), (), values)
		except ValueError, IndexError, AttributeError, KeyError:
			return self.translate(spec.activity)

	def run(self, name: str, raw_input: JsonValue, ctx: ToolContext) -> ToolResult:
		"""Validate the input, call the handler and check what it returned.

		Unknown tools, invalid input and `ToolError` become error results the model can read. Any other
		exception from the handler propagates: the loop logs it and turns it into an error result.
		"""
		spec = self._specs.get(name)
		if spec is None:
			return ToolResult(
				content={"error": "unknown_tool", "message": f"There is no tool named {name!r}."},
				summary=self.translate("Could not use a tool that does not exist"),
				is_error=True,
			)
		try:
			tool_input = spec.input_model.model_validate(raw_input)
		except ValidationError as error:
			return ToolResult(
				content={
					"error": "invalid_input",
					"message": "The input does not match the tool's schema. Fix these fields and call it again.",
					"fields": [
						{
							"field": ".".join(str(part) for part in issue["loc"]) or "(input)",
							"problem": issue["msg"],
						}
						for issue in error.errors(include_url=False)
					],
				},
				summary=self.translate("Could not run {0}: the input was not valid").format(name),
				is_error=True,
			)
		try:
			result = spec.handler(tool_input, ctx)
		except ToolError as error:
			return ToolResult(
				content={"error": "failed", "message": error.message},
				summary=error.summary or self.translate("Could not run {0}").format(name),
				is_error=True,
				refusal=error.refusal,
			)
		return self._checked(spec, result)

	@staticmethod
	def _checked(spec: ToolSpec, result: object) -> ToolResult:
		if not isinstance(result, ToolResult):
			raise ToolContractError(f"{spec.name} returned {type(result).__name__}, not a ToolResult")
		if spec.kind is ToolKind.READ and result.action_id is not None:
			raise ToolContractError(f"read tool {spec.name} returned an action")
		if spec.kind is ToolKind.WRITE and not result.is_error and not result.action_id:
			raise ToolContractError(f"write tool {spec.name} succeeded without proposing an action")
		if result.trace is not None and result.trace.row_count > MAX_ROWS:
			raise ToolContractError(
				f"{spec.name} returned {result.trace.row_count} rows; the limit is {MAX_ROWS}"
			)
		try:
			canonical_json(result.content)
		except (TypeError, ValueError) as error:
			raise ToolContractError(f"{spec.name} returned content that is not JSON: {error}") from error
		return result
