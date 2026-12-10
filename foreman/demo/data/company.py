"""The company, its settings and its structure."""

COMPANY = "Tasman Ridge Structures Ltd"
ABBR = "TRS"
COUNTRY = "New Zealand"
CURRENCY = "NZD"
TIME_ZONE = "Pacific/Auckland"
LANGUAGE = "English"
DOMAIN = "tasmanridge.example.com"
# ERPNext's print view will not print its own formats until the company has a phone number. A local
# number cannot start with 0 (the trunk prefix), so this one cannot reach anyone. It is not printed
# under the Tasman Ridge letter head.
PHONE = "+64 7 000 0000"

# The chart ERPNext ships for New Zealand (erpnext/accounts/doctype/account/chart_of_accounts/
# verified/nz_standard_chart_of_accounts.json).
CHART_OF_ACCOUNTS = "New Zealand - Chart of Accounts with Account Numbers"

COMPANY_DETAILS = {
	"email": f"office@{DOMAIN}",
	"website": f"https://{DOMAIN}",
	"date_of_incorporation": "2004-08-02",
}

COMPANY_ADDRESS = {
	"address_title": COMPANY,
	"address_line1": "27 Foundry Road",
	"address_line2": "Te Rapa",
	"city": "Hamilton",
	"pincode": "3200",
	"country": COUNTRY,
	"email_id": f"office@{DOMAIN}",
}

SYSTEM_SETTINGS = {
	"time_zone": TIME_ZONE,
	"date_format": "dd-mm-yyyy",
	"number_format": "#,###.##",
	"currency": CURRENCY,
	"currency_precision": "2",
	"float_precision": "3",
	"first_day_of_the_week": "Monday",
	"country": COUNTRY,
	"enable_scheduler": 1,
	# Nothing that nags on first sign-in: no onboarding tours, no update or change log pop-ups.
	"enable_onboarding": 0,
	"disable_system_update_notification": 1,
	"disable_change_log_notification": 1,
	"enable_telemetry": 0,
}

CURRENCY_SETTINGS = {"symbol": "$", "number_format": "#,###.##", "smallest_currency_fraction_value": 0.01}
# Invoices total to the cent; no separate rounded total.
GLOBAL_DEFAULTS = {"disable_rounded_total": 1}

COST_CENTRES = ["Fabrication", "Construction", "Overheads"]
# ERPNext creates "Main" as the company's default, round-off and depreciation cost centre. The seed
# renames it to this one, so every default (and every link to it) lands on Overheads.
DEFAULT_COST_CENTRE = "Overheads"
ERPNEXT_DEFAULT_COST_CENTRE = "Main"

# A workshop calendar of weekends over the open fiscal years, so job cards are not planned on them.
HOLIDAY_LIST = "TRS Workshop Calendar"
WEEKEND = ("Saturday", "Sunday")

# ERPNext creates "Finished Goods" with the company; the seed reuses it.
WAREHOUSES = ["Raw Steel Yard", "Fabrication WIP", "Finished Goods", "Consumables Store"]

# The company's default warehouses after setup; ERPNext's own "Stores" and "Work In Progress" are
# disabled so pickers only offer the four above.
DEFAULT_WAREHOUSES = {
	"default_warehouse": "Raw Steel Yard",
	"default_wip_warehouse": "Fabrication WIP",
	"default_fg_warehouse": "Finished Goods",
}
UNUSED_DEFAULT_WAREHOUSES = ["Stores", "Work In Progress"]

# Account names below are as in the New Zealand chart, without their numbers and company suffix.

# ERPNext picks the first account of each type, which in the NZ chart makes "Work In Progress"
# the inventory account and "Stock Write Off" the adjustment account. These are the right ones.
COMPANY_ACCOUNTS = {
	"default_inventory_account": "Stock on Hand",
	"stock_adjustment_account": "Stock Adjustment",
}
WAREHOUSE_ACCOUNTS = {"Fabrication WIP": "Work In Progress"}

GST_RATE = 15.0
GST_TEMPLATE = "NZ GST 15%"
GST_SALES_ACCOUNT = "GST Payable"
GST_PURCHASE_ACCOUNT = "GST Receivable"
# Company creation also adds generic GST templates (from ERPNext's country_wise_tax.json) on a new
# "GST" account under a new "Duties and Taxes" group, beside the chart's own GST accounts. The seed
# replaces them with the templates above.
GENERIC_TAX_TEMPLATE = "New Zealand"
GENERIC_TAX_ACCOUNTS = ("GST", "Duties and Taxes")

# Opening stock needs a balance-sheet difference account; the NZ chart has none of type
# "Temporary", so the seed adds one under Equity.
OPENING_ACCOUNT = "Opening Balances"
