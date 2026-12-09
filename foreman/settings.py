"""Foreman Settings as the rest of the app reads it (docs/contracts.md section 6)."""

import os
from dataclasses import dataclass, field

import frappe

from foreman.agent.actions import CREATABLE, Caps
from foreman.agent.loop import Limits
from foreman.defaults import (
	DEFAULT_DOCTYPES,
	DEFAULT_EFFORT,
	DEFAULT_PROVIDER,
	DEFAULT_REPORTS,
	EFFORTS,
	KEY_ENVIRONMENT,
	NEVER_ALLOWED,
	OPENAI_COMPATIBLE,
	PROVIDERS,
	SCRIPTED,
	resolve_model,
)

SETTINGS = "Foreman Settings"
# Set once the default allowlists have been written, so a later migrate never puts back a row an
# administrator removed.
ALLOWLISTS_SEEDED = "foreman_allowlists_seeded"
# Set once the record types Foreman may draft have been marked Allow create, for the same reason.
WRITES_SEEDED = "foreman_writes_seeded"


@dataclass(frozen=True)
class AllowedDocType:
	doctype: str
	allow_create: bool = False
	allow_update: bool = False
	allow_submit: bool = False


@dataclass(frozen=True)
class Config:
	enabled: bool
	provider: str
	# The model a new session pins: the setting, or the provider's default when it is blank.
	model: str
	effort: str
	base_url: str
	anthropic_fallbacks: bool
	limits: Limits
	messages_per_hour: int
	action_expiry_minutes: int
	allowed_doctypes: dict[str, AllowedDocType]
	allowed_reports: frozenset[str]
	caps: Caps = field(default_factory=Caps)
	# Never shown in a repr, so a logged config cannot leak it.
	api_key: str = field(default="", repr=False)

	@property
	def configured(self) -> bool:
		"""Whether a turn could reach a model: scripted needs nothing, the others need their key or
		endpoint."""
		if self.provider == SCRIPTED:
			return True
		if self.provider == OPENAI_COMPATIBLE:
			return bool(self.base_url and self.model)
		return bool(self.api_key and self.model)


def _int(value: object, default: int) -> int:
	number = frappe.utils.cint(value)
	return number if number > 0 else default


def _float(value: object, default: float) -> float:
	number = frappe.utils.flt(value)
	return number if number > 0 else default


def load_config() -> Config:
	doc = frappe.get_single(SETTINGS)
	provider = doc.provider if doc.provider in PROVIDERS else DEFAULT_PROVIDER
	api_key = doc.get_password("api_key", raise_exception=False) or ""
	if not api_key and provider in KEY_ENVIRONMENT:
		api_key = os.environ.get(KEY_ENVIRONMENT[provider], "")
	defaults = Limits()
	return Config(
		enabled=bool(doc.enabled),
		provider=provider,
		model=resolve_model(provider, doc.model),
		effort=doc.effort if doc.effort in EFFORTS else DEFAULT_EFFORT,
		base_url=(doc.base_url or "").strip(),
		anthropic_fallbacks=bool(doc.anthropic_fallbacks),
		limits=Limits(
			max_tool_rounds=_int(doc.max_tool_rounds, defaults.max_tool_rounds),
			turn_timeout_seconds=_int(doc.turn_timeout_seconds, defaults.turn_timeout_seconds),
			max_turn_tokens=_int(doc.max_turn_tokens, defaults.max_turn_tokens),
		),
		messages_per_hour=_int(doc.messages_per_hour, 30),
		action_expiry_minutes=_int(doc.action_expiry_minutes, 30),
		allowed_doctypes={
			row.document_type: AllowedDocType(
				row.document_type, bool(row.allow_create), bool(row.allow_update), bool(row.allow_submit)
			)
			for row in doc.allowed_doctypes
			if row.document_type and row.document_type not in NEVER_ALLOWED
		},
		allowed_reports=frozenset(row.report for row in doc.allowed_reports if row.report),
		caps=Caps(
			max_lines=_int(doc.get("max_action_lines"), Caps.max_lines),
			max_quantity=_float(doc.get("max_action_quantity"), Caps.max_quantity),
			max_value=_float(doc.get("max_action_value"), Caps.max_value),
			max_per_session=_int(doc.get("max_actions_per_session"), Caps.max_per_session),
		),
		api_key=api_key,
	)


def ensure_defaults() -> None:
	"""Fill in Foreman Settings on install and migrate without overwriting an administrator's edits.

	A field gets its default only if it has never been stored, and the allowlists are seeded once.
	"""
	doc = frappe.get_single(SETTINGS)
	stored = frappe.db.get_singles_dict(SETTINGS)
	changed = False
	for df in doc.meta.fields:
		if df.default not in (None, "") and df.fieldname not in stored:
			doc.set(df.fieldname, df.default)
			changed = True
	if not frappe.db.get_default(ALLOWLISTS_SEEDED):
		present = {row.document_type for row in doc.allowed_doctypes}
		for doctype in DEFAULT_DOCTYPES:
			if doctype not in present and frappe.db.exists("DocType", doctype):
				doc.append("allowed_doctypes", {"document_type": doctype})
		reports = {row.report for row in doc.allowed_reports}
		for report in DEFAULT_REPORTS:
			if report not in reports and frappe.db.exists("Report", report):
				doc.append("allowed_reports", {"report": report})
		frappe.db.set_default(ALLOWLISTS_SEEDED, "1")
		changed = True
	if not frappe.db.get_default(WRITES_SEEDED):
		rows = {row.document_type: row for row in doc.allowed_doctypes}
		for doctype in sorted(CREATABLE):
			if doctype in rows:
				rows[doctype].allow_create = 1
			elif frappe.db.exists("DocType", doctype):
				doc.append("allowed_doctypes", {"document_type": doctype, "allow_create": 1})
		frappe.db.set_default(WRITES_SEEDED, "1")
		changed = True
	if changed:
		doc.flags.ignore_permissions = True
		doc.save()
