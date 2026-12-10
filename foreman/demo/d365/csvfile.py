"""Read a D365 data-entity export into rows keyed by column. No Frappe imports.

Data management writes delimited files in the code page its source data format names. Microsoft
recommends a Unicode code page and lists UTF-8 (65001), UTF-16 (1200 and 1201) and UTF-32 (12000 and
12001) among them, without saying which one the built-in CSV-Unicode format uses. So a file is decoded
by its byte order mark, and read as UTF-8 when it has none. Microsoft's entity pages write column
names in upper case and the Common Data Model reference in mixed case, so headers are matched without
regard to case or spaces.
"""

import codecs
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
	"""How a header is matched: case and every space ignored, so "Customer Account" is CUSTOMERACCOUNT."""
	return "".join(name.replace("\ufeff", "").split()).casefold()


# UTF-32 first: its little-endian mark begins with the UTF-16 one.
_BYTE_ORDER_MARKS = (
	(codecs.BOM_UTF32_LE, "utf-32-le", "UTF-32"),
	(codecs.BOM_UTF32_BE, "utf-32-be", "UTF-32"),
	(codecs.BOM_UTF8, "utf-8", "UTF-8"),
	(codecs.BOM_UTF16_LE, "utf-16-le", "UTF-16"),
	(codecs.BOM_UTF16_BE, "utf-16-be", "UTF-16"),
)


def decode(data: bytes) -> str:
	encoding, name, start = "utf-8", "UTF-8", 0
	for mark, codec, label in _BYTE_ORDER_MARKS:
		if data.startswith(mark):
			encoding, name, start = codec, label, len(mark)
			break
	try:
		return data[start:].decode(encoding)
	except UnicodeDecodeError as error:
		raise ExportError(
			f"The file is not valid {name} (byte {error.start + start} cannot be read). Export it again "
			"with a Unicode code page and try again."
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
