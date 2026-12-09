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
	assert P.on(date(2026, 12, 12), 0) == date(2026, 12, 11)  # Saturday back to Friday
	assert P.on(date(2026, 12, 10), 3) == date(2026, 12, 7)  # a Monday stays
	assert P.on(date(2026, 12, 10), 4) == date(2026, 12, 4)  # a Sunday back to Friday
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
		assert days[0] >= plan.today - timedelta(days=HISTORY_DAYS)
		assert days[-1] <= plan.today
		assert all(day.weekday() < 5 for day in days)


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
	level = history.M20
	for plan in plans:
		on_hand = plan.store_stock(level)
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
	for plan in plans:
		assert 3 <= len(plan.open_orders_due_this_week()) <= 4, plan.today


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
