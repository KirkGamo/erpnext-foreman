import calendar
from datetime import date, timedelta

import pytest

from foreman.demo import plan as P
from foreman.demo.data import history, items, parties, projects
from foreman.demo.helpers import HISTORY_DAYS

TODAY = date(2026, 12, 10)
# Every weekday and weekend over more than a year, so month ends, the 20th and weekends all come up.
SEED_DAYS = [date(2026, 11, 1) + timedelta(days=offset) for offset in range(0, 400, 3)]


@pytest.fixture(scope="module")
def plan() -> P.Plan:
	return P.build_plan(TODAY)


@pytest.fixture(scope="module")
def plans() -> list[P.Plan]:
	return [P.build_plan(day) for day in SEED_DAYS]


def test_dates_are_working_days() -> None:
	# A Saturday today goes back to Thursday or Friday.
	assert P.on(date(2026, 12, 12), 0) in (date(2026, 12, 10), date(2026, 12, 11))
	assert P.on(date(2026, 12, 10), 3) == date(2026, 12, 7)  # a Monday stays
	assert P.on(date(2026, 12, 10), 4) == date(2026, 12, 7)  # a past Sunday forward to Monday
	# A Sunday whose Monday is still to come goes back to Thursday or Friday.
	assert P.on(date(2026, 12, 13), 0) in (date(2026, 12, 10), date(2026, 12, 11))
	assert P.on(date(2026, 12, 10), -2) == date(2026, 12, 14)  # a future Saturday forward to Monday


def test_due_dates_follow_the_payment_terms() -> None:
	assert P.due_date(date(2026, 9, 3), "20th of the month following") == date(2026, 10, 20)
	assert P.due_date(date(2026, 1, 31), "20th of the month following") == date(2026, 2, 20)
	assert P.due_date(date(2026, 9, 3), "Net 30") == date(2026, 10, 3)
	assert P.due_date(date(2026, 9, 3), "Net 7") == date(2026, 9, 10)


def test_the_plan_is_the_same_every_time() -> None:
	assert P.build_plan(TODAY).events == P.build_plan(TODAY).events


def test_documents_are_in_date_order_within_the_history(plans) -> None:
	for plan in plans:
		days = [event.day for event in plan.events]
		assert days == sorted(days)
		# The opening bank balance goes on the opening stock's day, the day before the history.
		assert plan.events[0].key == "JE-OPENING-BANK"
		assert days[0] == plan.today - timedelta(days=HISTORY_DAYS + 1)
		assert days[1] >= plan.today - timedelta(days=HISTORY_DAYS)
		assert days[-1] <= plan.today
		assert all(day.weekday() < 5 for day in days[1:])


def test_every_reference_points_to_an_earlier_document(plan) -> None:
	seen: set[str] = set()
	for event in plan.events:
		assert event.key not in seen, event.key
		for field in ("quotation", "sales_order", "work_order", "source", "order", "invoice"):
			ref = getattr(event, field, None)
			if ref:
				assert ref in seen, f"{event.key} refers to {ref} before it exists"
		seen.add(event.key)


def test_every_party_item_and_project_is_a_master(plan) -> None:
	customers = {party.name for party in parties.CUSTOMERS}
	suppliers = {party.name for party in parties.SUPPLIERS}
	codes = set(items.ITEMS_BY_CODE)
	names = set(projects.PROJECTS_BY_NAME)
	for event in plan.events:
		if isinstance(event, P.Journal):
			continue
		if customer := getattr(event, "customer", None):
			assert customer in customers
		if supplier := getattr(event, "supplier", None):
			assert supplier in suppliers
		if project := getattr(event, "project", None):
			assert project in names
		for line in getattr(event, "lines", ()):
			code = line.item if isinstance(line, P.Line) else line[0]
			assert code in codes
	for project in projects.PROJECTS:
		assert project.customer in customers


def test_sales_lines_have_prices_and_purchases_come_from_linked_suppliers(plan) -> None:
	linked = dict(parties.item_suppliers())
	for event in plan.of(P.SalesOrder) + plan.of(P.Quotation):
		assert all(line.rate and line.rate > 0 for line in event.lines)
	for order in plan.of(P.PurchaseOrder):
		for line in order.lines:
			assert order.supplier in linked[line.item], (order.key, line.item)
			assert line.rate > 0


def test_stock_never_goes_negative_on_any_day(plans) -> None:
	# build_plan raises PlanError if it would; reaching here for every day is the test.
	assert len(plans) == len(SEED_DAYS)


def test_exactly_three_invoices_are_more_than_30_days_overdue(plans) -> None:
	intended = {"SI-COASTAL-DC-D2", "SI-S07-D1", "SI-S10-D1"}
	for plan in plans:
		overdue = plan.overdue_invoices()
		assert {invoice.key for invoice in overdue} == intended, plan.today
		assert 2 <= len({invoice.customer for invoice in overdue}) <= 3
		unpaid = [invoice for invoice in plan.invoices if invoice.paid_on is None]
		assert len(unpaid) > 3, "receivables should also hold invoices that are not yet overdue"
		assert any(invoice.paid_on for invoice in plan.invoices)


def test_overdue_invoices_land_in_more_than_one_ageing_bucket(plan) -> None:
	buckets = {((plan.today - invoice.due).days - 1) // 30 for invoice in plan.overdue_invoices()}
	assert len(buckets) >= 2


def test_bolts_end_below_their_reorder_level_through_use(plans) -> None:
	for plan in plans:
		on_hand = plan.store_stock(history.M20)
		assert 250 <= on_hand <= 350, (plan.today, on_hand)
		assert on_hand < 500


def test_twenty_pf18_frames_are_short_of_exactly_the_planned_items(plans) -> None:
	for plan in plans:
		assert plan.harbour_shortages() == set(history.SHORT_FOR_HARBOUR), plan.today


def test_harbour_has_a_work_order_for_twenty_frames_that_has_not_started(plan) -> None:
	orders = [
		order for order in plan.of(P.WorkOrder) if order.project == projects.HARBOUR and order.qty == 20
	]
	assert len(orders) == 1
	transferred = {event.work_order for event in plan.of(P.MaterialTransfer)}
	made = {event.work_order for event in plan.of(P.Manufacture)}
	assert orders[0].key not in transferred
	assert len(made) >= 10
	assert transferred - made, "at least one work order should be in process"


def test_the_latest_m20_order_is_at_a_higher_price(plan) -> None:
	orders = [
		order for order in plan.of(P.PurchaseOrder) if any(line.item == history.M20 for line in order.lines)
	]
	assert all(order.supplier == history.M20_SUPPLIER for order in orders)
	older, newer = (next(line for line in order.lines if line.item == history.M20) for order in orders[-2:])
	assert older.rate == history.M20_OLD_RATE < newer.rate == history.M20_NEW_RATE
	assert newer.rate != items.ITEMS_BY_CODE[history.M20].buying_rate
	assert plan.of(P.PriceChange)[0].rate == newer.rate


def test_three_or_four_purchase_orders_are_due_this_week_and_not_received(plans) -> None:
	open_keys = {purchase.key for purchase in history.PURCHASES if purchase.due_this_week}
	for plan in plans:
		due = plan.open_orders_due_this_week()
		assert {order.key for order in due} == open_keys, plan.today
		assert 3 <= len(due) <= 4
		for order in due:
			# After today, and within today and the next seven days, whatever day the seed runs.
			assert plan.today < order.schedule_date <= plan.today + timedelta(days=7), plan.today
			assert order.schedule_date.weekday() < 5
		assert 2 <= len({order.schedule_date for order in due}) <= 3


def test_310ub40_stays_in_two_warehouses(plans) -> None:
	for plan in plans:
		holding = {
			warehouse for (code, warehouse), qty in plan.stock.items() if code == "310UB40" and qty > 0
		}
		assert len(holding) >= 2


def test_one_project_is_over_budget_and_late_and_one_is_only_late(plan) -> None:
	def status(name: str) -> tuple[bool, bool]:
		project = projects.PROJECTS_BY_NAME[name]
		cost, percent = plan.project_costs[name]
		forecast = cost * 100 / percent if 0 < percent < 100 else cost
		late = project.end > 0 and any(task.done < 1 and task.end > 0 for task in project.tasks)
		return cost > project.estimate or forecast > project.estimate * 1.05, late

	assert status(projects.COASTAL) == (True, True)
	cost, _ = plan.project_costs[projects.COASTAL]
	assert cost > projects.PROJECTS_BY_NAME[projects.COASTAL].estimate * 1.05
	assert status(projects.HARBOUR) == (False, True)
	for name in (projects.TE_RAPA, projects.LIBRARY, projects.PETONE):
		assert status(name) == (False, False), name


def test_volumes_suit_a_mid_size_fabricator(plan) -> None:
	assert 25 <= len(plan.of(P.SalesOrder)) <= 40
	assert 25 <= len(plan.of(P.PurchaseOrder)) <= 45
	assert len(projects.PROJECTS) == 5


def test_harbour_and_coastal_projects_exist_for_their_customers() -> None:
	assert projects.PROJECTS_BY_NAME[projects.HARBOUR].customer == "Harbourview Properties Ltd"
	assert projects.PROJECTS_BY_NAME[projects.COASTAL].customer == "Coastal Developments Ltd"
	for project in projects.PROJECTS:
		assert [task.subject for task in project.tasks] == list(projects.TASK_WEIGHTS)


def test_late_payment_is_capped_so_old_invoices_are_paid() -> None:
	for job in history.JOBS:
		for entry in job.deliveries + job.claims:
			assert entry.pay is None or entry.pay <= P.LATEST_PAYMENT


def test_the_business_makes_a_fabricators_margin(plans) -> None:
	for plan in plans:
		assert 0.30 <= plan.gross_margin <= 0.50, plan.today
		# Single digits to low teens after wages and overheads.
		assert 0.04 <= plan.net_margin <= 0.13, (plan.today, plan.net_margin)


def test_payroll_covers_the_workshop_and_site_hours_every_month(plans) -> None:
	for plan in plans:
		assert plan.wages
		for month, needed in plan.workshop_and_labour.items():
			assert plan.wages[month] >= needed, (plan.today, month)


def test_the_bank_is_never_overdrawn(plans) -> None:
	for plan in plans:
		assert plan.bank[0][1] > 0
		assert min(balance for _, balance in plan.bank) > 0, plan.today


def test_gst_is_paid_for_each_completed_period(plans) -> None:
	for plan in plans:
		returns = plan.of(P.GstReturn)
		for gst_return in returns:
			assert gst_return.period_end.month % 2 == 1
			assert gst_return.period_end < gst_return.day <= plan.today
		ends = [gst_return.period_end for gst_return in returns]
		assert ends == sorted(set(ends))
		# Every period that ended in the history and is due by today has a return.
		period_ends = [
			date(year, month, calendar.monthrange(year, month)[1])
			for year in (2026, 2027, 2028)
			for month in (1, 3, 5, 7, 9, 11)
		]
		due = [
			end
			for end in period_ends
			if plan.today - timedelta(days=HISTORY_DAYS) <= end and P.gst_payment_day(end) <= plan.today
		]
		assert ends == due


def test_no_weekday_holds_much_more_than_a_third_of_any_document(plans) -> None:
	kinds = (P.Quotation, P.SalesOrder, P.DeliveryNote, P.SalesInvoice, P.PurchaseOrder, P.PurchaseInvoice)
	for plan in plans:
		for kind in kinds:
			days = [event.day.weekday() for event in plan.of(kind)]
			busiest = max(days.count(weekday) for weekday in range(5))
			assert busiest / len(days) <= 0.4, (plan.today, kind.__name__)


def test_erection_takes_one_to_three_weeks() -> None:
	for project in projects.PROJECTS:
		erection = next(task for task in project.tasks if task.subject == "Erection")
		assert 7 <= erection.start - erection.end <= 21, project.name


def test_timesheets_vary_by_day_and_read_as_a_description(plan) -> None:
	timesheets = plan.of(P.Timesheet)
	hours = {hours for timesheet in timesheets for _, hours in timesheet.logs}
	assert len(hours) > 3
	for timesheet in timesheets:
		assert timesheet.project in timesheet.note
		assert "TS-" not in timesheet.note
		assert all(6 <= hours / 2 <= 8.5 or 6 <= hours <= 8.5 for _, hours in timesheet.logs)


def test_the_held_coastal_invoice_says_why(plan) -> None:
	held = next(invoice for invoice in plan.invoices if invoice.key == "SI-COASTAL-DC-D2")
	assert held.paid_on is None
	assert "defects" in held.remarks
	assert "holding payment" in projects.PROJECTS_BY_NAME[projects.COASTAL].notes
