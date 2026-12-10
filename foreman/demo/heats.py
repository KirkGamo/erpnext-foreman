"""Which heat of steel each seeded stock movement carries. No Frappe imports.

`plan_heats(plan)` walks the documents `foreman.demo.plan` lays out and gives every tracked section
(`foreman.demo.data.heats.TRACKED`) its heats: one heat for each opening stock row and for each
purchase receipt line. Transfers to the workshop take the oldest heat in the yard first, as
ERPNext's own FIFO picking would; a manufacture entry consumes exactly the heats transferred for its
own work order, so the trace from heat to work order is exact. A tracked section moved any other way
(delivered as it is, sent to a site) is refused, because nothing here would pick its heats.

The quantities never change: the heats split each movement the plan already has, and the heat
balances must add up to the plan's own stock, which `plan_heats` checks.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from foreman.demo import plan as P
from foreman.demo.data import heats as data
from foreman.demo.data import stock as stock_data
from foreman.demo.helpers import HISTORY_DAYS, days_ago

PLACES = 3
# Opening heats were cast at least this long before the opening stock count.
OPENING_AGE_DAYS = 45


def _q(value: float) -> float:
	return round(value, PLACES)


@dataclass(frozen=True)
class Heat:
	heat: str
	item: str
	mill: str
	certificate: str
	grade: str
	cast_on: date
	qty: float
	# Where it was first stocked, without the company suffix.
	warehouse: str
	supplier: str
	# The purchase receipt's event key; None for opening stock.
	receipt: str | None
	received_on: date


@dataclass
class HeatPlan:
	heats: dict[str, Heat] = field(default_factory=dict)
	# (event key, item code): the heats that document moves, oldest first, with quantities.
	picks: dict[tuple[str, str], tuple[tuple[str, float], ...]] = field(default_factory=dict)
	# (heat, warehouse): quantity left once everything is posted.
	stock: dict[tuple[str, str], float] = field(default_factory=dict)
	# Heat: work order key: quantity consumed making it.
	used: dict[str, dict[str, float]] = field(default_factory=dict)
	# Work order key: the work order event, for its project and item.
	work_orders: dict[str, P.WorkOrder] = field(default_factory=dict)

	def heats_of(self, item: str) -> list[Heat]:
		return [heat for heat in self.heats.values() if heat.item == item]

	def opening(self, item: str, warehouse: str) -> Heat:
		return next(
			heat
			for heat in self.heats.values()
			if heat.item == item and heat.receipt is None and heat.warehouse == warehouse
		)

	def on_hand(self, heat: str) -> dict[str, float]:
		return {warehouse: qty for (name, warehouse), qty in self.stock.items() if name == heat}

	def used_by_project(self, heat: str) -> dict[str | None, float]:
		"""What a heat went into, by project title (None for work orders without one)."""
		totals: dict[str | None, float] = defaultdict(float)
		for key, qty in self.used.get(heat, {}).items():
			totals[self.work_orders[key].project] += qty
		return {project: _q(qty) for project, qty in totals.items()}


class _Planner:
	def __init__(self, plan: P.Plan) -> None:
		self.plan = plan
		self.result = HeatPlan()
		self.order: list[str] = []
		self.numbers: dict[str, int] = defaultdict(int)
		self.stock: dict[tuple[str, str], float] = defaultdict(float)
		self.in_wip: dict[str, dict[str, list[tuple[str, float]]]] = defaultdict(dict)
		self.orders = {event.key: event for event in plan.of(P.PurchaseOrder)}
		self.result.work_orders = {event.key: event for event in plan.of(P.WorkOrder)}

	def new_heat(self, item: str, qty: float, warehouse: str, supplier: str, receipt: P.Event | None) -> str:
		mill = data.MILL_FOR[item]
		number = self.numbers[mill.code]
		self.numbers[mill.code] += 1
		received = receipt.day if receipt else days_ago(self.plan.today, HISTORY_DAYS + 1)
		age = data.CAST_TO_ARRIVAL_DAYS if receipt else OPENING_AGE_DAYS + 9 * number
		heat = Heat(
			heat=f"{mill.code}{mill.first_heat + mill.step * number}",
			item=item,
			mill=mill.name,
			certificate=f"{mill.code}-MTC-{mill.first_certificate + number}",
			grade=data.GRADE,
			cast_on=received - timedelta(days=age),
			qty=_q(qty),
			warehouse=warehouse,
			supplier=supplier,
			receipt=receipt.key if receipt else None,
			received_on=received,
		)
		self.result.heats[heat.heat] = heat
		self.order.append(heat.heat)
		self.stock[(heat.heat, warehouse)] += heat.qty
		return heat.heat

	def take(self, item: str, warehouse: str, qty: float, label: str) -> tuple[tuple[str, float], ...]:
		"""The oldest heats of `item` in `warehouse` that cover `qty`."""
		left = _q(qty)
		taken = []
		for heat in self.order:
			if left <= 0:
				break
			if self.result.heats[heat].item != item:
				continue
			have = _q(self.stock[(heat, warehouse)])
			if have <= 0:
				continue
			amount = min(have, left)
			taken.append((heat, amount))
			self.stock[(heat, warehouse)] = _q(have - amount)
			left = _q(left - amount)
		if left > 0:
			raise P.PlanError(f"{label}: {item} in {warehouse} has no heat left for {left:g}")
		return tuple(taken)

	def open_stock(self) -> None:
		for item in data.TRACKED:
			supplier = P.MAIN_SUPPLIER[item]
			if qty := stock_data.OPENING_STOCK.get(item):
				self.new_heat(item, qty, P.ITEMS[item].warehouse, supplier, None)
			if qty := stock_data.OPENING_STOCK_ON_FLOOR.get(item):
				self.new_heat(item, qty, stock_data.FLOOR_WAREHOUSE, supplier, None)

	def receive(self, event: P.PurchaseReceipt) -> None:
		order = self.orders[event.order]
		for line in order.lines:
			if line.item not in data.TRACKED:
				continue
			if (event.key, line.item) in self.result.picks:
				raise P.PlanError(f"{event.key} receives {line.item} on two lines; give each its heat")
			heat = self.new_heat(line.item, line.qty, P.ITEMS[line.item].warehouse, order.supplier, event)
			self.result.picks[(event.key, line.item)] = ((heat, _q(line.qty)),)

	def transfer(self, event: P.MaterialTransfer) -> None:
		work_order = self.result.work_orders[event.work_order]
		for item, per_unit in P.BOMS[work_order.item].components:
			if item not in data.TRACKED:
				continue
			taken = self.take(item, P.ITEMS[item].warehouse, per_unit * work_order.qty, event.key)
			for heat, qty in taken:
				self.stock[(heat, P.WIP)] += qty
			self.in_wip[work_order.key][item] = list(taken)
			self.result.picks[(event.key, item)] = taken

	def manufacture(self, event: P.Manufacture) -> None:
		work_order = self.result.work_orders[event.work_order]
		for item, per_unit in P.BOMS[work_order.item].components:
			if item not in data.TRACKED:
				continue
			taken = self.in_wip[work_order.key].pop(item, None)
			if taken is None:
				raise P.PlanError(f"{event.key} consumes {item} that was never transferred to the workshop")
			if abs(sum(qty for _heat, qty in taken) - per_unit * work_order.qty) > 10**-PLACES:
				raise P.PlanError(f"{event.key} consumes a different quantity of {item} than was transferred")
			for heat, qty in taken:
				self.stock[(heat, P.WIP)] = _q(self.stock[(heat, P.WIP)] - qty)
				uses = self.result.used.setdefault(heat, {})
				uses[work_order.key] = _q(uses.get(work_order.key, 0.0) + qty)
			self.result.picks[(event.key, item)] = tuple(taken)

	def refuse_untracked_moves(self, event: P.Event) -> None:
		lines = getattr(event, "lines", ())
		moved = [line[0] for line in lines if line[0] in data.TRACKED]
		if moved:
			raise P.PlanError(
				f"{event.key} moves {', '.join(moved)}, which is tracked by heat; only receipts, transfers "
				"to the workshop and manufacture pick heats"
			)

	def run(self) -> HeatPlan:
		self.open_stock()
		for event in self.plan.events:
			match event:
				case P.PurchaseReceipt():
					self.receive(event)
				case P.MaterialTransfer():
					self.transfer(event)
				case P.Manufacture():
					self.manufacture(event)
				case P.DeliveryNote() | P.SiteTransfer():
					self.refuse_untracked_moves(event)
		self.result.stock = {key: _q(qty) for key, qty in self.stock.items() if _q(qty) > 0}
		self.check_balances()
		return self.result

	def check_balances(self) -> None:
		"""The heats in each warehouse add up to what the plan says is there."""
		totals: dict[tuple[str, str], float] = defaultdict(float)
		for (heat, warehouse), qty in self.result.stock.items():
			totals[(self.result.heats[heat].item, warehouse)] += qty
		for item in data.TRACKED:
			expected = {key: qty for key, qty in self.plan.stock.items() if key[0] == item}
			found = {key: _q(qty) for key, qty in totals.items() if key[0] == item}
			if expected != found:
				raise P.PlanError(f"the heats of {item} hold {found}, but the plan's stock is {expected}")


def plan_heats(plan: P.Plan) -> HeatPlan:
	return _Planner(plan).run()
