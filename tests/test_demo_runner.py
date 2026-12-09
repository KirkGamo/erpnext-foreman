import pytest

from foreman.demo.runner import SeedError, Step, Tally, run_steps


def test_steps_run_in_order_and_commit_after_each() -> None:
	events: list[str] = []

	def make(name: str, doctype: str):
		def run(ctx: object, tally: Tally) -> None:
			events.append(f"run {name}")
			tally.create(doctype)

		return Step(name, run)

	tally = run_steps(
		[make("one", "Item"), make("two", "Item"), make("three", "BOM")],
		object(),
		commit=lambda: events.append("commit"),
		rollback=lambda: events.append("rollback"),
		log=events.append,
	)
	assert events == [
		"- one",
		"run one",
		"commit",
		"- two",
		"run two",
		"commit",
		"- three",
		"run three",
		"commit",
	]
	assert tally.created == {"Item": 2, "BOM": 1}
	assert tally.summary_lines() == ["Created 1 BOM", "Created 2 Item"]


def test_a_failing_step_rolls_back_and_stops_the_run() -> None:
	events: list[str] = []

	def fail(ctx: object, tally: Tally) -> None:
		tally.create("Item")
		raise ValueError("no such warehouse")

	with pytest.raises(SeedError, match="Step 'Create items' failed: no such warehouse") as raised:
		run_steps(
			[Step("Create items", fail), Step("Never runs", lambda ctx, tally: events.append("ran"))],
			object(),
			commit=lambda: events.append("commit"),
			rollback=lambda: events.append("rollback"),
			log=lambda line: None,
		)
	assert events == ["rollback"]
	assert isinstance(raised.value.__cause__, ValueError)


def test_an_unchanged_run_says_so() -> None:
	tally = run_steps(
		[Step("noop", lambda ctx, tally: None)],
		object(),
		commit=lambda: None,
		rollback=lambda: None,
		log=lambda line: None,
	)
	assert not tally.changed
	assert tally.summary_lines() == ["Nothing to do: the demo data is already in place."]


def test_updates_and_deletions_count_as_changes() -> None:
	tally = Tally()
	tally.update("System Settings")
	tally.delete("Account", 2)
	assert tally.changed
	assert tally.summary_lines() == ["Updated 1 System Settings", "Deleted 2 Account"]
