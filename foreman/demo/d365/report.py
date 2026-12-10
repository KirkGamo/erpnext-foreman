"""What a load did, or would do, as plain text for the bench command. No Frappe imports."""

from dataclasses import dataclass

CREATE = "create"
UPDATE = "update"
UNCHANGED = "unchanged"
REJECT = "reject"


@dataclass(frozen=True)
class Outcome:
	number: int
	key: str
	action: str
	# The ERPNext record name, once known.
	name: str = ""
	# For updates: one entry per field that changes, such as "payment terms: Net 30 to Net 7".
	changes: tuple[str, ...] = ()
	problems: tuple[str, ...] = ()
	notes: tuple[str, ...] = ()
	# The ERPNext document name once written (for items the item code, where `name` is the item name).
	record: str = ""

	@property
	def label(self) -> str:
		return f"Row {self.number} ({self.key})" if self.key else f"Row {self.number}"


@dataclass(frozen=True)
class Report:
	entity_label: str
	aot_name: str
	doctype: str
	file_name: str
	mapping_name: str
	committed: bool
	outcomes: tuple[Outcome, ...]
	ignored_columns: tuple[str, ...] = ()
	file_notes: tuple[str, ...] = ()
	# Set when ERPNext refused a write; the whole file was then rolled back.
	failure: str = ""

	def count(self, action: str) -> int:
		return sum(1 for outcome in self.outcomes if outcome.action == action)

	@property
	def written(self) -> bool:
		return self.committed and not self.failure


def differences(before: dict[str, str], after: dict[str, str]) -> tuple[str, ...]:
	"""One line per field whose stored value differs, such as "Payment Terms: Net 30 to Net 7".

	Both sides are values as ERPNext stored them, read back after the write, so a value ERPNext cleans
	on save (an ampersand in a description becomes &amp;) compares equal on every later run."""

	def shown(value: str) -> str:
		return value if value != "" else "(empty)"

	return tuple(
		f"{label}: {shown(before.get(label, ''))} to {shown(value)}"
		for label, value in after.items()
		if before.get(label, "") != value
	)


def _sentence(label: str, text: str) -> str:
	return f"  {label}: {text}"


def format_report(report: Report) -> str:
	if report.written:
		verbs = {CREATE: "Created", UPDATE: "Updated"}
		mode = "Committed: the rows below were written in one transaction."
	elif report.committed:
		verbs = {CREATE: "Would create", UPDATE: "Would update"}
		mode = "Nothing was written: ERPNext refused a row, so the whole file was rolled back."
	else:
		verbs = {CREATE: "Would create", UPDATE: "Would update"}
		mode = "Dry run: nothing was written. Add --commit to write."

	lines = [
		f"{report.entity_label} ({report.aot_name}) from {report.file_name}",
		f"Mapping file: {report.mapping_name}",
		mode,
	]
	if report.failure:
		lines.append(f"  {report.failure}")
	lines.append("")

	counts = [
		("Rows read", len(report.outcomes)),
		(verbs[CREATE], report.count(CREATE)),
		(verbs[UPDATE], report.count(UPDATE)),
		("Unchanged", report.count(UNCHANGED)),
		("Rejected", report.count(REJECT)),
	]
	width = max(len(label) for label, _ in counts)
	lines += [f"{label.ljust(width)}  {value:>4}" for label, value in counts]

	rejected = [outcome for outcome in report.outcomes if outcome.action == REJECT]
	if rejected:
		lines += ["", "Rejected (rows are numbered as in a spreadsheet; the header is row 1)"]
		for outcome in rejected:
			lines += [_sentence(outcome.label, problem) for problem in outcome.problems]

	for action in (CREATE, UPDATE):
		chosen = [outcome for outcome in report.outcomes if outcome.action == action]
		if not chosen:
			continue
		lines += ["", f"{verbs[action]} ({report.doctype})"]
		for outcome in chosen:
			lines.append(f"  {outcome.label}: {outcome.name}")
			lines += [f"      {change}" for change in outcome.changes]

	noted = [outcome for outcome in report.outcomes if outcome.notes]
	if noted or report.file_notes:
		lines += ["", "Notes"]
		lines += [f"  {note}" for note in report.file_notes]
		for outcome in noted:
			lines += [_sentence(outcome.label, note) for note in outcome.notes]

	if report.ignored_columns:
		lines += [
			"",
			f"Columns not loaded ({len(report.ignored_columns)}): {', '.join(report.ignored_columns)}",
		]
	return "\n".join(lines) + "\n"
