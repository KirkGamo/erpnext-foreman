"""The mapping file: D365 codes on the left, ERPNext values on the right. No Frappe imports.

Group codes, units, tax groups and the like are set up per company in D365, so no loader can know
them in advance. Each one is translated through a TOML file kept beside the export. A code with no
entry is reported against its row; nothing is guessed or defaulted.
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent / "samples"
SAMPLE_MAPPING = SAMPLES / "mapping.toml"

# Section name to what its values are, as shown in problems and in the docs.
SECTIONS = {
	"customer_groups": "Customer Group",
	"vendor_groups": "Supplier Group",
	"item_groups": "Item Group",
	"payment_terms": "Payment Terms Template",
	"sales_tax_groups": "Tax Category",
	"item_tax_groups": "Item Tax Template",
	"sales_districts": "Territory",
	"countries": "Country",
	"units": "UOM",
	"item_model_groups": "valuation method",
	"tracking_dimension_groups": "tracking",
	"lifecycle_states": "item status",
}
# Values the loader itself interprets, so a typo is caught when the file is read.
ALLOWED_VALUES = {
	"item_model_groups": ("", "FIFO", "Moving Average", "LIFO", "Standard Cost"),
	"tracking_dimension_groups": ("none", "batch", "serial", "batch and serial"),
	"lifecycle_states": ("active", "disabled"),
}
# Sections where an empty value is allowed and means "recognised, nothing to set in ERPNext".
MAY_BE_EMPTY = ("sales_tax_groups", "item_tax_groups", "item_model_groups")
DEFAULTS = {
	"company": "Company that customer credit limits apply to",
	"territory": "Territory for customers with no sales district",
	"country": "Country for addresses with no country or region",
	"weight_uom": "Unit of the net weight on released products",
}


class MappingError(ValueError):
	"""The mapping file cannot be used; nothing is loaded."""


@dataclass(frozen=True)
class Mapping:
	source: str
	defaults: dict[str, str]
	# Section to code (case-folded) to ERPNext value.
	tables: dict[str, dict[str, str]]

	def lookup(self, section: str, code: str) -> str | None:
		"""The ERPNext value for a D365 code, or None when the file has no entry for it.

		D365 compares codes without regard to case, so this does too.
		"""
		return self.tables[section].get(code.strip().casefold())

	def default(self, name: str) -> str:
		return self.defaults[name]


def load_mapping(text: str, source: str) -> Mapping:
	try:
		data = tomllib.loads(text)
	except tomllib.TOMLDecodeError as error:
		raise MappingError(f"{source} is not valid TOML: {error}.") from error

	unknown = sorted(set(data) - set(SECTIONS) - {"defaults"})
	if unknown:
		raise MappingError(f"{source} has sections the loader does not know: {', '.join(unknown)}.")

	for section in ("defaults", *SECTIONS):
		if not isinstance(data.get(section, {}), dict):
			raise MappingError(
				f"{source}: {section} must be a table, written as [{section}] on its own line."
			)

	defaults = data.get("defaults", {})
	missing = [
		name for name in DEFAULTS if not isinstance(defaults.get(name), str) or not defaults[name].strip()
	]
	if missing:
		raise MappingError(f"{source} needs these in [defaults]: {', '.join(missing)}.")
	extra = sorted(set(defaults) - set(DEFAULTS))
	if extra:
		raise MappingError(
			f"{source} has entries in [defaults] the loader does not know: {', '.join(extra)}."
		)

	tables: dict[str, dict[str, str]] = {}
	for section in SECTIONS:
		table: dict[str, str] = {}
		for code, value in data.get(section, {}).items():
			where = f"[{section}] '{code}'"
			if not isinstance(value, str):
				raise MappingError(f"{source}: {where} must be text.")
			value = value.strip()
			if not value and section not in MAY_BE_EMPTY:
				raise MappingError(f"{source}: {where} is empty; give the {SECTIONS[section]} it becomes.")
			allowed = ALLOWED_VALUES.get(section)
			if allowed and value not in allowed:
				choices = ", ".join(f"'{choice}'" for choice in allowed)
				raise MappingError(f"{source}: {where} is '{value}'; it must be one of {choices}.")
			folded = code.strip().casefold()
			if folded in table:
				raise MappingError(f"{source}: [{section}] lists '{code}' twice (codes ignore case).")
			table[folded] = value
		tables[section] = table

	return Mapping(
		source=source,
		defaults={name: defaults[name].strip() for name in DEFAULTS},
		tables=tables,
	)


def read_mapping(path: Path) -> Mapping:
	return load_mapping(path.read_text(encoding="utf-8-sig"), path.name)
