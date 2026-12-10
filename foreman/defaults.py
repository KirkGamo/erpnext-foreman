"""Defaults for Foreman Settings that do not need Frappe (docs/contracts.md section 6)."""

from typing import Final

GEMINI: Final = "gemini"
ANTHROPIC: Final = "anthropic"
OPENAI_COMPATIBLE: Final = "openai_compatible"
SCRIPTED: Final = "scripted"

PROVIDERS: Final = (GEMINI, ANTHROPIC, OPENAI_COMPATIBLE, SCRIPTED)
DEFAULT_PROVIDER: Final = GEMINI
DEFAULT_EFFORT: Final = "low"
EFFORTS: Final = ("low", "medium", "high")

# The model a provider uses when the setting is blank. Kept here rather than read from the client
# modules so that accepting a message never imports an SDK. A unit test checks they agree.
DEFAULT_MODELS: Final = {
	GEMINI: "gemini-3.5-flash-lite",
	ANTHROPIC: "claude-opus-5-5",
	OPENAI_COMPATIBLE: "",
	SCRIPTED: "scripted",
}

# The site config key that turns replay mode on, and the model a replay conversation pins. Replay
# lives only in site config, so restoring or snapshotting the database never turns it on or off.
REPLAY_KEY: Final = "foreman_replay"
REPLAY_MODEL: Final = "replay"

# Where the key comes from when the setting is blank.
KEY_ENVIRONMENT: Final = {GEMINI: "GEMINI_API_KEY", ANTHROPIC: "ANTHROPIC_API_KEY"}

# Record types a steel fabricator's assistant needs to read. Communication and Email Queue are never
# allowed (section 1.2, rule 7).
DEFAULT_DOCTYPES: Final = (
	"Item",
	"Bin",
	"Warehouse",
	"BOM",
	"Work Order",
	"Job Card",
	"Material Request",
	"Purchase Order",
	"Purchase Receipt",
	"Purchase Invoice",
	"Supplier",
	"Supplier Quotation",
	"Item Price",
	"Sales Order",
	"Quotation",
	"Delivery Note",
	"Sales Invoice",
	"Customer",
	"Payment Entry",
	"Project",
	"Task",
	"Stock Entry",
	"Stock Ledger Entry",
	"Batch",
	"Serial and Batch Bundle",
	"Company",
	"Cost Center",
)
# ERPNext 16.63 has no "BOM Stock Report"; "BOM Stock Analysis" is the report that compares a BOM
# with stock.
DEFAULT_REPORTS: Final = (
	"Accounts Receivable",
	"Accounts Payable",
	"Stock Balance",
	"Stock Projected Qty",
	"BOM Stock Analysis",
	"Purchase Order Analysis",
	"Sales Order Analysis",
)
NEVER_ALLOWED: Final = frozenset({"Communication", "Email Queue"})
# Record types an allowlist row can only let Foreman add, never read through the read tools: a
# comment row turns on add_comment and nothing else.
WRITE_ONLY: Final = frozenset({"Comment"})


def resolve_model(provider: str, model: str | None) -> str:
	"""The model a session pins: the setting, or the provider's default when it is blank."""
	return (model or "").strip() or DEFAULT_MODELS.get(provider, "")
