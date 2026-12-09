"""Wages, overheads and tax: the costs of running the business that no sales or purchase document
carries, paid from the bank by journal.

Accounts are named as in the New Zealand chart with account numbers. Amounts are for a full month;
a month the history only partly covers pays its share by working days. None of it is tagged to a
project, so project costs stay what the documents booked against them say.
"""

WAGES_ACCOUNT = "Wages & Salaries"
# What a month's payroll costs at least, before the workshop and site hours of a busy month push it
# up. The workshop's machine time and the crews' timesheet hours are both priced into stock and
# projects at cost rates, so the payroll must always cover them.
BASE_MONTHLY_WAGES = 36000.0
# Payroll over the hours priced into stock and projects: idle time, leave and supervision.
WAGE_COVER = 1.05
# How the payroll splits across cost centres.
WAGE_SPLIT = (("Fabrication", 0.55), ("Construction", 0.3), ("Overheads", 0.15))
# Employer costs as a share of the payroll: (account, cost centre, share).
PAYROLL_COSTS = (
	("KiwiSaver Employer Contribution", "Overheads", 0.03),
	("ACC Levies", "Overheads", 0.012),
)

# Monthly overheads: (account, cost centre, amount).
OVERHEADS = (
	("Rent", "Overheads", 5800.0),
	("Power", "Fabrication", 2600.0),
	("Telephone", "Overheads", 380.0),
	("Insurance", "Overheads", 1450.0),
	("Accounting Fees", "Overheads", 900.0),
	("Repairs and Maintenance", "Fabrication", 1500.0),
	("Advertising and Marketing", "Overheads", 400.0),
)

# The opening bank balance is at least this, and leaves at least the cushion at the low point.
MINIMUM_OPENING_BANK = 50000.0
BANK_CUSHION = 40000.0

# Two-monthly GST periods end with these months; the return is paid by the 28th of the next month,
# except the periods ending November (15 January) and March (7 May).
GST_PERIOD_END_MONTHS = (1, 3, 5, 7, 9, 11)
