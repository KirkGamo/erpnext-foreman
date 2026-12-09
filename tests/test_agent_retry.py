"""The retry helper both model clients share."""

import pytest

from foreman.agent.llm import LLMRateLimited, LLMUnavailable
from foreman.agent.retry import with_retries


class Attempts:
	"""Fails with the given errors in turn, then answers."""

	def __init__(self, *errors: Exception) -> None:
		self.errors = list(errors)
		self.calls = 0
		self.now = 0.0
		self.slept: list[float] = []

	def __call__(self, left: float | None) -> str:
		self.calls += 1
		if self.errors:
			raise self.errors.pop(0)
		return "answer"

	def sleep(self, seconds: float) -> None:
		self.slept.append(seconds)
		self.now += seconds

	def run(self, timeout: float | None) -> str | None:
		return with_retries(
			self,
			timeout=timeout,
			has_output=lambda: False,
			should_stop=lambda: False,
			sleep=self.sleep,
			monotonic=lambda: self.now,
		)


def test_a_wait_over_a_minute_is_never_taken() -> None:
	attempts = Attempts(LLMRateLimited(retry_after=70))
	with pytest.raises(LLMRateLimited):
		attempts.run(timeout=None)
	assert (attempts.calls, attempts.slept) == (1, [])


def test_a_wait_leaving_under_ten_seconds_is_not_taken() -> None:
	attempts = Attempts(LLMRateLimited(retry_after=3))
	with pytest.raises(LLMRateLimited):
		attempts.run(timeout=12.0)
	assert (attempts.calls, attempts.slept) == (1, [])


def test_a_wait_leaving_ten_seconds_or_more_is_taken() -> None:
	attempts = Attempts(LLMUnavailable("overloaded"), LLMRateLimited(retry_after=3))
	assert attempts.run(timeout=14.5) == "answer"
	assert attempts.calls == 3
	assert sum(attempts.slept) == pytest.approx(3.5)
