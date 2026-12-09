"""The sentence a user reads when a turn ends early (docs/contracts.md sections 3.3 and 4).

The loop reports a failure by code only; this table turns the code into words.
"""

import math

from foreman.translate import _

# A wait this long means the provider's allowance for the day is spent, not its per-minute one.
DAILY_LIMIT_SECONDS = 3600


def failure_message(code: str | None, retry_after: float | None = None) -> str:
	"""A plain sentence for a `turn_failed` code, in the current user's language.

	`retry_after` is the provider's wait in seconds, when a rate limit came with one.
	"""
	if code == "rate_limited":
		return _rate_limited_message(retry_after)
	match code:
		case "stopped":
			return _("You stopped this answer. Foreman won't remember this answer in the conversation.")
		case "timeout":
			return _("Foreman ran out of time before it finished. Try asking for less at once.")
		case "tool_limit":
			return _(
				"Foreman needed more lookups than one answer allows. Try splitting the question into smaller ones."
			)
		case "token_limit":
			return _("This question needed more work than one answer allows. Try a narrower question.")
		case "truncated":
			return _("The answer was cut off because it ran too long. Ask for a shorter answer.")
		case "refused":
			return _("The model declined to answer this. Try rewording the request.")
		case "model_unreachable":
			return _("Foreman couldn't reach the model. Try again in a moment.")
		case "not_configured":
			return _(
				"Foreman can't use the model because it isn't set up. "
				"An administrator needs to set the model key in Foreman Settings."
			)
	return _("Foreman hit an unexpected error and stopped. Try again.")


def _rate_limited_message(retry_after: float | None) -> str:
	if retry_after is not None and retry_after >= DAILY_LIMIT_SECONDS:
		# The provider's day ends at midnight Pacific time, which is evening in New Zealand, so the
		# wait is given in hours rather than as "overnight" or a clock time.
		hours = round(retry_after / 3600)
		if hours <= 1:
			return _(
				"Today's free usage limit for the model is used up. It resets in about an hour; "
				"until then an administrator can choose another model in Foreman Settings."
			)
		return _(
			"Today's free usage limit for the model is used up. It resets in about {0} hours; "
			"until then an administrator can choose another model in Foreman Settings."
		).format(hours)
	if retry_after is not None and retry_after > 90:
		return _("The model's usage limit was reached. Try again in {0} minutes.").format(
			math.ceil(retry_after / 60)
		)
	return _("The model's usage limit was reached. Try again in a minute.")
