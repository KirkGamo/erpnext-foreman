"""Foreman Settings as the rest of the app reads it (docs/contracts.md section 6)."""

import os
from dataclasses import dataclass, field
from decimal import Decimal

import frappe

from foreman.agent.actions import Caps
from foreman.agent.loop import Limits
from foreman.cost import Prices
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
	REPLAY_KEY,
	REPLAY_MODEL,
	SCRIPTED,
	resolve_model,
)

SETTINGS = "Foreman Settings"
# Set once the default allowlists have been written, so a later migrate never puts back a row an
# administrator removed. No row is written with Allow create: writes are something an administrator
# turns on (the demo seed does it for the demo site).
ALLOWLISTS_SEEDED = "foreman_allowlists_seeded"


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
	# The provider Foreman Settings names, whose key and endpoint these are. It differs from
	# `provider` only while replay is on.
	settings_provider: str = ""
	# Whether MCP clients may call the read tools (foreman/mcp), and how often per user an hour.
	mcp_enabled: bool = False
	mcp_calls_per_hour: int = 120
	# What tokens cost, for the estimate stored on each turn (foreman/cost.py).
	prices: Prices = field(default_factory=Prices)

	@property
	def configured(self) -> bool:
		"""Whether a new conversation could reach its model."""
		return self.can_run(self.provider, self.model)

	def can_run(self, provider: str, model: str) -> bool:
		"""Whether a conversation pinned to this provider and model can run: scripted needs nothing,
		the others need the settings to name that provider, with its key or endpoint."""
		if provider == SCRIPTED:
			return True
		if provider != (self.settings_provider or self.provider):
			return False
		if provider == OPENAI_COMPATIBLE:
			return bool(self.base_url and model)
		return bool(self.api_key and model)


def _int(value: object, default: int) -> int:
	number = frappe.utils.cint(value)
	return number if number > 0 else default


def _float(value: object, default: float) -> float:
	number = frappe.utils.flt(value)
	return number if number > 0 else default


def replay_on() -> bool:
	"""Whether site config turns replay mode on (`bench foreman-replay on`).

	Read from site_config.json each time, not from `frappe.conf`: a web process keeps its copy of the
	site config for up to a minute, so web and worker processes could disagree after a switch. The
	file read is small, and the answer is the same in every process the moment the file changes.
	"""
	from frappe.config import get_site_config

	return bool(get_site_config().get(REPLAY_KEY))


def load_config() -> Config:
	doc = frappe.get_single(SETTINGS)
	provider = doc.provider if doc.provider in PROVIDERS else DEFAULT_PROVIDER
	api_key = doc.get_password("api_key", raise_exception=False) or ""
	if not api_key and provider in KEY_ENVIRONMENT:
		api_key = os.environ.get(KEY_ENVIRONMENT[provider], "")
	settings_provider = provider
	model = resolve_model(provider, doc.model)
	if replay_on():
		# Replay overrides the provider for new turns without changing Foreman Settings: see
		# foreman-replay. The key stays, for a conversation accepted just before the switch.
		provider, model = SCRIPTED, REPLAY_MODEL
	defaults = Limits()
	return Config(
		enabled=bool(doc.enabled),
		provider=provider,
		model=model,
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
		settings_provider=settings_provider,
		mcp_enabled=bool(doc.get("mcp_enabled")),
		mcp_calls_per_hour=_int(doc.get("mcp_calls_per_hour"), 120),
		prices=prices(doc),
	)


def _price(value: object) -> Decimal:
	return max(Decimal(str(frappe.utils.flt(value))), Decimal(0))


def prices(doc: object | None = None) -> Prices:
	"""The token prices in Foreman Settings. Empty or negative prices count as 0."""
	doc = doc or frappe.get_single(SETTINGS)
	return Prices(
		currency=doc.get("cost_currency") or Prices.currency,
		input=_price(doc.get("price_input")),
		cached_input=_price(doc.get("price_cached_input")),
		cache_write=_price(doc.get("price_cache_write")),
		output=_price(doc.get("price_output")),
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
	if changed:
		doc.flags.ignore_permissions = True
		doc.save()
