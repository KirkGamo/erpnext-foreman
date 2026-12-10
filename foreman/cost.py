"""The estimated cost of a turn and the figures the usage dashboard shows. No Frappe imports.

A turn's cost is worked out once, when it finishes, from the token counts the provider reported and
the prices in Foreman Settings at that moment, and stored on the turn. A later price change applies
to later turns only, so the history is never rewritten. Every figure is an estimate: the provider's
invoice is the record of what was charged.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from foreman.agent.llm import Usage
from foreman.defaults import REPLAY_MODEL, SCRIPTED

# Who answered a turn, as the Foreman Chat Turn field `answered_by` stores it. Only the model's
# turns are model usage; replayed and scripted turns call no model and cost nothing.
MODEL: Final = "Model"
REPLAY: Final = "Replay"
SCRIPT: Final = "Scripted"
# A turn whose `answered_by` was never set and could not be worked out. Not stored; the dashboard
# counts such turns apart rather than as the model's.
UNKNOWN: Final = "Unknown"

# Prices are per million tokens. Costs are kept to six decimal places, enough for a single turn on a
# cheap model to show as more than zero, and summed before any display rounding.
PER: Final = Decimal(1_000_000)
COST_PLACES: Final = Decimal("0.000001")


@dataclass(frozen=True)
class Prices:
	"""What one million tokens of each kind cost, in `currency`. Cache reads and writes are priced
	apart because providers price them apart; a provider that reports neither leaves them at zero."""

	currency: str = "USD"
	input: Decimal = Decimal(0)
	cached_input: Decimal = Decimal(0)
	cache_write: Decimal = Decimal(0)
	output: Decimal = Decimal(0)


def answered_by(provider: str, model: str) -> str:
	"""`Model` for a conversation with a real model, `Replay` for replay mode, `Scripted` for the
	scripted provider's built-in or configured replies."""
	if provider != SCRIPTED:
		return MODEL
	return REPLAY if model == REPLAY_MODEL else SCRIPT


def sessions_by_answerer(sessions: Iterable[Mapping[str, object]]) -> dict[str, list[str]]:
	"""Conversations grouped by who answered them, from the provider and model each one pinned when
	it began, for setting `answered_by` on turns from before it was recorded. A conversation with no
	provider stored is left out: its turns stay unknown rather than guessed."""
	groups: dict[str, list[str]] = {}
	for session in sessions:
		provider = str(session.get("provider") or "")
		if not provider:
			continue
		kind = answered_by(provider, str(session.get("model") or ""))
		groups.setdefault(kind, []).append(str(session["name"]))
	return groups


def _tokens(value: int | None) -> Decimal:
	"""A count the provider did not report is taken as zero, never guessed."""
	return Decimal(max(int(value or 0), 0))


def _price(value: Decimal | float | str | None) -> Decimal:
	return max(Decimal(str(value or 0)), Decimal(0))


def estimate(usage: Usage | None, prices: Prices, kind: str) -> Decimal:
	"""The estimated cost of a turn's tokens, rounded half up to six places.

	Only the model's turns cost anything. Reasoning tokens are already in the output count (both
	clients add them there, as the providers bill them), so they are not priced twice.
	"""
	if kind != MODEL or usage is None:
		return Decimal(0)
	total = (
		_tokens(usage.input_tokens) * _price(prices.input)
		+ _tokens(usage.cache_read_tokens) * _price(prices.cached_input)
		+ _tokens(usage.cache_write_tokens) * _price(prices.cache_write)
		+ _tokens(usage.output_tokens) * _price(prices.output)
	)
	return (total / PER).quantize(COST_PLACES, rounding=ROUND_HALF_UP)


def duration_ms(started: datetime | None, ended: datetime | None) -> int | None:
	"""How long a turn took from being accepted to its end, or None when either end is unknown. This
	is what the user waited, queue time included."""
	if started is None or ended is None:
		return None
	return max(round((ended - started).total_seconds() * 1000), 0)


def median(values: Iterable[float | int | None]) -> float | None:
	"""The median of the known values, or None when there are none (an empty log has no median)."""
	known = sorted(float(value) for value in values if value is not None)
	if not known:
		return None
	middle = len(known) // 2
	if len(known) % 2:
		return known[middle]
	return (known[middle - 1] + known[middle]) / 2


def seconds(milliseconds: float | None) -> float | None:
	"""Milliseconds as seconds to one decimal place, rounded half up."""
	if milliseconds is None:
		return None
	return float((Decimal(str(milliseconds)) / 1000).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
