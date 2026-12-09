"""Turn the job tables into the documents to post, dated and in order. No Frappe imports.

`build_plan(today)` returns every document the history needs as an event with a date and a key.
Posting them in the order given builds the stock and general ledgers forwards, so nothing needs
reposting. The plan also simulates stock: it buys what the jobs use from the main supplier just in
time, refuses a plan that would take any stock below zero, and works out the figures the story
relies on (overdue invoices, the shortage for 20 PF-18 frames, the bolts left in the store) so
they can be tested without a site.
"""

import calendar
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from foreman.demo.data import company as company_data
from foreman.demo.data import history as data
from foreman.demo.data import items as item_data
from foreman.demo.data import ledger as ledger_data
from foreman.demo.data import manufacturing as mfg_data
from foreman.demo.data import parties as party_data
from foreman.demo.data import projects as project_data
from foreman.demo.data import stock as stock_data
from foreman.demo.helpers import HISTORY_DAYS, money, stable_hash

DAY = timedelta(days=1)
WIP = "Fabrication WIP"
FINISHED_GOODS = "Finished Goods"
# A payment is never later than this after the due date, so anything more overdue is unpaid on purpose.
LATEST_PAYMENT = 30
OVERDUE_DAYS = 30
GST_RATE = company_data.GST_RATE / 100

ITEMS = item_data.ITEMS_BY_CODE
BOMS = {bom.item: bom for bom in mfg_data.BOMS}
WORKSTATION_RATES = {workstation.name: workstation.hour_rate for workstation in mfg_data.WORKSTATIONS}
CUSTOMERS = {party.name: party for party in party_data.CUSTOMERS}
SUPPLIERS = {party.name: party for party in party_data.SUPPLIERS}
TERMS = {terms.name: terms for terms in party_data.PAYMENT_TERMS}
SUPPLIER_RATES = {(code, supplier): rate for code, supplier, rate in party_data.supplier_prices()}
MAIN_SUPPLIER = {code: suppliers[0] for code, suppliers in party_data.item_suppliers()}


class PlanError(Exception):
	"""The tables describe a history that cannot be posted, such as stock going below zero."""


# Dates


def on(today: date, days_ago: int) -> date:
	"""The working day `days_ago` before today.

	A past Sunday moves forward to Monday when that is not after today. Any other past weekend day
	moves back to Thursday or Friday, chosen from the date, so documents do not pile up on Fridays.
	A future weekend day moves forward to Monday."""
	day = today - timedelta(days=days_ago)
	if day.weekday() < 5:
		return day
	monday = day + timedelta(days=7 - day.weekday())
	if day > today or (day.weekday() == 6 and monday <= today):
		return monday
	return weekday_before(day)


def next_workday(day: date) -> date:
	while day.weekday() >= 5:
		day += DAY
	return day


def weekday_before(day: date) -> date:
	"""`day`, or for a weekend day the Thursday or Friday before it, chosen from the date."""
	if day.weekday() < 5:
		return day
	friday = day - timedelta(days=day.weekday() - 4)
	return friday - DAY if stable_hash(day.isoformat()) % 2 else friday


def workdays_before(day: date, count: int) -> date:
	"""The working day `count` working days before `day`."""
	while count > 0:
		day -= DAY
		if day.weekday() < 5:
			count -= 1
	return day


def workdays_after(day: date, count: int) -> list[date]:
	"""The next `count` working days after `day`."""
	days = []
	while len(days) < count:
		day += DAY
		if day.weekday() < 5:
			days.append(day)
	return days


def due_date(invoice_day: date, terms_name: str) -> date:
	"""When an invoice falls due under a payment terms template, as ERPNext works it out."""
	terms = TERMS[terms_name]
	if terms.due_date_based_on == "Day(s) after invoice date":
		return invoice_day + timedelta(days=terms.credit_days)
	if terms.due_date_based_on == "Day(s) after the end of the invoice month":
		last = invoice_day.replace(day=calendar.monthrange(invoice_day.year, invoice_day.month)[1])
		return last + timedelta(days=terms.credit_days)
	raise ValueError(f"unknown due date basis {terms.due_date_based_on!r}")


def month_of(day: date) -> tuple[int, int]:
	return (day.year, day.month)


def workdays_between(first: date, last: date) -> int:
	return sum(
		1 for offset in range((last - first).days + 1) if (first + timedelta(days=offset)).weekday() < 5
	)


def day_hours(key: str, day: date) -> float:
	"""Hours one person or crew books on a day: 6 to 8.5, varying from day to day."""
	return 6.0 + 0.5 * (stable_hash(f"{key}/{day.isoformat()}") % 6)


def last_workday_on_or_before(day: date) -> date:
	while day.weekday() >= 5:
		day -= DAY
	return day


def gst_payment_day(period_end: date) -> date:
	"""When the GST return for a period ending on `period_end` is paid."""
	following = period_end + DAY
	if period_end.month == 11:
		day = date(period_end.year + 1, 1, 15)
	elif period_end.month == 3:
		day = date(period_end.year, 5, 7)
	else:
		day = following.replace(day=28)
	return last_workday_on_or_before(day)


def week_days(today: date) -> list[date]:
	"""Monday to Friday of the week `today` falls in."""
	monday = today - timedelta(days=today.weekday())
	return [monday + timedelta(days=offset) for offset in range(5)]


# Events. Each is one document; `key` is how later events refer to it.


@dataclass(frozen=True)
class Line:
	item: str
	qty: float
	rate: float


@dataclass(frozen=True)
class Event:
	day: date
	key: str


@dataclass(frozen=True)
class Quotation(Event):
	customer: str
	project: str | None
	lines: tuple[Line, ...]
	valid_till: date
	lost_reason: str | None


@dataclass(frozen=True)
class SalesOrder(Event):
	customer: str
	project: str | None
	lines: tuple[Line, ...]
	delivery_date: date
	quotation: str | None
	po_no: str


@dataclass(frozen=True)
class WorkOrder(Event):
	sales_order: str
	item: str
	qty: int
	project: str | None


@dataclass(frozen=True)
class MaterialTransfer(Event):
	work_order: str


@dataclass(frozen=True)
class JobCards(Event):
	"""Book the work order's operations: for each one done, in BOM order, its workstation and the
	shifts it took, as (from, to) times."""

	work_order: str
	operations: tuple[tuple[str, str, tuple[tuple[datetime, datetime], ...]], ...]


@dataclass(frozen=True)
class Manufacture(Event):
	work_order: str


@dataclass(frozen=True)
class DeliveryNote(Event):
	sales_order: str
	lines: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class SalesInvoice(Event):
	"""Billed from a delivery note (`source` is its key) or, for services, from the sales order."""

	source: str
	sales_order: str
	customer: str
	project: str | None
	lines: tuple[tuple[str, float], ...]
	due: date
	paid_on: date | None
	# Net of GST, and with GST.
	net: float
	amount: float
	remarks: str = ""


@dataclass(frozen=True)
class PaymentReceived(Event):
	invoice: str
	amount: float


@dataclass(frozen=True)
class PurchaseOrder(Event):
	supplier: str
	lines: tuple[Line, ...]
	schedule_date: date
	project: str | None
	cost_centre: str
	note: str


@dataclass(frozen=True)
class PurchaseReceipt(Event):
	order: str


@dataclass(frozen=True)
class PurchaseInvoice(Event):
	"""Billed from a receipt or, for services, from the order (`source`)."""

	source: str
	order: str
	supplier: str
	bill_no: str
	due: date
	net: float
	amount: float


@dataclass(frozen=True)
class PaymentMade(Event):
	invoice: str
	amount: float


@dataclass(frozen=True)
class SiteTransfer(Event):
	project: str
	lines: tuple[tuple[str, float], ...]
	# "send" to the project's site store, or "use" there.
	kind: str


@dataclass(frozen=True)
class Timesheet(Event):
	project: str
	task: str
	activity: str
	logs: tuple[tuple[date, float], ...]
	note: str


@dataclass(frozen=True)
class PriceChange(Event):
	item: str
	supplier: str
	rate: float


@dataclass(frozen=True)
class Journal(Event):
	"""A journal against the bank: each line is (account name, cost centre, debit). The bank takes
	the balance, so expenses paid are positive lines and money put in is a negative one."""

	title: str
	reference: str
	lines: tuple[tuple[str, str | None, float], ...]
	opening: bool = False

	@property
	def bank_change(self) -> float:
		return -round(sum(amount for _, _, amount in self.lines), 2)


@dataclass(frozen=True)
class GstReturn(Event):
	"""Pay Inland Revenue the GST for a two-month period: clear what is owed and claimable at
	`period_end` against the bank. `estimate` is the plan's figure; the posting takes the ledger's."""

	period_end: date
	estimate: float


# Same-day documents are posted in this order, so goods arrive before they are used and an
# invoice exists before it is paid.
KIND_ORDER = (
	PriceChange,
	Quotation,
	SalesOrder,
	PurchaseOrder,
	PurchaseReceipt,
	PurchaseInvoice,
	WorkOrder,
	MaterialTransfer,
	JobCards,
	Manufacture,
	SiteTransfer,
	DeliveryNote,
	SalesInvoice,
	Timesheet,
	PaymentReceived,
	PaymentMade,
	Journal,
	GstReturn,
)


def sort_key(event: Event) -> tuple:
	return (event.day, KIND_ORDER.index(type(event)), event.key)


# The workshop


SHIFT = (time(7, 0), time(15, 30))


class Workshop:
	"""Books operations onto workstations one after another, in shift hours on working days.

	Each workstation does one thing at a time, as ERPNext checks for a workstation of capacity one.
	"""

	def __init__(self) -> None:
		self.free: dict[str, datetime] = {}

	def book(
		self, workstation: str, earliest: datetime, minutes: float
	) -> tuple[tuple[datetime, datetime], ...]:
		moment = max(earliest, self.free.get(workstation, earliest))
		left = round(minutes)
		logs = []
		while left > 0:
			moment = self.in_shift(moment)
			end_of_shift = datetime.combine(moment.date(), SHIFT[1])
			chunk = min(left, int((end_of_shift - moment).total_seconds() // 60))
			logs.append((moment, moment + timedelta(minutes=chunk)))
			moment += timedelta(minutes=chunk)
			left -= chunk
		self.free[workstation] = moment
		return tuple(logs)

	@staticmethod
	def in_shift(moment: datetime) -> datetime:
		if moment.time() >= SHIFT[1]:
			moment = datetime.combine(moment.date() + DAY, SHIFT[0])
		if moment.time() < SHIFT[0]:
			moment = datetime.combine(moment.date(), SHIFT[0])
		while moment.weekday() >= 5:
			moment = datetime.combine(moment.date() + DAY, SHIFT[0])
		return moment


# Stock


@dataclass(frozen=True)
class Move:
	day: date
	order: tuple
	item: str
	warehouse: str
	qty: float


def site_store(project: str) -> str | None:
	return project_data.PROJECTS_BY_NAME[project].site_store


def operating_cost(item: str) -> float:
	bom = BOMS[item]
	return sum(
		WORKSTATION_RATES[bom.workstation_for(operation)] * minutes / 60
		for operation, minutes in bom.operations
	)


def material_cost(item: str) -> float:
	return sum(qty * ITEMS[code].buying_rate for code, qty in BOMS[item].components)


def unit_cost(item: str) -> float:
	"""What one unit costs at standard buying rates: materials, plus operations for an assembly."""
	if item in BOMS:
		return material_cost(item) + operating_cost(item)
	return ITEMS[item].buying_rate or 0.0


def lot_size(item: str) -> float:
	uom = ITEMS[item].uom
	return {"Metre": 12, "Kg": 100, "Nos": 100, "Litre": 20}.get(uom, 1)


def harbour_need(item: str) -> float:
	return dict(BOMS["PF-18"].components).get(item, 0) * data.HARBOUR_FRAMES


# The least each bought stock item may fall to, and what an order fills it back up to. Everything
# a PF-18 frame needs is kept in stock for twenty of them except the three shortage items, which are
# kept low so that building the Harbour frames is short of exactly those.
SPECIAL_LEVELS = {"410UB54": (24, 168), "360UB45": (36, 228)}


def stock_levels(item: str) -> tuple[float, float]:
	if item in SPECIAL_LEVELS:
		return SPECIAL_LEVELS[item]
	lot = lot_size(item)
	reorder = stock_data.REORDER_LEVELS.get(item, (0, 0))[0]
	floor = max(reorder, harbour_need(item) * 1.05, 2 * lot)
	return floor, floor + 6 * lot


@dataclass
class Plan:
	today: date
	events: list[Event]
	# Item and warehouse: quantity on hand once everything is posted.
	stock: dict[tuple[str, str], float]
	# Project: (cost to date, percent complete).
	project_costs: dict[str, tuple[float, float]]
	invoices: list[SalesInvoice] = field(default_factory=list)
	# The bank balance after each day's documents, from the opening balance on.
	bank: list[tuple[date, float]] = field(default_factory=list)
	# Profit and loss lines over the history, as the plan estimates them.
	profit: dict[str, float] = field(default_factory=dict)
	# By month: the payroll paid, and the workshop time and timesheet labour it has to cover.
	wages: dict[tuple[int, int], float] = field(default_factory=dict)
	workshop_and_labour: dict[tuple[int, int], float] = field(default_factory=dict)

	@property
	def net_margin(self) -> float:
		return self.profit["Net profit"] / self.profit["Income"]

	@property
	def gross_margin(self) -> float:
		return self.profit["Gross profit"] / self.profit["Income"]

	def of(self, kind: type) -> list:
		return [event for event in self.events if isinstance(event, kind)]

	def overdue_invoices(self) -> list[SalesInvoice]:
		"""Unpaid invoices more than 30 days past their due date."""
		return [
			invoice
			for invoice in self.invoices
			if invoice.paid_on is None and (self.today - invoice.due).days > OVERDUE_DAYS
		]

	def store_stock(self, item: str) -> float:
		return self.stock.get((item, ITEMS[item].warehouse), 0.0)

	def harbour_shortages(self) -> set[str]:
		"""Items the store holds too little of to build the Harbour frames."""
		return {
			code
			for code, qty in BOMS["PF-18"].components
			if self.store_stock(code) < qty * data.HARBOUR_FRAMES
		}

	def open_orders_due_this_week(self) -> list[PurchaseOrder]:
		"""Stock orders not yet received that are due from today through the next seven days."""
		received = {event.order for event in self.of(PurchaseReceipt)}
		return [
			order
			for order in self.of(PurchaseOrder)
			if order.key not in received
			and any(ITEMS[line.item].is_stock_item for line in order.lines)
			and self.today <= order.schedule_date <= self.today + timedelta(days=7)
		]


class Planner:
	def __init__(self, today: date):
		self.today = today
		self.start = today - timedelta(days=HISTORY_DAYS)
		self.events: list[Event] = []
		self.moves: list[Move] = []
		self.invoices: list[SalesInvoice] = []
		self.costs: dict[str, float] = defaultdict(float)
		self.workshop = Workshop()
		self.builds: list[tuple[str, str, str | None, data.Build]] = []
		# Profit and loss, as the ledger will book it: income and cost of sales by line, and by month
		# the workshop time absorbed into stock and the labour booked on timesheets.
		self.pnl: dict[str, float] = defaultdict(float)
		self.absorbed: dict[tuple[int, int], float] = defaultdict(float)
		self.labour: dict[tuple[int, int], float] = defaultdict(float)
		# Tax on each invoice, by posting date: positive owed, negative claimable.
		self.gst: list[tuple[date, float]] = []
		self.wages: dict[tuple[int, int], float] = {}

	def day(self, days_ago: int) -> date:
		return on(self.today, days_ago)

	def add(self, event: Event) -> Event:
		self.events.append(event)
		return event

	def move(self, event: Event, item: str, warehouse: str, qty: float) -> None:
		if ITEMS[item].is_stock_item:
			self.moves.append(Move(event.day, sort_key(event), item, warehouse, qty))

	# Sales

	def sales_lines(self, lines) -> tuple[Line, ...]:
		return tuple(Line(code, qty, ITEMS[code].selling_rate) for code, qty in lines)

	def add_jobs(self) -> None:
		for job in data.JOBS:
			self.add_job(job)

	def add_job(self, job: data.Job) -> None:
		lines = self.sales_lines(job.lines)
		quotation = None
		if job.quoted is not None:
			quotation = f"Q-{job.key}"
			self.add(
				Quotation(
					self.day(job.quoted),
					quotation,
					job.customer,
					job.project,
					lines,
					self.day(job.quoted) + timedelta(days=30),
					None,
				)
			)
		order_key = f"SO-{job.key}"
		order_day = self.day(job.ordered)
		self.add(
			SalesOrder(
				order_day,
				order_key,
				job.customer,
				job.project,
				lines,
				next_workday(order_day + timedelta(weeks=job.lead_weeks)),
				quotation,
				f"{''.join(word[0] for word in job.customer.split()[:2])}-{stable_hash(job.key) % 9000 + 1000}",
			)
		)
		for number, build in enumerate(job.builds, start=1):
			self.builds.append((f"WO-{job.key}-{number}", order_key, job.project, build))
		for number, delivery in enumerate(job.deliveries, start=1):
			note = self.add(
				DeliveryNote(self.day(delivery.day), f"DN-{job.key}-{number}", order_key, delivery.lines)
			)
			for code, qty in delivery.lines:
				item = ITEMS[code]
				if not item.is_stock_item:
					continue
				source = FINISHED_GOODS if code in BOMS else item.warehouse
				self.move(note, code, source, -qty)
				if job.project:
					self.costs[job.project] += qty * unit_cost(code)
				if code in BOMS:
					self.pnl["Materials delivered"] += qty * material_cost(code)
					self.pnl["Workshop time delivered"] += qty * operating_cost(code)
				else:
					self.pnl["Materials delivered"] += qty * item.buying_rate
			self.add_invoice(
				f"SI-{job.key}-D{number}",
				note.key,
				order_key,
				job,
				delivery.day,
				delivery.lines,
				delivery.pay,
				delivery.remarks,
			)
		for number, claim in enumerate(job.claims, start=1):
			self.add_invoice(
				f"SI-{job.key}-C{number}", order_key, order_key, job, claim.day, claim.lines, claim.pay
			)

	def add_build(self, key: str, order_key: str, project: str | None, build: data.Build) -> None:
		start = self.day(build.start)
		self.add(WorkOrder(start, key, order_key, build.item, build.qty, project))
		if not build.transfer:
			return
		transfer = self.add(MaterialTransfer(start, f"{key}/transfer", key))
		for code, qty in BOMS[build.item].components:
			self.move(transfer, code, ITEMS[code].warehouse, -qty * build.qty)
			self.move(transfer, code, WIP, qty * build.qty)
		bom = BOMS[build.item]
		count = len(bom.operations) if build.finish is not None else build.ops_done
		booked = []
		earliest = datetime.combine(start, SHIFT[0])
		for operation, minutes in bom.operations[:count]:
			workstation = bom.workstation_for(operation)
			logs = self.workshop.book(workstation, earliest, minutes * build.qty)
			booked.append((operation, workstation, logs))
			# The next operation starts once this one has a unit ready.
			earliest = logs[0][0] + timedelta(minutes=minutes)
		if booked:
			last = max(log[1] for _, _, logs in booked for log in logs)
			self.add(JobCards(last.date(), f"{key}/job-cards", key, tuple(booked)))
			if build.finish is not None and last.date() > self.day(build.finish):
				raise PlanError(f"{key}'s operations run to {last}, after it is due to finish")
			if last.date() >= self.today:
				raise PlanError(f"{key}'s operations run to {last}, which is not in the past")
		if build.finish is None:
			return
		made = self.add(Manufacture(self.day(build.finish), f"{key}/manufacture", key))
		self.absorbed[month_of(made.day)] += build.qty * operating_cost(build.item)
		for code, qty in BOMS[build.item].components:
			self.move(made, code, WIP, -qty * build.qty)
		self.move(made, build.item, FINISHED_GOODS, build.qty)

	def add_invoice(self, key, source, order_key, job, days_ago, lines, pay, remarks="") -> None:
		day = self.day(days_ago)
		due = due_date(day, CUSTOMERS[job.customer].payment_terms)
		paid_on = None
		if pay is not None:
			if pay > LATEST_PAYMENT:
				raise PlanError(f"{key} is paid {pay} days late; the most is {LATEST_PAYMENT}")
			paid_on = next_workday(max(due + timedelta(days=pay), day))
			if paid_on > self.today:
				paid_on = None
		net = money(sum(qty * ITEMS[code].selling_rate for code, qty in lines))
		amount = money(net * (1 + GST_RATE))
		invoice = SalesInvoice(
			day,
			key,
			source,
			order_key,
			job.customer,
			job.project,
			tuple(lines),
			due,
			paid_on,
			net,
			amount,
			remarks,
		)
		self.add(invoice)
		self.invoices.append(invoice)
		self.pnl["Income"] += net
		self.gst.append((day, amount - net))
		if paid_on:
			self.add(PaymentReceived(paid_on, f"PE-{key}", key, amount))

	def add_quotes(self) -> None:
		for quote in data.QUOTES:
			day = self.day(quote.day)
			self.add(
				Quotation(
					day,
					quote.key,
					quote.customer,
					None,
					self.sales_lines(quote.lines),
					day + timedelta(days=quote.valid_days),
					quote.lost_reason,
				)
			)

	# Projects

	def add_site_moves(self) -> None:
		for move in project_data.SITE_MOVES:
			event = self.add(
				SiteTransfer(
					self.day(move.day),
					f"SITE-{move.project}-{move.day}-{move.kind}",
					move.project,
					move.lines,
					move.kind,
				)
			)
			store = site_store(move.project)
			if move.kind == "send" and not store:
				raise PlanError(f"{move.project} has no site store to send to")
			for code, qty in move.lines:
				store = site_store(move.project) or ITEMS[code].warehouse
				if move.kind == "send":
					self.move(event, code, ITEMS[code].warehouse, -qty)
					self.move(event, code, store, qty)
				else:
					self.move(event, code, store, -qty)
					self.costs[move.project] += qty * self.rate_on(code, event.day)
					self.pnl["Materials used on site"] += qty * self.rate_on(code, event.day)

	def rate_on(self, item: str, day: date) -> float:
		if item == data.M20:
			changed = next(p for p in data.PURCHASES if p.key == "P-M20-2")
			return data.M20_NEW_RATE if day >= self.day(changed.received) else data.M20_OLD_RATE
		return ITEMS[item].buying_rate

	def add_labour(self) -> None:
		rates = {activity.name: activity.costing_rate for activity in project_data.ACTIVITY_TYPES}
		for labour in project_data.LABOUR:
			weeks: dict[tuple[int, int], list[tuple[date, float]]] = defaultdict(list)
			day = self.today - timedelta(days=labour.start)
			last = min(self.today - timedelta(days=labour.end), self.today - DAY)
			while day <= last:
				if day.weekday() < 5:
					hours = labour.crews * day_hours(f"{labour.project}/{labour.task}", day)
					weeks[day.isocalendar()[:2]].append((day, hours))
				day += DAY
			for (year, week), logs in sorted(weeks.items()):
				week_end = logs[-1][0]
				self.add(
					Timesheet(
						week_end,
						f"TS-{labour.project}-{labour.task}-{labour.start}-{year}-{week:02d}",
						labour.project,
						labour.task,
						labour.activity,
						tuple(logs),
						f"{labour.activity}, {labour.project}: week ending {week_end:%d %B %Y}",
					)
				)
				self.costs[labour.project] += sum(hours for _, hours in logs) * rates[labour.activity]
				for log_day, hours in logs:
					self.labour[month_of(log_day)] += hours * rates[labour.activity]

	# Purchases

	def add_purchases(self) -> None:
		# Due over the next three working days, so "this week" holds them whatever day the seed runs.
		upcoming = workdays_after(self.today, 3)
		open_orders = [purchase for purchase in data.PURCHASES if purchase.due_this_week]
		for purchase in data.PURCHASES:
			ordered = self.day(purchase.ordered)
			# A service is received (signed off) when it is billed, so its order closes.
			received = purchase.received if purchase.received is not None else purchase.invoiced
			if purchase.due_this_week:
				schedule = upcoming[open_orders.index(purchase) % len(upcoming)]
				ordered = min(ordered, schedule)
			elif received is not None:
				schedule = self.day(received)
			else:
				schedule = ordered
			lines = tuple(
				Line(code, qty, rate if rate is not None else SUPPLIER_RATES[(code, purchase.supplier)])
				for code, qty, rate in purchase.lines
			)
			self.add(
				PurchaseOrder(
					ordered,
					purchase.key,
					purchase.supplier,
					lines,
					schedule,
					purchase.project,
					purchase.cost_centre,
					purchase.note,
				)
			)
			if purchase.key == "P-M20-2":
				self.add(PriceChange(ordered, "PRICE-M20", data.M20, data.M20_SUPPLIER, data.M20_NEW_RATE))
			source = purchase.key
			if received is not None:
				receipt = self.add(PurchaseReceipt(self.day(received), f"PR-{purchase.key}", purchase.key))
				for line in lines:
					self.move(receipt, line.item, ITEMS[line.item].warehouse, line.qty)
				source = receipt.key
			if purchase.invoiced is not None:
				invoice_day = max(self.day(purchase.invoiced), self.day(received))
				self.add_purchase_invoice(purchase.key, source, purchase.supplier, invoice_day, lines)
				if purchase.project and not any(ITEMS[line.item].is_stock_item for line in lines):
					self.costs[purchase.project] += sum(line.qty * line.rate for line in lines)

	def add_purchase_invoice(
		self, order_key: str, source: str, supplier: str, day: date, lines: tuple[Line, ...]
	) -> None:
		due = due_date(day, SUPPLIERS[supplier].payment_terms)
		key = f"PI-{order_key}"
		bill_no = f"{supplier.split()[0][:4].upper()}-{stable_hash(order_key) % 90000 + 10000}"
		net = money(sum(line.qty * line.rate for line in lines))
		amount = money(net * (1 + GST_RATE))
		self.add(PurchaseInvoice(day, key, source, order_key, supplier, bill_no, due, net, amount))
		self.gst.append((day, -(amount - net)))
		self.pnl["Services bought"] += money(
			sum(line.qty * line.rate for line in lines if not ITEMS[line.item].is_stock_item)
		)
		paid_on = next_workday(due)
		if paid_on <= self.today:
			self.add(PaymentMade(paid_on, f"PAY-{order_key}", key, amount))

	def replenish(self) -> None:
		"""Buy every bought stock item just before the store would fall below its floor."""
		opening = self.opening_stock()
		by_item: dict[str, list[Move]] = defaultdict(list)
		for move in self.moves:
			if move.warehouse == ITEMS[move.item].warehouse:
				by_item[move.item].append(move)
		receipts: dict[tuple[str, date, date], list[tuple[str, float]]] = defaultdict(list)
		for code, moves in sorted(by_item.items()):
			item = ITEMS[code]
			if not item.is_purchase_item or code in data.HAND_BOUGHT or code not in MAIN_SUPPLIER:
				continue
			floor, top = stock_levels(code)
			stock = opening.get((code, item.warehouse), 0.0)
			for move in sorted(moves, key=lambda move: move.order):
				after = stock + move.qty
				if move.qty < 0 and after < floor:
					lot = lot_size(code)
					qty = math.ceil((top - after) / lot) * lot
					receive = self.receipt_day(move.day, item.lead_time_days)
					# Buyers order up to three working days before the lead time strictly needs.
					spare = stable_hash(f"{MAIN_SUPPLIER[code]}/{receive.isoformat()}") % 4
					lead = math.ceil(item.lead_time_days * 5 / 7) + spare
					ordered = max(workdays_before(receive, lead), next_workday(self.start))
					receipts[(MAIN_SUPPLIER[code], ordered, receive)].append((code, qty))
					after += qty
				stock = after
		for number, ((supplier, ordered, receive), lines) in enumerate(sorted(receipts.items()), start=1):
			key = f"P-{number:03d}"
			order_lines = tuple(Line(code, qty, SUPPLIER_RATES[(code, supplier)]) for code, qty in lines)
			self.add(PurchaseOrder(ordered, key, supplier, order_lines, receive, None, "Fabrication", ""))
			receipt = self.add(PurchaseReceipt(receive, f"PR-{key}", key))
			for line in order_lines:
				self.move(receipt, line.item, ITEMS[line.item].warehouse, line.qty)
			# The supplier's bill arrives two to four working days after the goods.
			billed = workdays_after(receive, 2 + stable_hash(key) % 3)[-1]
			if billed <= self.today:
				self.add_purchase_invoice(key, receipt.key, supplier, billed, order_lines)

	def receipt_day(self, needed: date, lead: int) -> date:
		"""The working day before the stock is needed, or the day itself if that is too early."""
		day = needed - DAY
		while day.weekday() >= 5:
			day -= DAY
		earliest = next_workday(self.start + timedelta(days=lead))
		if day < earliest:
			day = needed
		return day

	def opening_stock(self) -> dict[tuple[str, str], float]:
		opening = {
			(code, ITEMS[code].warehouse): float(qty) for code, qty in stock_data.OPENING_STOCK.items()
		}
		for code, qty in stock_data.OPENING_STOCK_ON_FLOOR.items():
			opening[(code, stock_data.FLOOR_WAREHOUSE)] = float(qty)
		return opening

	def simulate(self) -> dict[tuple[str, str], float]:
		stock = defaultdict(float, self.opening_stock())
		for move in sorted(self.moves, key=lambda move: move.order):
			stock[(move.item, move.warehouse)] += move.qty
			if stock[(move.item, move.warehouse)] < -1e-9:
				raise PlanError(
					f"{move.item} in {move.warehouse} goes to {stock[(move.item, move.warehouse)]:g} on {move.day}"
				)
		return {key: round(qty, 3) for key, qty in stock.items() if abs(qty) > 1e-9}

	# Running costs, tax and the bank

	def add_running_costs(self) -> None:
		"""Pay each month's wages and overheads at its last working day, and the current month's to
		date on the last working day so far."""
		month = month_of(self.start)
		while month <= month_of(self.today):
			first = date(month[0], month[1], 1)
			last = first.replace(day=calendar.monthrange(*month)[1])
			period_start, period_end = max(first, self.start), min(last, self.today)
			posted = last_workday_on_or_before(period_end)
			if posted >= period_start:
				share = workdays_between(period_start, period_end) / workdays_between(first, last)
				self.add_month(month, posted, share, complete=period_end == last)
			month = month_of(last + DAY)

	def add_month(self, month: tuple[int, int], posted: date, share: float, *, complete: bool) -> None:
		required = (self.absorbed[month] + self.labour[month]) * ledger_data.WAGE_COVER
		wages = math.ceil(max(ledger_data.BASE_MONTHLY_WAGES * share, required) / 100) * 100
		period = f"{posted:%B %Y}" if complete else f"to {posted:%d %B %Y}"
		lines = [
			(ledger_data.WAGES_ACCOUNT, centre, money(wages * part))
			for centre, part in ledger_data.WAGE_SPLIT
		]
		lines += [
			(account, centre, money(wages * part)) for account, centre, part in ledger_data.PAYROLL_COSTS
		]
		key = f"{month[0]}-{month[1]:02d}"
		self.add(
			Journal(
				posted, f"JE-WAGES-{key}", f"Wages and salaries, {period}", f"PAYROLL-{key}", tuple(lines)
			)
		)
		self.pnl["Wages and payroll costs"] += sum(amount for _, _, amount in lines)
		self.wages[month] = wages
		overheads = tuple(
			(account, centre, money(amount * share)) for account, centre, amount in ledger_data.OVERHEADS
		)
		self.add(
			Journal(posted, f"JE-OVERHEADS-{key}", f"Overheads, {period}", f"OVERHEADS-{key}", overheads)
		)
		self.pnl["Overheads"] += sum(amount for _, _, amount in overheads)

	def add_gst_returns(self) -> None:
		ends = []
		for year in (self.start.year - 1, self.start.year, self.today.year):
			for month in ledger_data.GST_PERIOD_END_MONTHS:
				end = date(year, month, calendar.monthrange(year, month)[1])
				if end >= self.start and end not in ends:
					ends.append(end)
		cleared = self.start - DAY
		for end in sorted(ends):
			paid = gst_payment_day(end)
			if paid > self.today:
				break
			estimate = money(sum(amount for day, amount in self.gst if cleared < day <= end))
			self.add(GstReturn(paid, f"GST-{end:%Y-%m}", end, estimate))
			cleared = end

	def bank_series(self, events: list[Event]) -> list[tuple[date, float]]:
		balance = 0.0
		series: list[tuple[date, float]] = []
		for event in events:
			balance += bank_change(event)
			if series and series[-1][0] == event.day:
				series[-1] = (event.day, round(balance, 2))
			else:
				series.append((event.day, round(balance, 2)))
		return series

	def add_opening_bank(self) -> None:
		"""Open the bank with enough that it never goes overdrawn, against opening balances."""
		low = min((balance for _, balance in self.bank_series(sorted(self.events, key=sort_key))), default=0)
		opening = max(
			ledger_data.MINIMUM_OPENING_BANK,
			math.ceil((ledger_data.BANK_CUSHION - low) / 10000) * 10000,
		)
		self.add(
			Journal(
				self.start - DAY,
				"JE-OPENING-BANK",
				"Opening bank balance",
				"OPENING",
				((company_data.OPENING_ACCOUNT, None, -opening),),
				opening=True,
			)
		)

	def profit_and_loss(self) -> dict[str, float]:
		lines = dict(self.pnl)
		cost_of_sales = sum(
			lines.get(name, 0.0)
			for name in (
				"Materials delivered",
				"Workshop time delivered",
				"Materials used on site",
				"Services bought",
			)
		)
		absorbed = sum(self.absorbed.values())
		lines["Workshop time absorbed into stock"] = -absorbed
		lines["Cost of sales"] = cost_of_sales
		lines["Gross profit"] = lines["Income"] - cost_of_sales
		expenses = lines["Wages and payroll costs"] + lines["Overheads"] - absorbed
		lines["Net profit"] = lines["Gross profit"] - expenses
		return {name: round(amount, 2) for name, amount in lines.items()}

	def project_costs(self) -> dict[str, tuple[float, float]]:
		result = {}
		for project in project_data.PROJECTS:
			percent = percent_complete(project)
			result[project.name] = (round(self.costs[project.name], 2), percent)
		return result


def bank_change(event: Event) -> float:
	"""How much a document moves the bank balance."""
	if isinstance(event, PaymentReceived):
		return event.amount
	if isinstance(event, PaymentMade):
		return -event.amount
	if isinstance(event, Journal):
		return event.bank_change
	if isinstance(event, GstReturn):
		return -event.estimate
	return 0.0


def percent_complete(project: project_data.Project) -> float:
	"""Percent complete by task weight, as ERPNext's Task Weight method works it out."""
	total = sum(task.weight for task in project.tasks)
	return round(sum(task.weight * task.done * 100 for task in project.tasks) / total, 2)


def build_plan(today: date) -> Plan:
	planner = Planner(today)
	planner.add_jobs()
	for key, order_key, project, build in sorted(planner.builds, key=lambda entry: -entry[3].start):
		planner.add_build(key, order_key, project, build)
	planner.add_quotes()
	planner.add_site_moves()
	planner.add_labour()
	planner.add_purchases()
	planner.replenish()
	stock = planner.simulate()
	planner.add_running_costs()
	planner.add_gst_returns()
	planner.add_opening_bank()
	events = sorted(planner.events, key=sort_key)
	# Only the opening balance may come before the history, on the day opening stock is posted.
	if events and events[0].day < planner.start - DAY:
		raise PlanError(f"{events[0].key} is dated {events[0].day}, before the history starts")
	if events and events[-1].day > today:
		late = [event.key for event in events if event.day > today]
		raise PlanError(f"documents dated after today: {late[:5]}")
	return Plan(
		today,
		events,
		stock,
		planner.project_costs(),
		planner.invoices,
		bank=planner.bank_series(events),
		profit=planner.profit_and_loss(),
		wages=dict(planner.wages),
		workshop_and_labour={
			month: planner.absorbed[month] + planner.labour[month] for month in planner.wages
		},
	)
