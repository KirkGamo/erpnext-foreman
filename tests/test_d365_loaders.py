"""The D365 export loaders' pure layer: CSV reading, the mapping file, each entity's columns and the
report. They run without Frappe; the site checks and writes in `writer.py` are exercised on a site."""

import csv
import io
import re
from pathlib import Path

import pytest

from foreman.demo.d365.csvfile import ExportError, read_export
from foreman.demo.d365.entities import CUSTOMERS, ENTITIES, PRODUCTS, VENDORS, Address, read_entity
from foreman.demo.d365.mapping import SAMPLE_MAPPING, SAMPLES, MappingError, load_mapping, read_mapping
from foreman.demo.d365.report import (
	CREATE,
	REJECT,
	UNCHANGED,
	UPDATE,
	Outcome,
	Report,
	differences,
	format_report,
)
from tests.test_package import PACKAGE_ROOT, REPO_ROOT, imported_top_level_names

MAPPING = read_mapping(SAMPLE_MAPPING)

CUSTOMER = {
	"CustomerAccount": "C000900",
	"PartyType": "Organization",
	"OrganizationName": "Test Frames Ltd",
	"CustomerGroupId": "MAIN",
	"SalesCurrencyCode": "NZD",
	"PaymentTerms": "Net30",
	"SalesTaxGroup": "DOM",
	"CreditLimit": "1000.00",
	"OnHoldStatus": "No",
	"SalesDistrict": "WKO",
	"AddressStreet": "1 Test Street",
	"AddressCity": "Hamilton",
	"AddressZipCode": "3200",
	"AddressCountryRegionId": "NZL",
	"PrimaryContactEmail": "Accounts@TestFrames.example.com",
	"PrimaryContactPhone": "+64 7 000 0900",
}
VENDOR = {
	"VendorAccountNumber": "V000900",
	"VendorPartyType": "Organization",
	"VendorOrganizationName": "Test Steel Ltd",
	"VendorGroupId": "STEEL-DIST",
	"CurrencyCode": "NZD",
	"DefaultPaymentTermsName": "M20",
	"OnHoldStatus": "No",
	"AddressStreet": "2 Test Street",
	"AddressCity": "Hamilton",
	"AddressCountryRegionId": "NZL",
	"PrimaryEmailAddress": "sales@teststeel.example.com",
}
PRODUCT = {
	"ItemNumber": "TEST-1",
	"ProductName": "Test beam",
	"SearchName": "TESTBEAM",
	"ProductType": "Item",
	"ProductSubType": "Product",
	"ProductGroupId": "SECTIONS",
	"ItemModelGroupId": "FIFO",
	"TrackingDimensionGroupName": "HEAT",
	"InventoryUnitSymbol": "m",
	"PurchaseUnitSymbol": "m",
	"SalesUnitSymbol": "m",
	"NetProductWeight": "40.5",
	"UnitCost": "120.00",
	"SalesSalesTaxItemGroupCode": "GST",
	"ProductLifecycleStateId": "Active",
}


def export(rows: list[dict[str, str]], *, bom: bool = True, newline: str = "\r\n") -> bytes:
	"""A CSV laid out as D365's data management exports it: every value quoted."""
	columns = list(dict.fromkeys(column for row in rows for column in row))
	buffer = io.StringIO()
	writer = csv.DictWriter(buffer, fieldnames=columns, quoting=csv.QUOTE_ALL, lineterminator=newline)
	writer.writeheader()
	writer.writerows(rows)
	return (("\ufeff" if bom else "") + buffer.getvalue()).encode("utf-8")


def one(entity, row: dict[str, str]):
	[result] = read_entity(entity, export([row]), MAPPING).results
	return result


def with_values(base: dict[str, str], **values: str) -> dict[str, str]:
	return {**base, **values}


# Reading the file


def test_byte_order_mark_and_windows_line_endings_are_handled() -> None:
	data = export([CUSTOMER], bom=True, newline="\r\n")
	assert data.startswith(b"\xef\xbb\xbf")
	parsed = read_export(data)
	assert parsed.columns[0] == "CustomerAccount"
	assert parsed.rows[0].values["customeraccount"] == "C000900"
	assert read_export(export([CUSTOMER], bom=False, newline="\n")) == parsed


@pytest.mark.parametrize(
	("encoding", "mark"),
	[
		("utf-16-le", b"\xff\xfe"),
		("utf-16-be", b"\xfe\xff"),
		("utf-32-le", b"\xff\xfe\x00\x00"),
		("utf-32-be", b"\x00\x00\xfe\xff"),
	],
)
def test_unicode_exports_with_a_byte_order_mark_are_decoded(encoding: str, mark: bytes) -> None:
	# Data management offers UTF-16 and UTF-32 code pages, in both byte orders, as well as UTF-8.
	text = export([with_values(CUSTOMER, OrganizationName="Tōtara Frames Ltd")], bom=False).decode("utf-8")
	data = mark + text.encode(encoding)
	[result] = read_entity(CUSTOMERS, data, MAPPING).results
	assert result.record.name == "Tōtara Frames Ltd"


def test_headers_match_without_regard_to_case_and_spaces() -> None:
	row = {f" {key.upper()} ": value for key, value in CUSTOMER.items()}
	row["Customer Account"] = row.pop(" CUSTOMERACCOUNT ")
	result = one(CUSTOMERS, row)
	assert result.record is not None
	assert result.record.key == "C000900"
	assert result.record.name == "Test Frames Ltd"


def test_two_spellings_of_one_field_in_the_header_are_refused() -> None:
	with pytest.raises(ExportError, match="ProductGroupId and ItemGroup, two spellings of the same field"):
		read_entity(PRODUCTS, export([{**PRODUCT, "ItemGroup": "PLATE"}]), MAPPING)


def test_values_are_trimmed_and_empty_strings_are_blank() -> None:
	result = one(CUSTOMERS, with_values(CUSTOMER, OrganizationName="  Test Frames Ltd  ", PaymentTerms=""))
	assert result.record.name == "Test Frames Ltd"
	assert result.record.payment_terms == ""


def test_rows_are_numbered_as_a_spreadsheet_numbers_them() -> None:
	data = b'"CustomerAccount","OrganizationName"\r\n"C1","A\r\nB"\r\n\r\n"C2","C"\r\n'
	parsed = read_export(data)
	# The quoted line break stays in one row; the blank line still takes a row number.
	assert [(row.number, row.values["organizationname"]) for row in parsed.rows] == [(2, "A\r\nB"), (4, "C")]


def test_a_row_with_the_wrong_number_of_values_is_rejected() -> None:
	data = b'"CustomerAccount","OrganizationName"\n"C1","A","extra"\n'
	[result] = read_entity(CUSTOMERS, data, MAPPING).results
	assert result.problems == ("has 3 values but the header has 2 columns",)


@pytest.mark.parametrize(
	("data", "message"),
	[
		(b"", "The file is empty."),
		(b"\n\n", "The file is empty."),
		("CustomerAccount\nCé".encode("cp1252"), "The file is not valid UTF-8 (byte 17 cannot be read)"),
		(b"\xff\xfeC\x00\x00\xd8", "The file is not valid UTF-16"),
		(b'\n"CustomerAccount"\n', "The header must be the first line"),
		(b'"CustomerAccount","customeraccount"\n', "The header has the column customeraccount twice"),
		(b'"CustomerAccount",""\n', "Column 2 of the header has no name."),
	],
)
def test_files_that_cannot_be_read_say_why(data: bytes, message: str) -> None:
	with pytest.raises(ExportError, match=re.escape(message)):
		read_export(data)


def test_a_file_without_the_key_column_is_refused() -> None:
	with pytest.raises(ExportError, match=r"no CustomerAccount column, so it is not a Customers V3"):
		read_entity(CUSTOMERS, export([VENDOR]), MAPPING)


def test_columns_the_loader_does_not_read_are_listed() -> None:
	batch = read_entity(
		CUSTOMERS, export([with_values(CUSTOMER, DeliveryTerms="DAP", LanguageId="en-NZ")]), MAPPING
	)
	assert batch.ignored_columns == ("DeliveryTerms", "LanguageId")


# The mapping file


def test_the_sample_mapping_loads_and_matches_codes_without_regard_to_case() -> None:
	assert MAPPING.lookup("customer_groups", "main") == "Main Contractors"
	assert MAPPING.lookup("units", " M ") == "Metre"
	assert MAPPING.lookup("customer_groups", "RETAIL") is None
	assert MAPPING.lookup("sales_tax_groups", "DOM") == ""
	assert MAPPING.default("company") == "Tasman Ridge Structures Ltd"


DEFAULTS = '[defaults]\ncompany = "C"\nterritory = "T"\ncountry = "N"\nweight_uom = "Kg"\n'


@pytest.mark.parametrize(
	("text", "message"),
	[
		("[defaults\n", "is not valid TOML"),
		(DEFAULTS + "[customer_group]\nA = 'B'\n", "sections the loader does not know: customer_group"),
		('[defaults]\ncompany = "C"\n', "needs these in [defaults]: territory, country, weight_uom"),
		(DEFAULTS + "colour = 'red'\n", "entries in [defaults] the loader does not know: colour"),
		(DEFAULTS + "[units]\nm = 1\n", "[units] 'm' must be text"),
		(DEFAULTS + "[units]\nm = ''\n", "[units] 'm' is empty; give the UOM it becomes"),
		(DEFAULTS + "[units]\nm = 'Metre'\nM = 'Metre'\n", "[units] lists 'M' twice"),
		(DEFAULTS + "[item_model_groups]\nAVG = 'Weighted average'\n", "it must be one of"),
		(DEFAULTS + "[tracking_dimension_groups]\nHEAT = 'heat'\n", "it must be one of 'none'"),
		('defaults = "C"\n', "defaults must be a table, written as [defaults] on its own line"),
		(DEFAULTS + "[units]\n", None),
		(DEFAULTS.replace("[defaults]\n", "units = 'Metre'\n[defaults]\n"), "units must be a table"),
	],
)
def test_a_mapping_file_with_mistakes_is_refused(text: str, message: str | None) -> None:
	if message is None:
		assert load_mapping(text, "test.toml").tables["units"] == {}
		return
	with pytest.raises(MappingError, match=re.escape(message)):
		load_mapping(text, "test.toml")


def test_empty_values_are_allowed_where_they_mean_set_nothing() -> None:
	mapping = load_mapping(DEFAULTS + "[sales_tax_groups]\nDOM = ''\n[item_tax_groups]\nGST = ''\n", "t.toml")
	assert mapping.lookup("sales_tax_groups", "dom") == ""


# Customers V3


def test_a_good_customer_row_becomes_a_record() -> None:
	result = one(CUSTOMERS, CUSTOMER)
	assert result.problems == ()
	record = result.record
	assert (record.key, record.name, record.party_type) == ("C000900", "Test Frames Ltd", "Company")
	assert (record.group, record.currency, record.payment_terms) == ("Main Contractors", "NZD", "Net 30")
	assert (record.tax_category, record.territory, record.credit_limit) == ("", "Waikato", 1000.0)
	assert record.on_hold is False
	assert record.address == Address("1 Test Street", "", "Hamilton", "", "3200", "New Zealand")
	assert record.contact.email == "accounts@testframes.example.com"
	assert record.contact.phone == "+64 7 000 0900"


def test_a_person_customer_is_named_from_first_and_last_name() -> None:
	row = with_values(
		CUSTOMER, PartyType="Person", OrganizationName="", PersonFirstName="Ana", PersonLastName="Rua"
	)
	record = one(CUSTOMERS, row).record
	assert (record.name, record.party_type, record.first_name, record.last_name) == (
		"Ana Rua",
		"Individual",
		"Ana",
		"Rua",
	)


@pytest.mark.parametrize(
	("values", "problem"),
	[
		({"CustomerAccount": ""}, "no customer account (CustomerAccount is empty)"),
		({"OrganizationName": ""}, "no customer name (OrganizationName is empty)"),
		({"PartyType": "Team"}, "party type 'Team' is neither Organization nor Person"),
		({"CustomerGroupId": ""}, "no customer group (CustomerGroupId is empty)"),
		(
			{"CustomerGroupId": "RETAIL"},
			"customer group 'RETAIL' has no entry in [customer_groups] of the mapping file",
		),
		({"SalesCurrencyCode": "NZ$"}, "currency 'NZ$' is not a three-letter ISO code"),
		({"SalesCurrencyCode": ""}, "no currency (SalesCurrencyCode is empty)"),
		({"PaymentTerms": "COD"}, "payment terms 'COD' has no entry in [payment_terms] of the mapping file"),
		(
			{"SalesTaxGroup": "ZERO"},
			"sales tax group 'ZERO' has no entry in [sales_tax_groups] of the mapping file",
		),
		(
			{"SalesDistrict": "OTG"},
			"sales district 'OTG' has no entry in [sales_districts] of the mapping file",
		),
		({"CreditLimit": "50,000"}, "credit limit '50,000' is not a number (use digits and a decimal point)"),
		({"CreditLimit": "-5"}, "credit limit -5 is negative"),
		({"OnHoldStatus": "Sometimes"}, "on-hold status 'Sometimes' is not one D365 uses"),
		(
			{"AddressCountryRegionId": "XYZ"},
			"country or region 'XYZ' has no entry in [countries] of the mapping file",
		),
	],
)
def test_each_kind_of_bad_customer_row_is_rejected_with_a_reason(
	values: dict[str, str], problem: str
) -> None:
	result = one(CUSTOMERS, with_values(CUSTOMER, **values))
	assert result.record is None
	assert any(found.startswith(problem) for found in result.problems), result.problems


def test_a_lower_case_currency_with_spaces_is_normalised() -> None:
	assert one(CUSTOMERS, with_values(CUSTOMER, SalesCurrencyCode=" aud ")).record.currency == "AUD"


def test_blank_party_and_product_types_take_the_d365_defaults() -> None:
	# Microsoft documents Organization and Item as the defaults when these are left out.
	assert one(CUSTOMERS, with_values(CUSTOMER, PartyType="")).record.party_type == "Company"
	assert one(VENDORS, with_values(VENDOR, VendorPartyType="")).record.party_type == "Company"
	assert one(PRODUCTS, with_values(PRODUCT, ProductType="")).record.is_stock_item is True


def test_blank_district_and_country_take_the_mapping_defaults() -> None:
	record = one(CUSTOMERS, with_values(CUSTOMER, SalesDistrict="", AddressCountryRegionId="")).record
	assert record.territory == "New Zealand"
	assert record.address.country == "New Zealand"


def test_a_multi_line_street_fills_both_address_lines() -> None:
	street = "Unit 4\r\n18 Test Street\r\nTe Rapa"
	record = one(CUSTOMERS, with_values(CUSTOMER, AddressStreet=street)).record
	assert (record.address.line1, record.address.line2) == ("Unit 4", "18 Test Street, Te Rapa")


@pytest.mark.parametrize(
	("hold", "on_hold", "note"),
	[
		("No", False, None),
		("Never", False, None),
		("", False, None),
		("All", True, None),
		("invoice", True, "is on hold for invoicing in D365"),
		("Payment", False, "is on hold for payments in D365; ERPNext has no such customer hold"),
		("Requisition", False, "is on hold for requisitions in D365"),
	],
)
def test_customer_holds(hold: str, on_hold: bool, note: str | None) -> None:
	result = one(CUSTOMERS, with_values(CUSTOMER, OnHoldStatus=hold))
	assert result.record.on_hold is on_hold
	assert any(found.startswith(note) for found in result.notes) if note else result.notes == ()


def test_missing_address_parts_and_bad_emails_are_notes_not_rejections() -> None:
	result = one(CUSTOMERS, with_values(CUSTOMER, AddressStreet="", PrimaryContactEmail="accounts@nowhere"))
	assert result.record.address is None
	assert result.record.contact.email == ""
	assert result.notes == (
		"address has no street; loaded without an address",
		"email 'accounts@nowhere' does not look like an email address; contact loaded without it",
	)
	blank = {key: "" for key in ("AddressStreet", "AddressCity", "AddressZipCode", "AddressCountryRegionId")}
	empty = one(CUSTOMERS, with_values(CUSTOMER, PrimaryContactEmail="", PrimaryContactPhone="", **blank))
	assert (empty.record.address, empty.record.contact) == (None, None)
	assert empty.notes == ("has no address; loaded without one",)


def test_every_row_with_a_repeated_account_is_rejected() -> None:
	rows = [
		CUSTOMER,
		with_values(CUSTOMER, CustomerAccount="C000901"),
		with_values(CUSTOMER, CustomerAccount="c000900"),
	]
	results = read_entity(CUSTOMERS, export(rows), MAPPING).results
	assert [result.rejected for result in results] == [True, False, True]
	assert results[0].problems == (
		"customer account C000900 appears on rows 2 and 4; keep one row per customer account",
	)


# Vendors V2


def test_a_good_vendor_row_from_an_upper_case_export_becomes_a_record() -> None:
	result = one(VENDORS, {key.upper(): value for key, value in VENDOR.items()})
	record = result.record
	assert (record.key, record.name, record.group) == ("V000900", "Test Steel Ltd", "Steel Distributors")
	assert (record.payment_terms, record.on_hold, record.hold_type) == (
		"20th of the month following",
		False,
		"",
	)
	assert record.address.country == "New Zealand"


@pytest.mark.parametrize(
	("hold", "hold_type"),
	[
		("No", ""),
		("Never", ""),
		("All", "All"),
		("Invoice", "Invoices"),
		("Payment", "Payments"),
		("Requisition", ""),
		("Purchase order", ""),
		("PurchaseOrder", ""),
	],
)
def test_vendor_holds_map_to_supplier_hold_types(hold: str, hold_type: str) -> None:
	result = one(VENDORS, with_values(VENDOR, OnHoldStatus=hold))
	assert (result.record.on_hold, result.record.hold_type) == (bool(hold_type), hold_type)
	if hold == "Requisition":
		assert result.notes == (
			"is on hold for requisitions in D365; ERPNext has no such supplier hold, so it is not held",
		)
	if hold.startswith("Purchase"):
		assert result.notes[0].startswith("is on hold for purchase orders in D365")


@pytest.mark.parametrize(
	("values", "problem"),
	[
		({"VendorAccountNumber": ""}, "no vendor account (VendorAccountNumber is empty)"),
		({"VendorOrganizationName": ""}, "no vendor name (VendorOrganizationName is empty)"),
		({"VendorGroupId": "OFFSHORE"}, "vendor group 'OFFSHORE' has no entry in [vendor_groups]"),
		({"DefaultPaymentTermsName": "Net45"}, "payment terms 'Net45' has no entry in [payment_terms]"),
		({"CurrencyCode": "DOLLARS"}, "currency 'DOLLARS' is not a three-letter ISO code"),
	],
)
def test_each_kind_of_bad_vendor_row_is_rejected_with_a_reason(values: dict[str, str], problem: str) -> None:
	result = one(VENDORS, with_values(VENDOR, **values))
	assert result.record is None
	assert any(found.startswith(problem) for found in result.problems), result.problems


def test_a_person_vendor_and_its_state() -> None:
	row = with_values(
		VENDOR,
		VendorPartyType="Person",
		VendorOrganizationName="",
		PersonFirstName="Mia",
		PersonLastName="Kahu",
	)
	record = one(VENDORS, {**row, "AddressStateId": "WKO"}).record
	assert (record.name, record.party_type, record.address.state) == ("Mia Kahu", "Individual", "WKO")


# Released products V2


def test_a_good_product_row_becomes_a_record() -> None:
	result = one(PRODUCTS, PRODUCT)
	assert (result.problems, result.notes) == ((), ())
	record = result.record
	assert (record.key, record.name, record.description, record.group) == (
		"TEST-1",
		"Test beam",
		"Test beam",
		"Steel Sections",
	)
	assert (record.stock_uom, record.purchase_uom, record.sales_uom) == ("Metre", "Metre", "Metre")
	assert (record.is_stock_item, record.valuation_method, record.has_batch_no, record.has_serial_no) == (
		True,
		"FIFO",
		True,
		False,
	)
	assert (record.weight_per_unit, record.weight_uom, record.valuation_rate) == (40.5, "Kg", 120.0)
	assert (record.tax_templates, record.disabled) == ((), False)


def test_a_service_is_not_a_stock_item_and_keeps_no_valuation_method() -> None:
	row = with_values(
		PRODUCT, ProductType="Service", ItemModelGroupId="FIFO", TrackingDimensionGroupName="NONE"
	)
	record = one(PRODUCTS, row).record
	assert (record.is_stock_item, record.valuation_method) == (False, "")


@pytest.mark.parametrize(
	("values", "problem"),
	[
		({"ItemNumber": ""}, "no item number (ItemNumber is empty)"),
		({"ProductName": "", "SearchName": ""}, "no product name"),
		({"ProductSubType": "ProductMaster"}, "is a product master; items with variants are not loaded"),
		({"ProductType": "Kit"}, "product type 'Kit' is neither Item nor Service"),
		({"ProductGroupId": "BOLTS"}, "item group 'BOLTS' has no entry in [item_groups]"),
		({"InventoryUnitSymbol": ""}, "no inventory unit (InventoryUnitSymbol is empty)"),
		(
			{"InventoryUnitSymbol": "sqm", "PurchaseUnitSymbol": "sqm"},
			"inventory unit 'sqm' has no entry in [units]",
		),
		({"TrackingDimensionGroupName": "LOT"}, "tracking dimension group 'LOT' has no entry"),
		({"ItemModelGroupId": "WAVG"}, "item model group 'WAVG' has no entry in [item_model_groups]"),
		({"ProductType": "Service"}, "is a service but its tracking dimension group 'HEAT' tracks batches"),
		({"NetProductWeight": "heavy"}, "net weight 'heavy' is not a number"),
		({"ProductLifecycleStateId": "Draft"}, "lifecycle state 'Draft' has no entry in [lifecycle_states]"),
	],
)
def test_each_kind_of_bad_product_row_is_rejected_with_a_reason(values: dict[str, str], problem: str) -> None:
	result = one(PRODUCTS, with_values(PRODUCT, **values))
	assert result.record is None
	assert any(found.startswith(problem) for found in result.problems), result.problems


def test_an_unmapped_inventory_unit_is_reported_once() -> None:
	result = one(
		PRODUCTS,
		with_values(PRODUCT, InventoryUnitSymbol="sqm", PurchaseUnitSymbol="SQM", SalesUnitSymbol="sqm"),
	)
	assert result.problems == ("inventory unit 'sqm' has no entry in [units] of the mapping file",)


def test_a_different_purchase_unit_is_left_off_with_a_note() -> None:
	result = one(PRODUCTS, with_values(PRODUCT, PurchaseUnitSymbol="len"))
	assert result.record.purchase_uom == ""
	assert result.notes[0].startswith("purchase unit 'len' differs from the inventory unit")


def test_an_obsolete_product_is_disabled_and_zero_weight_is_no_weight() -> None:
	record = one(
		PRODUCTS, with_values(PRODUCT, ProductLifecycleStateId="obsolete", NetProductWeight="0")
	).record
	assert record.disabled is True
	assert (record.weight_per_unit, record.weight_uom) == (None, "")


def test_documented_alternative_spellings_load() -> None:
	row = {
		key: value for key, value in PRODUCT.items() if key not in ("ProductGroupId", "PurchaseUnitSymbol")
	}
	record = one(PRODUCTS, {**row, "ITEMGROUP": "PLATE", "PURCHUNITSYMBOL": "m"}).record
	assert (record.group, record.purchase_uom) == ("Plate", "Metre")


def test_without_a_product_name_column_items_are_named_from_the_search_name() -> None:
	row = {key: value for key, value in PRODUCT.items() if key != "ProductName"}
	batch = read_entity(PRODUCTS, export([row]), MAPPING)
	assert batch.results[0].record.name == "TESTBEAM"
	assert batch.notes[0].startswith("The file has no ProductName column.")


# The report


def outcome(number: int, action: str, **values) -> Outcome:
	return Outcome(number=number, key=f"K{number}", action=action, **values)


REPORT = Report(
	entity_label="Customers V3",
	aot_name="CustCustomerV3Entity",
	doctype="Customer",
	file_name="export.csv",
	mapping_name="mapping.toml",
	committed=False,
	outcomes=(
		outcome(2, CREATE, name="A Ltd"),
		outcome(3, UPDATE, name="B Ltd", changes=("Payment Terms Template: Net 30 to Net 7",)),
		outcome(4, UNCHANGED, name="C Ltd"),
		Outcome(5, "", REJECT, problems=("no customer account (CustomerAccount is empty)",)),
		outcome(6, CREATE, name="D Ltd", notes=("has no address; loaded without one",)),
	),
	ignored_columns=("LanguageId",),
)


def test_a_dry_run_report_counts_every_row_and_says_nothing_was_written() -> None:
	text = format_report(REPORT)
	assert "Dry run: nothing was written. Add --commit to write." in text
	for label, count in (
		("Rows read", 5),
		("Would create", 2),
		("Would update", 1),
		("Unchanged", 1),
		("Rejected", 1),
	):
		assert re.search(rf"^{label} +{count}$", text, re.MULTILINE), label
	assert "  Row 5: no customer account (CustomerAccount is empty)" in text
	assert "  Row 3 (K3): B Ltd\n      Payment Terms Template: Net 30 to Net 7" in text
	assert "  Row 6 (K6): has no address; loaded without one" in text
	assert "Columns not loaded (1): LanguageId" in text


def test_a_committed_report_says_what_was_done() -> None:
	text = format_report(Report(**{**REPORT.__dict__, "committed": True}))
	assert "Committed: the rows below were written in one transaction." in text
	assert re.search(r"^Created +2$", text, re.MULTILINE)
	assert "Updated (Customer)" in text


def test_a_failed_commit_says_the_file_was_rolled_back() -> None:
	failed = Report(**{**REPORT.__dict__, "committed": True, "failure": "Row 2 (K2) failed in ERPNext: no"})
	text = format_report(failed)
	assert "Nothing was written: ERPNext refused a row, so the whole file was rolled back." in text
	assert "  Row 2 (K2) failed in ERPNext: no" in text
	assert re.search(r"^Would create +2$", text, re.MULTILINE)


def test_a_dry_run_that_erpnext_refused_says_a_commit_would_roll_back() -> None:
	refused = Report(**{**REPORT.__dict__, "failure": "ERPNext refused Row 2 (K2). A committed run would"})
	text = format_report(refused)
	assert text.splitlines()[2:4] == [
		"Dry run: nothing was written. Add --commit to write.",
		"  ERPNext refused Row 2 (K2). A committed run would",
	]
	assert not refused.written


def test_differences_name_each_stored_value_that_changed() -> None:
	before = {"Payment Terms": "Net 30", "Description": "Nuts &amp; bolts", "Tax ID": ""}
	after = {"Payment Terms": "Net 7", "Description": "Nuts &amp; bolts", "Tax ID": "123"}
	assert differences(before, after) == ("Payment Terms: Net 30 to Net 7", "Tax ID: (empty) to 123")


def test_a_value_erpnext_stored_cleaned_is_unchanged_on_the_next_run() -> None:
	# Both sides are read back from the site, so the cleaned form is compared with itself.
	stored = {"Description": "M16 nut &amp; washer", "contact emails": "a@example.com"}
	assert differences(stored, dict(stored)) == ()


# The samples and the module boundary

# Rejections the samples are built to show, found without a site. The site adds one more in each of
# the customer file (FJD is not enabled) and the product file (FAS-M24-80 already exists), and the
# six heat-tracked products while Stock Settings has batch numbers off.
SAMPLE_REJECTS = {"customers": [6, 14, 15, 17], "vendors": [4, 13, 14, 15, 16], "products": [16, 17, 18]}


@pytest.mark.parametrize("key", sorted(ENTITIES))
def test_each_sample_loads_with_its_planned_rejections(key: str) -> None:
	entity = ENTITIES[key]
	data = (SAMPLES / entity.sample_name).read_bytes()
	assert data.startswith(b"\xef\xbb\xbf")
	batch = read_entity(entity, data, MAPPING)
	assert 12 <= len(batch.results) <= 20
	assert [result.number for result in batch.results if result.rejected] == SAMPLE_REJECTS[key]


def test_the_product_sample_has_an_ampersand_description_that_loads() -> None:
	batch = read_entity(PRODUCTS, (SAMPLES / PRODUCTS.sample_name).read_bytes(), MAPPING)
	[record] = [result.record for result in batch.results if result.key == "FAS-NUT-M16"]
	assert "&" in record.description and "&" in record.name


def test_samples_use_only_example_domains() -> None:
	for entity in (CUSTOMERS, VENDORS):
		path = SAMPLES / entity.sample_name
		emails = re.findall(r"[\w.+-]+@[\w.-]+", path.read_text(encoding="utf-8-sig"))
		assert emails
		# The one malformed address in the customers file is deliberate; it has no domain to reach.
		assert all(email.endswith("example.com") or "." not in email.split("@")[1] for email in emails), path


def test_the_pure_loader_modules_never_import_frappe() -> None:
	package = PACKAGE_ROOT / "demo" / "d365"
	offenders = [
		str(path.relative_to(REPO_ROOT))
		for path in sorted(package.rglob("*.py"))
		if path.name != "writer.py" and "frappe" in imported_top_level_names(path.read_text(encoding="utf-8"))
	]
	assert offenders == []
	assert "frappe" in imported_top_level_names((package / "writer.py").read_text(encoding="utf-8"))


def test_python_sources_spell_the_byte_order_mark_as_an_escape() -> None:
	# A literal U+FEFF is invisible in an editor and in review; the escape is not.
	literal = chr(0xFEFF)
	offenders = [
		str(path.relative_to(REPO_ROOT))
		for root in (PACKAGE_ROOT, REPO_ROOT / "tests")
		for path in sorted(root.rglob("*.py"))
		if literal in path.read_text(encoding="utf-8")
	]
	assert offenders == []


def test_the_samples_are_found_from_the_package() -> None:
	assert Path(SAMPLES).is_dir()
	assert {path.name for path in SAMPLES.iterdir()} >= {entity.sample_name for entity in ENTITIES.values()}
