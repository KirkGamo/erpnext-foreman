"""A small ordered step runner for the demo seeder.

It knows nothing about Frappe: the caller passes in how to commit and roll back, so the ordering,
the counting and the failure handling can be tested without a site. Later packages add steps to
the list in `foreman.demo.seed`; each step is a function of (context, tally).
"""

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any


class SeedError(Exception):
	"""A step failed. The message names the step; the original error is chained."""


@dataclass
class Tally:
	"""What the seed changed, counted per doctype."""

	created: Counter[str] = field(default_factory=Counter)
	updated: Counter[str] = field(default_factory=Counter)
	deleted: Counter[str] = field(default_factory=Counter)

	def create(self, doctype: str, count: int = 1) -> None:
		self.created[doctype] += count

	def update(self, doctype: str, count: int = 1) -> None:
		self.updated[doctype] += count

	def delete(self, doctype: str, count: int = 1) -> None:
		self.deleted[doctype] += count

	@property
	def changed(self) -> bool:
		return bool(+self.created or +self.updated or +self.deleted)

	def merge(self, other: Tally) -> None:
		self.created.update(other.created)
		self.updated.update(other.updated)
		self.deleted.update(other.deleted)

	def summary_lines(self) -> list[str]:
		if not self.changed:
			return ["Nothing to do: the demo data is already in place."]
		lines = []
		for label, counts in (
			("Created", self.created),
			("Updated", self.updated),
			("Deleted", self.deleted),
		):
			for doctype, count in sorted(counts.items()):
				if count:
					lines.append(f"{label} {count} {doctype}")
		return lines


@dataclass(frozen=True)
class Step:
	name: str
	run: Callable[[Any, Tally], None]


def run_steps(
	steps: Iterable[Step],
	context: Any,
	*,
	commit: Callable[[], None],
	rollback: Callable[[], None],
	log: Callable[[str], None] = print,
) -> Tally:
	"""Run each step in order and commit after it, so a later failure keeps earlier work.

	A failing step is rolled back and stops the run with a SeedError naming it. Because every step
	only creates what is missing, running the seed again continues from where it stopped.
	"""
	total = Tally()
	for step in steps:
		tally = Tally()
		log(f"- {step.name}")
		try:
			step.run(context, tally)
			commit()
		except Exception as error:
			rollback()
			raise SeedError(f"Step '{step.name}' failed: {error}") from error
		total.merge(tally)
	return total
