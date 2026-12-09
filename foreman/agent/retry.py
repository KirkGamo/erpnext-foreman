"""Retrying a model call inside the turn's deadline, shared by the provider clients.

SDK and HTTP-library retries know nothing of Stop or the deadline, so the clients turn those off and
retry here instead.
"""

from collections.abc import Callable
from typing import Final

from foreman.agent.llm import LLMRateLimited, LLMUnavailable

MAX_RETRIES: Final = 2
RETRY_BACKOFF_SECONDS: Final = (0.5, 1.0)
# A wait longer than this is not worth holding the user for, whatever deadline is left.
MAX_RETRY_WAIT_SECONDS: Final = 60.0
# A retry needs at least this long after its wait to be worth making.
MIN_SECONDS_AFTER_WAIT: Final = 10.0
# Waits are cut into slices this long so a Stop press is noticed quickly.
WAIT_SLICE_SECONDS: Final = 0.25


def with_retries[T](
	attempt: Callable[[float | None], T],
	*,
	timeout: float | None,
	has_output: Callable[[], bool],
	should_stop: Callable[[], bool],
	sleep: Callable[[float], None],
	monotonic: Callable[[], float],
) -> T | None:
	"""Call `attempt` with the seconds left, retrying when the provider is unavailable or rate limiting.

	There is no retry once `has_output()` is true, because text already on the user's screen cannot be
	taken back, nor when the wait would leave less than `MIN_SECONDS_AFTER_WAIT` before the deadline.
	Returns None when Stop was pressed or the deadline passed during a wait.
	"""
	deadline = None if timeout is None else monotonic() + timeout
	retries = 0
	while True:
		left = None if deadline is None else deadline - monotonic()
		try:
			return attempt(left)
		except (LLMUnavailable, LLMRateLimited) as error:
			if has_output() or retries >= MAX_RETRIES:
				raise
			wait = getattr(error, "retry_after", None) or RETRY_BACKOFF_SECONDS[retries]
			if wait > MAX_RETRY_WAIT_SECONDS or (
				deadline is not None and wait > deadline - monotonic() - MIN_SECONDS_AFTER_WAIT
			):
				raise
			if not _wait(wait, should_stop, sleep, monotonic):
				return None
			retries += 1


def _wait(
	seconds: float,
	should_stop: Callable[[], bool],
	sleep: Callable[[float], None],
	monotonic: Callable[[], float],
) -> bool:
	"""Sleep in short slices. Returns False when Stop was pressed or the deadline passed meanwhile."""
	end = monotonic() + seconds
	while (left := end - monotonic()) > 0:
		if should_stop():
			return False
		sleep(min(WAIT_SLICE_SECONDS, left))
	return not should_stop()
