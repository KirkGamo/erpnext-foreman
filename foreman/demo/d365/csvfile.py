"""Read a D365 data-entity export into rows keyed by column. No Frappe imports.

Data management exports are comma-separated and quoted, usually UTF-8 with a byte order mark and
Windows line endings. Microsoft's entity pages write column names in upper case and the Common Data
Model reference in mixed case, so headers are matched without regard to case.
"""

import csv
import io
from dataclasses import dataclass


class ExportError(ValueError):
	"""The file cannot be read as an export at all, so nothing in it is loaded."""


@dataclass(frozen=True)
class Row:
	# Numbered as a spreadsheet numbers it: the header is row 1, the first record row 2.
	number: int
	# Column key (see `column_key`) to the value with surrounding whitespace removed.
	values: dict[str, str]
	# Set when the row has more or fewer values than the header has columns.
	shape_problem: str | None = None


@dataclass(frozen=True)
class Export:
	# Column names as written in the header, in file order.
	columns: tuple[str, ...]
	rows: tuple[Row, ...]


def column_key(name: str) -> str:
	return name.replace("\ufeff", "").strip().casefold()


def decode(data: bytes) -> str:
	try:
		return data.decode("utf-8-sig")
	except UnicodeDecodeError as error:
		raise ExportError(
			f"The file is not UTF-8 (byte {error.start} cannot be read). Save it as UTF-8 and try again."
		) from error


def read_export(data: bytes) -> Export:
	reader = csv.reader(io.StringIO(decode(data), newline=""))
	try:
		records = [record for record in reader]
	except csv.Error as error:
		raise ExportError(f"The file is not a valid CSV export: {error}.") from error

	numbered = [(index + 1, record) for index, record in enumerate(records)]
	numbered = [(number, record) for number, record in numbered if any(value.strip() for value in record)]
	if not numbered:
		raise ExportError("The file is empty.")

	header_number, header = numbered[0]
	if header_number != 1:
		raise ExportError(
			f"The header must be the first line; the first line with text is line {header_number}."
		)
	columns = tuple(name.replace("\ufeff", "").strip() for name in header)
	keys = [column_key(name) for name in columns]
	if "" in keys:
		raise ExportError(f"Column {keys.index('') + 1} of the header has no name.")
	seen: dict[str, str] = {}
	for name, key in zip(columns, keys, strict=True):
		if key in seen:
			raise ExportError(f"The header has the column {name} twice (once as {seen[key]}).")
		seen[key] = name

	rows = []
	for number, record in numbered[1:]:
		problem = None
		if len(record) != len(keys):
			problem = f"has {len(record)} values but the header has {len(keys)} columns"
		values = {key: value.strip() for key, value in zip(keys, record, strict=False)}
		rows.append(Row(number=number, values=values, shape_problem=problem))
	return Export(columns=columns, rows=tuple(rows))
