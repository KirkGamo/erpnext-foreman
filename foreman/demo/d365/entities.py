"""The three D365 entities and how each export row becomes a neutral record. No Frappe imports.

Column names are the attribute names in Microsoft's Common Data Model reference for each entity
(sources and dates are in docs/d365-mapping.md). Each row yields a record or a list of problems;
problems and notes are plain sentences a migration lead can act on.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from foreman.demo.d365.csvfile import Export, ExportError, Row, column_key, read_export
from foreman.demo.d365.mapping import Mapping

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CURRENCY = re.compile(r"^[A-Z]{3}$")
NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


@dataclass(frozen=True)
class Column:
	name: str
	# Other spellings Microsoft documents for the same field.
	aliases: tuple[str, ...] = ()

	@property
	def keys(self) -> tuple[str, ...]:
		return tuple(column_key(name) for name in (self.name, *self.aliases))


@dataclass(frozen=True)
class Address:
	line1: str
	line2: str
	city: str
	state: str
	postcode: str
	country: str


@dataclass(frozen=True)
class Contact:
	email: str
	phone: str


@dataclass(frozen=True)
class PartyRecord:
	key: str
	name: str
	party_type: str  # Company or Individual, as ERPNext names them
	first_name: str
	last_name: str
	group: str
	currency: str
	payment_terms: str
	tax_category: str
	tax_id: str
	on_hold: bool
	hold_type: str  # Supplier only: All, Invoices or Payments; empty when not on hold
	territory: str  # Customer only
	credit_limit: float | None  # Customer only
	address: Address | None
	contact: Contact | None


@dataclass(frozen=True)
class ItemRecord:
	key: str
	name: str
	description: str
	group: str
	stock_uom: str
	purchase_uom: str
	sales_uom: str
	is_stock_item: bool
	valuation_method: str
	has_batch_no: bool
	has_serial_no: bool
	weight_per_unit: float | None
	weight_uom: str
	valuation_rate: float | None
	tax_templates: tuple[str, ...]
	disabled: bool


Record = PartyRecord | ItemRecord


@dataclass(frozen=True)
class RowResult:
	number: int
	key: str
	record: Record | None
	problems: tuple[str, ...] = ()
	notes: tuple[str, ...] = ()

	@property
	def rejected(self) -> bool:
		return bool(self.problems)


@dataclass(frozen=True)
class Batch:
	entity: Entity
	columns: tuple[str, ...]
	# Columns in the file the loader does not read, as written in the header.
	ignored_columns: tuple[str, ...]
	results: tuple[RowResult, ...]
	# Notes about the whole file rather than one row.
	notes: tuple[str, ...] = ()


class _Reader:
	"""One row being converted: reads columns and collects problems and notes."""

	def __init__(self, row: Row, mapping: Mapping, present: set[str]) -> None:
		self.row = row
		self.mapping = mapping
		self.present = present
		self.problems: list[str] = []
		self.notes: list[str] = []

	def has(self, column: Column) -> bool:
		return any(key in self.present for key in column.keys)

	def text(self, column: Column) -> str:
		for key in column.keys:
			if self.row.values.get(key):
				return self.row.values[key]
		return ""

	def mapped(self, column: Column, section: str, what: str, *, required: bool = False) -> str:
		code = self.text(column)
		if not code:
			if required:
				self.problems.append(f"no {what} ({column.name} is empty)")
			return ""
		value = self.mapping.lookup(section, code)
		if value is None:
			self.problems.append(f"{what} '{code}' has no entry in [{section}] of the mapping file")
			return ""
		return value

	def number(self, column: Column, what: str) -> float | None:
		value = self.text(column)
		if not value:
			return None
		if not NUMBER.match(value):
			self.problems.append(f"{what} '{value}' is not a number (use digits and a decimal point)")
			return None
		number = float(value)
		if number < 0:
			self.problems.append(f"{what} {value} is negative")
			return None
		return number


# Customers V3 (CustCustomerV3Entity)
CUSTOMER_ACCOUNT = Column("CustomerAccount")
PARTY_TYPE = Column("PartyType")
ORGANIZATION_NAME = Column("OrganizationName")
PERSON_FIRST_NAME = Column("PersonFirstName")
PERSON_LAST_NAME = Column("PersonLastName")
CUSTOMER_GROUP = Column("CustomerGroupId")
SALES_CURRENCY = Column("SalesCurrencyCode")
PAYMENT_TERMS = Column("PaymentTerms")
SALES_TAX_GROUP = Column("SalesTaxGroup")
CREDIT_LIMIT = Column("CreditLimit")
ON_HOLD = Column("OnHoldStatus")
SALES_DISTRICT = Column("SalesDistrict")
TAX_EXEMPT_NUMBER = Column("TaxExemptNumber")
ADDRESS_STREET = Column("AddressStreet")
ADDRESS_CITY = Column("AddressCity")
ADDRESS_STATE = Column("AddressState")
ADDRESS_ZIP = Column("AddressZipCode")
ADDRESS_COUNTRY = Column("AddressCountryRegionId")
CUSTOMER_EMAIL = Column("PrimaryContactEmail")
CUSTOMER_PHONE = Column("PrimaryContactPhone")

# Vendors V2 (VendVendorV2Entity)
VENDOR_ACCOUNT = Column("VendorAccountNumber")
VENDOR_PARTY_TYPE = Column("VendorPartyType")
VENDOR_NAME = Column("VendorOrganizationName")
VENDOR_GROUP = Column("VendorGroupId")
VENDOR_CURRENCY = Column("CurrencyCode")
VENDOR_PAYMENT_TERMS = Column("DefaultPaymentTermsName")
VENDOR_TAX_GROUP = Column("SalesTaxGroupCode")
VENDOR_STATE = Column("AddressStateId")
VENDOR_EMAIL = Column("PrimaryEmailAddress")
VENDOR_PHONE = Column("PrimaryPhoneNumber")

# Released products V2 (EcoResReleasedProductV2Entity), plus the name and description, which live
# on the shared product (Products V2, EcoResProductV2Entity).
ITEM_NUMBER = Column("ItemNumber")
PRODUCT_NAME = Column("ProductName")
PRODUCT_DESCRIPTION = Column("ProductDescription")
SEARCH_NAME = Column("SearchName")
PRODUCT_TYPE = Column("ProductType")
PRODUCT_SUBTYPE = Column("ProductSubType")
# Microsoft's entity page calls the item group ITEMGROUP and the purchase unit PURCHUNITSYMBOL; the
# Common Data Model reference names them as below. Either spelling loads.
ITEM_GROUP = Column("ProductGroupId", aliases=("ItemGroup",))
ITEM_MODEL_GROUP = Column("ItemModelGroupId")
TRACKING_GROUP = Column("TrackingDimensionGroupName")
INVENTORY_UNIT = Column("InventoryUnitSymbol")
PURCHASE_UNIT = Column("PurchaseUnitSymbol", aliases=("PurchUnitSymbol",))
SALES_UNIT = Column("SalesUnitSymbol")
NET_WEIGHT = Column("NetProductWeight")
UNIT_COST = Column("UnitCost")
SALES_TAX_ITEM_GROUP = Column("SalesSalesTaxItemGroupCode")
PURCHASE_TAX_ITEM_GROUP = Column("PurchaseSalesTaxItemGroupCode")
LIFECYCLE_STATE = Column("ProductLifecycleStateId")

# D365's party types (DirPartyBaseType) to ERPNext's customer and supplier types.
PARTY_TYPES = {"organization": "Company", "person": "Individual"}

# OnHoldStatus values, compared without case or spaces. "No" and "Never" both mean not on hold;
# "Never" also exempts the account from D365's automatic hold for inactivity, which ERPNext does not
# have. What each hold stops, for the notes:
HOLDS = {
	"all": "every transaction",
	"invoice": "invoicing",
	"payment": "payments",
	"requisition": "requisitions",
	"purchaseorder": "purchase orders",
}
KNOWN_HOLDS = "No, Invoice, All, Payment, Requisition, Purchase order, Never"


def _hold(reader: _Reader) -> str:
	"""The OnHoldStatus as a key of HOLDS, or empty when the account is not on hold."""
	value = reader.text(ON_HOLD)
	key = value.casefold().replace(" ", "")
	if key in ("", "no", "never"):
		return ""
	if key not in HOLDS:
		reader.problems.append(f"on-hold status '{value}' is not one D365 uses ({KNOWN_HOLDS})")
		return ""
	return key


def _name(reader: _Reader, name_column: Column, party_type: str, what: str) -> tuple[str, str, str]:
	first = reader.text(PERSON_FIRST_NAME)
	last = reader.text(PERSON_LAST_NAME)
	if party_type == "Individual":
		name = " ".join(part for part in (first, last) if part) or reader.text(name_column)
	else:
		name = reader.text(name_column)
	if not name:
		reader.problems.append(f"no {what} name ({name_column.name} is empty)")
	return name, first, last


def _party_type(reader: _Reader, column: Column) -> str:
	# Blank is Organization, D365's own default.
	value = reader.text(column) or "Organization"
	party_type = PARTY_TYPES.get(value.casefold())
	if not party_type:
		reader.problems.append(f"party type '{value}' is neither Organization nor Person")
		return "Company"
	return party_type


def _currency(reader: _Reader, column: Column) -> str:
	value = reader.text(column)
	if not value:
		reader.problems.append(f"no currency ({column.name} is empty)")
		return ""
	if not CURRENCY.match(value.upper()):
		reader.problems.append(f"currency '{value}' is not a three-letter ISO code")
		return ""
	return value.upper()


def _address(reader: _Reader, state_column: Column) -> Address | None:
	street = reader.text(ADDRESS_STREET)
	city = reader.text(ADDRESS_CITY)
	postcode = reader.text(ADDRESS_ZIP)
	state = reader.text(state_column)
	country_code = reader.text(ADDRESS_COUNTRY)
	if not any((street, city, postcode, state, country_code)):
		reader.notes.append("has no address; loaded without one")
		return None
	missing = [label for label, value in (("street", street), ("city", city)) if not value]
	if missing:
		reader.notes.append(f"address has no {' or '.join(missing)}; loaded without an address")
		return None
	if country_code:
		country = reader.mapping.lookup("countries", country_code)
		if country is None:
			reader.problems.append(
				f"country or region '{country_code}' has no entry in [countries] of the mapping file"
			)
			return None
	else:
		country = reader.mapping.default("country")
	# D365 keeps the street as one multi-line field; ERPNext has two address lines.
	lines = [line.strip() for line in street.splitlines() if line.strip()]
	return Address(
		line1=lines[0],
		line2=", ".join(lines[1:]),
		city=city,
		state=state,
		postcode=postcode,
		country=country,
	)


def _contact(reader: _Reader, email_column: Column, phone_column: Column) -> Contact | None:
	email = reader.text(email_column)
	phone = reader.text(phone_column)
	if email and not EMAIL.match(email):
		reader.notes.append(f"email '{email}' does not look like an email address; contact loaded without it")
		email = ""
	if not email and not phone:
		return None
	return Contact(email=email.lower(), phone=phone)


def _customer(reader: _Reader) -> PartyRecord:
	key = reader.text(CUSTOMER_ACCOUNT)
	party_type = _party_type(reader, PARTY_TYPE)
	name, first, last = _name(reader, ORGANIZATION_NAME, party_type, "customer")
	hold = _hold(reader)
	# ERPNext has one customer block, which stops every transaction.
	on_hold = hold in ("all", "invoice")
	if hold == "invoice":
		reader.notes.append(
			"is on hold for invoicing in D365; ERPNext blocks a customer for every transaction, so it is blocked"
		)
	elif hold and not on_hold:
		reader.notes.append(
			f"is on hold for {HOLDS[hold]} in D365; ERPNext has no such customer hold, so it is not blocked"
		)

	territory = reader.mapping.default("territory")
	if reader.text(SALES_DISTRICT):
		territory = reader.mapped(SALES_DISTRICT, "sales_districts", "sales district")
	return PartyRecord(
		key=key,
		name=name,
		party_type=party_type,
		first_name=first,
		last_name=last,
		group=reader.mapped(CUSTOMER_GROUP, "customer_groups", "customer group", required=True),
		currency=_currency(reader, SALES_CURRENCY),
		payment_terms=reader.mapped(PAYMENT_TERMS, "payment_terms", "payment terms"),
		tax_category=reader.mapped(SALES_TAX_GROUP, "sales_tax_groups", "sales tax group"),
		tax_id=reader.text(TAX_EXEMPT_NUMBER),
		on_hold=on_hold,
		hold_type="",
		territory=territory,
		credit_limit=reader.number(CREDIT_LIMIT, "credit limit"),
		address=_address(reader, ADDRESS_STATE),
		contact=_contact(reader, CUSTOMER_EMAIL, CUSTOMER_PHONE),
	)


# Vendor OnHoldStatus to ERPNext's supplier hold type.
VENDOR_HOLDS = {"all": "All", "invoice": "Invoices", "payment": "Payments"}


def _vendor(reader: _Reader) -> PartyRecord:
	key = reader.text(VENDOR_ACCOUNT)
	party_type = _party_type(reader, VENDOR_PARTY_TYPE)
	name, first, last = _name(reader, VENDOR_NAME, party_type, "vendor")
	hold = _hold(reader)
	hold_type = VENDOR_HOLDS.get(hold, "")
	if hold and not hold_type:
		reader.notes.append(
			f"is on hold for {HOLDS[hold]} in D365; ERPNext has no such supplier hold, so it is not held"
		)
	return PartyRecord(
		key=key,
		name=name,
		party_type=party_type,
		first_name=first,
		last_name=last,
		group=reader.mapped(VENDOR_GROUP, "vendor_groups", "vendor group", required=True),
		currency=_currency(reader, VENDOR_CURRENCY),
		payment_terms=reader.mapped(VENDOR_PAYMENT_TERMS, "payment_terms", "payment terms"),
		tax_category=reader.mapped(VENDOR_TAX_GROUP, "sales_tax_groups", "sales tax group"),
		tax_id=reader.text(TAX_EXEMPT_NUMBER),
		on_hold=bool(hold_type),
		hold_type=hold_type,
		territory="",
		credit_limit=None,
		address=_address(reader, VENDOR_STATE),
		contact=_contact(reader, VENDOR_EMAIL, VENDOR_PHONE),
	)


def _unit(reader: _Reader, column: Column, what: str, stock_uom: str) -> str:
	if reader.text(column).casefold() == reader.text(INVENTORY_UNIT).casefold():
		# Same code as the inventory unit, which has already been mapped or reported.
		return stock_uom
	uom = reader.mapped(column, "units", what)
	if uom and stock_uom and uom != stock_uom:
		# The factor lives in D365's unit conversions, which this loader does not read.
		reader.notes.append(
			f"{what} '{reader.text(column)}' differs from the inventory unit and needs a conversion factor; "
			"left as the stock unit, add the conversion on the item"
		)
		return ""
	return uom


def _product(reader: _Reader) -> ItemRecord:
	key = reader.text(ITEM_NUMBER)
	name = reader.text(PRODUCT_NAME) or reader.text(SEARCH_NAME)
	if not name:
		reader.problems.append("no product name (ProductName and SearchName are empty)")

	subtype = reader.text(PRODUCT_SUBTYPE)
	if subtype.casefold() == "productmaster":
		reader.problems.append(
			"is a product master; items with variants are not loaded (create them as item variants in ERPNext)"
		)
	elif subtype and subtype.casefold() != "product":
		reader.problems.append(f"product subtype '{subtype}' is neither Product nor ProductMaster")

	# Blank is Item, D365's own default.
	product_type = reader.text(PRODUCT_TYPE) or "Item"
	if product_type.casefold() not in ("item", "service"):
		reader.problems.append(f"product type '{product_type}' is neither Item nor Service")
	is_stock_item = product_type.casefold() != "service"

	stock_uom = reader.mapped(INVENTORY_UNIT, "units", "inventory unit", required=True)
	purchase_uom = _unit(reader, PURCHASE_UNIT, "purchase unit", stock_uom)
	sales_uom = _unit(reader, SALES_UNIT, "sales unit", stock_uom)

	tracking = (
		reader.mapped(TRACKING_GROUP, "tracking_dimension_groups", "tracking dimension group") or "none"
	)
	has_batch_no = tracking in ("batch", "batch and serial")
	has_serial_no = tracking in ("serial", "batch and serial")
	if not is_stock_item and (has_batch_no or has_serial_no):
		reader.problems.append(
			f"is a service but its tracking dimension group '{reader.text(TRACKING_GROUP)}' tracks batches or serials"
		)

	valuation_method = reader.mapped(ITEM_MODEL_GROUP, "item_model_groups", "item model group")
	taxes = []
	for column in (SALES_TAX_ITEM_GROUP, PURCHASE_TAX_ITEM_GROUP):
		template = reader.mapped(column, "item_tax_groups", "item sales tax group")
		if template and template not in taxes:
			taxes.append(template)

	weight = reader.number(NET_WEIGHT, "net weight")
	state = reader.mapped(LIFECYCLE_STATE, "lifecycle_states", "lifecycle state")
	return ItemRecord(
		key=key,
		name=name,
		description=reader.text(PRODUCT_DESCRIPTION) or name,
		group=reader.mapped(ITEM_GROUP, "item_groups", "item group", required=True),
		stock_uom=stock_uom,
		purchase_uom=purchase_uom,
		sales_uom=sales_uom,
		is_stock_item=is_stock_item,
		valuation_method=valuation_method if is_stock_item else "",
		has_batch_no=has_batch_no,
		has_serial_no=has_serial_no,
		weight_per_unit=weight or None,
		weight_uom=reader.mapping.default("weight_uom") if weight else "",
		valuation_rate=reader.number(UNIT_COST, "unit cost"),
		tax_templates=tuple(taxes),
		disabled=state == "disabled",
	)


def _no_file_notes(present: set[str]) -> tuple[str, ...]:
	return ()


def _product_file_notes(present: set[str]) -> tuple[str, ...]:
	if not any(key in present for key in PRODUCT_NAME.keys):
		return (
			"The file has no ProductName column. Released products V2 does not carry the product name; it "
			"lives on Products V2. Items are named from SearchName; join the two exports on ProductNumber "
			"to load the full name and description.",
		)
	return ()


@dataclass(frozen=True)
class Entity:
	key: str
	label: str
	aot_name: str
	doctype: str
	key_column: Column
	key_label: str
	# The custom field (fixtures/custom_field.json) that holds the D365 key on the ERPNext record.
	key_field: str
	columns: tuple[Column, ...]
	convert: Callable[[_Reader], Record]
	file_notes: Callable[[set[str]], tuple[str, ...]] = _no_file_notes

	@property
	def sample_name(self) -> str:
		return f"{self.aot_name}.csv"


CUSTOMERS = Entity(
	key="customers",
	label="Customers V3",
	aot_name="CustCustomerV3Entity",
	doctype="Customer",
	key_column=CUSTOMER_ACCOUNT,
	key_label="customer account",
	key_field="d365_customer_account",
	columns=(
		CUSTOMER_ACCOUNT,
		PARTY_TYPE,
		ORGANIZATION_NAME,
		PERSON_FIRST_NAME,
		PERSON_LAST_NAME,
		CUSTOMER_GROUP,
		SALES_CURRENCY,
		PAYMENT_TERMS,
		SALES_TAX_GROUP,
		CREDIT_LIMIT,
		ON_HOLD,
		SALES_DISTRICT,
		TAX_EXEMPT_NUMBER,
		ADDRESS_STREET,
		ADDRESS_CITY,
		ADDRESS_STATE,
		ADDRESS_ZIP,
		ADDRESS_COUNTRY,
		CUSTOMER_EMAIL,
		CUSTOMER_PHONE,
	),
	convert=_customer,
)

VENDORS = Entity(
	key="vendors",
	label="Vendors V2",
	aot_name="VendVendorV2Entity",
	doctype="Supplier",
	key_column=VENDOR_ACCOUNT,
	key_label="vendor account",
	key_field="d365_vendor_account",
	columns=(
		VENDOR_ACCOUNT,
		VENDOR_PARTY_TYPE,
		VENDOR_NAME,
		PERSON_FIRST_NAME,
		PERSON_LAST_NAME,
		VENDOR_GROUP,
		VENDOR_CURRENCY,
		VENDOR_PAYMENT_TERMS,
		VENDOR_TAX_GROUP,
		ON_HOLD,
		TAX_EXEMPT_NUMBER,
		ADDRESS_STREET,
		ADDRESS_CITY,
		VENDOR_STATE,
		ADDRESS_ZIP,
		ADDRESS_COUNTRY,
		VENDOR_EMAIL,
		VENDOR_PHONE,
	),
	convert=_vendor,
)

PRODUCTS = Entity(
	key="products",
	label="Released products V2",
	aot_name="EcoResReleasedProductV2Entity",
	doctype="Item",
	key_column=ITEM_NUMBER,
	key_label="item number",
	key_field="d365_item_number",
	columns=(
		ITEM_NUMBER,
		PRODUCT_NAME,
		PRODUCT_DESCRIPTION,
		SEARCH_NAME,
		PRODUCT_TYPE,
		PRODUCT_SUBTYPE,
		ITEM_GROUP,
		ITEM_MODEL_GROUP,
		TRACKING_GROUP,
		INVENTORY_UNIT,
		PURCHASE_UNIT,
		SALES_UNIT,
		NET_WEIGHT,
		UNIT_COST,
		SALES_TAX_ITEM_GROUP,
		PURCHASE_TAX_ITEM_GROUP,
		LIFECYCLE_STATE,
	),
	convert=_product,
	file_notes=_product_file_notes,
)

ENTITIES = {entity.key: entity for entity in (CUSTOMERS, VENDORS, PRODUCTS)}
KEY_FIELDS = {entity.doctype: entity.key_field for entity in ENTITIES.values()}


def _convert_row(entity: Entity, row: Row, mapping: Mapping, present: set[str]) -> RowResult:
	reader = _Reader(row, mapping, present)
	key = reader.text(entity.key_column)
	if row.shape_problem:
		return RowResult(row.number, key, None, problems=(row.shape_problem,))
	if not key:
		reader.problems.append(f"no {entity.key_label} ({entity.key_column.name} is empty)")
	record = entity.convert(reader)
	if reader.problems:
		return RowResult(row.number, key, None, tuple(reader.problems), tuple(reader.notes))
	return RowResult(row.number, key, record, (), tuple(reader.notes))


def _reject_duplicates(entity: Entity, results: list[RowResult]) -> list[RowResult]:
	"""Reject every row whose key appears more than once: which copy is right is for a person to decide."""
	rows_by_key: dict[str, list[int]] = {}
	for result in results:
		if result.key:
			rows_by_key.setdefault(result.key.casefold(), []).append(result.number)
	checked = []
	for result in results:
		numbers = rows_by_key.get(result.key.casefold(), []) if result.key else []
		if len(numbers) > 1:
			listed = ", ".join(str(number) for number in numbers[:-1]) + f" and {numbers[-1]}"
			problem = f"{entity.key_label} {result.key} appears on rows {listed}; keep one row per {entity.key_label}"
			result = RowResult(result.number, result.key, None, (*result.problems, problem), result.notes)
		checked.append(result)
	return checked


def convert_export(entity: Entity, export: Export, mapping: Mapping) -> Batch:
	present = {column_key(name) for name in export.columns}
	if not any(key in present for key in entity.key_column.keys):
		raise ExportError(
			f"The file has no {entity.key_column.name} column, so it is not a {entity.label} "
			f"({entity.aot_name}) export."
		)
	by_key = {column_key(name): name for name in export.columns}
	for column in entity.columns:
		both = [by_key[key] for key in column.keys if key in by_key]
		if len(both) > 1:
			raise ExportError(
				f"The header has {' and '.join(both)}, two spellings of the same field; keep one of them."
			)
	known = {key for column in entity.columns for key in column.keys}
	ignored = tuple(name for name in export.columns if column_key(name) not in known)
	results = [_convert_row(entity, row, mapping, present) for row in export.rows]
	return Batch(
		entity=entity,
		columns=export.columns,
		ignored_columns=ignored,
		results=tuple(_reject_duplicates(entity, results)),
		notes=entity.file_notes(present),
	)


def read_entity(entity: Entity, data: bytes, mapping: Mapping) -> Batch:
	return convert_export(entity, read_export(data), mapping)
