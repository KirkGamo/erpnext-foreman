"""Six months of trading: sales jobs, quotations and the purchases that are planned by hand.

Days count back from the day of the seed, as in `projects`. Stock purchases for the steel, plate,
fasteners and paint the jobs use are worked out by `foreman.demo.plan`, which buys from the main
supplier just in time; only the purchases that tell part of the story are listed here.

Each invoice says when it is paid as days after its due date (`pay`), at most 30, so whichever day
the seed runs, an invoice that falls more than 30 days overdue has been paid. `pay=None` marks the
three invoices that are never paid: the overdue receivables the demo asks about. They are dated far
enough back to be more than 30 days overdue under their customer's payment terms on any day.
"""

from dataclasses import dataclass

from foreman.demo.data.projects import COASTAL, HARBOUR, LIBRARY, PETONE, TE_RAPA

Lines = tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class Build:
	"""A work order. `finish=None` leaves it unfinished: in process when `transfer` is set, with
	`ops_done` of its operations booked, or not started at all when `transfer` is False."""

	item: str
	qty: int
	start: int
	finish: int | None
	transfer: bool = True
	ops_done: int = 0


@dataclass(frozen=True)
class Delivery:
	day: int
	lines: Lines
	pay: int | None = 0
	# Shown on the invoice, for example why the customer is holding payment.
	remarks: str = ""


@dataclass(frozen=True)
class Claim:
	"""An invoice for services straight from the sales order: erection hours, crane hire, detailing."""

	day: int
	lines: Lines
	pay: int | None = 0


@dataclass(frozen=True)
class Job:
	key: str
	customer: str
	ordered: int
	lines: Lines
	project: str | None = None
	quoted: int | None = None
	builds: tuple[Build, ...] = ()
	deliveries: tuple[Delivery, ...] = ()
	claims: tuple[Claim, ...] = ()
	# Weeks from order to the promised delivery date.
	lead_weeks: int = 4


JOBS = (
	Job(
		"TE-RAPA",
		"Kowhai Construction Ltd",
		172,
		(("PF-18", 10), ("SVC-DELIVERY", 4), ("SVC-ERECTION", 300), ("SVC-CRANE-25T", 32)),
		project=TE_RAPA,
		quoted=181,
		builds=(Build("PF-18", 5, 165, 152), Build("PF-18", 5, 150, 139)),
		deliveries=(
			Delivery(148, (("PF-18", 5), ("SVC-DELIVERY", 2)), pay=2),
			Delivery(137, (("PF-18", 5), ("SVC-DELIVERY", 2)), pay=0),
		),
		claims=(
			Claim(118, (("SVC-ERECTION", 120),), pay=5),
			Claim(88, (("SVC-ERECTION", 80), ("SVC-CRANE-25T", 32)), pay=0),
		),
		lead_weeks=5,
	),
	Job(
		"COASTAL-DC",
		"Coastal Developments Ltd",
		147,
		(("PF-24", 12), ("ST-4200", 2), ("SVC-DELIVERY", 7), ("SVC-ERECTION", 420), ("SVC-CRANE-55T", 40)),
		project=COASTAL,
		quoted=157,
		builds=(
			Build("PF-24", 6, 138, 121),
			Build("PF-24", 6, 119, 100),
			Build("ST-4200", 2, 106, 97),
		),
		deliveries=(
			Delivery(116, (("PF-24", 6), ("SVC-DELIVERY", 3)), pay=12),
			Delivery(
				94,
				(("PF-24", 6), ("ST-4200", 2), ("SVC-DELIVERY", 4)),
				pay=None,
				remarks="Coastal are holding payment until the stair unit defects (balustrade welds) are "
				"signed off on site. The rework is on the erection punch list.",
			),
		),
		claims=(
			Claim(62, (("SVC-ERECTION", 240), ("SVC-CRANE-55T", 24)), pay=8),
			Claim(27, (("SVC-ERECTION", 150), ("SVC-CRANE-55T", 16)), pay=6),
		),
		lead_weeks=6,
	),
	Job(
		"HARBOUR",
		"Harbourview Properties Ltd",
		105,
		(
			("PF-18", 26),
			("SVC-DETAILING", 110),
			("SVC-DELIVERY", 9),
			("SVC-ERECTION", 480),
			("SVC-CRANE-55T", 48),
		),
		project=HARBOUR,
		quoted=114,
		builds=(Build("PF-18", 6, 85, 70), Build("PF-18", 20, 14, None, transfer=False)),
		deliveries=(Delivery(66, (("PF-18", 6), ("SVC-DELIVERY", 2)), pay=3),),
		claims=(Claim(84, (("SVC-DETAILING", 110),), pay=0),),
		lead_weeks=8,
	),
	Job(
		"LIBRARY",
		"Pohutukawa District Council",
		63,
		(("MB-6000", 10), ("ST-3000", 2), ("SVC-DELIVERY", 2), ("SVC-ERECTION", 96)),
		project=LIBRARY,
		quoted=71,
		builds=(Build("MB-6000", 10, 52, 40), Build("ST-3000", 2, 12, None, ops_done=2)),
		deliveries=(Delivery(33, (("MB-6000", 10), ("SVC-DELIVERY", 1)), pay=2),),
		lead_weeks=5,
	),
	Job(
		"PETONE",
		"Summit Build Group Ltd",
		6,
		(("PF-12", 8), ("TR-15", 6), ("SVC-DETAILING", 60), ("SVC-DELIVERY", 3), ("SVC-ERECTION", 200)),
		project=PETONE,
		quoted=15,
		lead_weeks=9,
	),
	# Supply and small fabrication jobs for the rest of the customers.
	Job(
		"S01",
		"Northbank Industrial Ltd",
		178,
		(("200UB25", 36), ("SHS-100x100x6", 24)),
		deliveries=(Delivery(174, (("200UB25", 36), ("SHS-100x100x6", 24)), pay=4),),
		lead_weeks=1,
	),
	Job(
		"S02",
		"Ridgeline Commercial Ltd",
		171,
		(("PF-12", 4), ("SVC-DELIVERY", 1)),
		quoted=176,
		builds=(Build("PF-12", 4, 163, 154),),
		deliveries=(Delivery(151, (("PF-12", 4), ("SVC-DELIVERY", 1)), pay=0),),
	),
	Job(
		"S03",
		"Pukeko Construction Ltd",
		160,
		(("TR-12", 6), ("SVC-DELIVERY", 1)),
		quoted=167,
		builds=(Build("TR-12", 6, 152, 144),),
		deliveries=(Delivery(142, (("TR-12", 6), ("SVC-DELIVERY", 1)), pay=6),),
	),
	Job(
		"S04",
		"Kowhai Construction Ltd",
		155,
		(("Z200-15", 240), ("C150-15", 180)),
		deliveries=(Delivery(152, (("Z200-15", 240), ("C150-15", 180)), pay=0),),
		lead_weeks=1,
	),
	Job(
		"S05",
		"Summit Build Group Ltd",
		140,
		(("ST-3000", 1), ("SVC-DELIVERY", 1)),
		builds=(Build("ST-3000", 1, 132, 126),),
		deliveries=(Delivery(124, (("ST-3000", 1), ("SVC-DELIVERY", 1)), pay=3),),
	),
	Job(
		"S06",
		"Northbank Industrial Ltd",
		129,
		(("MB-6000", 4), ("SVC-DELIVERY", 1)),
		quoted=133,
		builds=(Build("MB-6000", 4, 122, 114),),
		deliveries=(Delivery(112, (("MB-6000", 4), ("SVC-DELIVERY", 1)), pay=0),),
	),
	Job(
		"S07",
		"Pukeko Construction Ltd",
		125,
		(("TR-12", 6), ("SVC-DELIVERY", 1)),
		builds=(Build("TR-12", 6, 121, 108),),
		deliveries=(Delivery(106, (("TR-12", 6), ("SVC-DELIVERY", 1)), pay=None),),
	),
	Job(
		"S08",
		"Ridgeline Commercial Ltd",
		100,
		(("RHS-150x100x6", 48), ("PL-12", 400)),
		deliveries=(Delivery(97, (("RHS-150x100x6", 48), ("PL-12", 400)), pay=2),),
		lead_weeks=1,
	),
	Job(
		"S09",
		"Coastal Developments Ltd",
		92,
		(("ST-3000", 1), ("SVC-DELIVERY", 1)),
		quoted=96,
		builds=(Build("ST-3000", 1, 86, 80),),
		deliveries=(Delivery(78, (("ST-3000", 1), ("SVC-DELIVERY", 1)), pay=10),),
	),
	Job(
		"S10",
		"Northbank Industrial Ltd",
		97,
		(("ST-4200", 1), ("200UC46", 24), ("SVC-DELIVERY", 1)),
		builds=(Build("ST-4200", 1, 94, 90),),
		deliveries=(Delivery(88, (("ST-4200", 1), ("200UC46", 24), ("SVC-DELIVERY", 1)), pay=None),),
		lead_weeks=2,
	),
	Job(
		"S11",
		"Kowhai Construction Ltd",
		75,
		(("PF-12", 3), ("SVC-DELIVERY", 1)),
		builds=(Build("PF-12", 3, 70, 61),),
		deliveries=(Delivery(58, (("PF-12", 3), ("SVC-DELIVERY", 1)), pay=0),),
	),
	Job(
		"S12",
		"Harbourview Properties Ltd",
		72,
		(("250UC73", 24), ("PL-20", 300)),
		deliveries=(Delivery(70, (("250UC73", 24), ("PL-20", 300)), pay=-2),),
		lead_weeks=1,
	),
	Job(
		"S13",
		"Summit Build Group Ltd",
		58,
		(("TR-15", 4), ("SVC-DELIVERY", 1)),
		quoted=65,
		builds=(Build("TR-15", 4, 52, 45),),
		deliveries=(Delivery(42, (("TR-15", 4), ("SVC-DELIVERY", 1)), pay=4),),
	),
	Job(
		"S14",
		"Pukeko Construction Ltd",
		46,
		(("Z250-18", 180), ("C200-15", 120)),
		deliveries=(Delivery(44, (("Z250-18", 180), ("C200-15", 120)), pay=0),),
		lead_weeks=1,
	),
	Job(
		"S15",
		"Ridgeline Commercial Ltd",
		36,
		(("MB-6000", 6), ("SVC-DELIVERY", 1)),
		quoted=41,
		builds=(Build("MB-6000", 6, 31, 23),),
		deliveries=(Delivery(20, (("MB-6000", 6), ("SVC-DELIVERY", 1)), pay=0),),
	),
	Job(
		"S16",
		"Northbank Industrial Ltd",
		24,
		(("SHS-75x75x5", 36), ("150PFC", 24)),
		deliveries=(Delivery(21, (("SHS-75x75x5", 36), ("150PFC", 24)), pay=0),),
		lead_weeks=1,
	),
	Job(
		"S17",
		"Coastal Developments Ltd",
		16,
		(("TR-12", 4), ("SVC-DELIVERY", 1)),
		quoted=19,
		builds=(Build("TR-12", 4, 12, 5),),
		deliveries=(Delivery(3, (("TR-12", 4), ("SVC-DELIVERY", 1)), pay=0),),
		lead_weeks=2,
	),
	Job(
		"S18",
		"Kowhai Construction Ltd",
		11,
		(("200UB25", 24), ("PL-16", 200)),
		deliveries=(Delivery(8, (("200UB25", 24), ("PL-16", 200)), pay=0),),
		lead_weeks=1,
	),
	Job(
		"S19",
		"Pohutukawa District Council",
		40,
		(("PL-10", 300), ("SHS-75x75x5", 24)),
		deliveries=(Delivery(38, (("PL-10", 300), ("SHS-75x75x5", 24)), pay=0),),
		lead_weeks=1,
	),
	Job(
		"S20",
		"Summit Build Group Ltd",
		4,
		(("200UB25", 48), ("SHS-100x100x6", 36)),
		lead_weeks=2,
	),
)


@dataclass(frozen=True)
class Quote:
	"""A quotation that did not become an order: lost (with a reason) or still open."""

	key: str
	customer: str
	day: int
	lines: Lines
	lost_reason: str | None = None
	valid_days: int = 30


LOST_REASONS = ("Price", "Lead time", "Project deferred")

QUOTES = (
	Quote("Q-L1", "Ridgeline Commercial Ltd", 150, (("PF-24", 6), ("SVC-DELIVERY", 2)), lost_reason="Price"),
	Quote(
		"Q-L2",
		"Northbank Industrial Ltd",
		98,
		(("MB-6000", 12), ("SVC-DELIVERY", 2)),
		lost_reason="Lead time",
	),
	Quote("Q-L3", "Kowhai Construction Ltd", 60, (("TR-15", 8), ("SVC-DELIVERY", 2)), lost_reason="Price"),
	Quote("Q-L4", "Pukeko Construction Ltd", 34, (("ST-4200", 2),), lost_reason="Project deferred"),
	Quote("Q-O1", "Ridgeline Commercial Ltd", 9, (("PF-18", 8), ("SVC-DELIVERY", 3), ("SVC-ERECTION", 140))),
	Quote("Q-O2", "Pohutukawa District Council", 5, (("ST-3000", 2), ("SVC-DELIVERY", 1))),
	Quote("Q-O3", "Harbourview Properties Ltd", 3, (("MB-6000", 4), ("SVC-DELIVERY", 1))),
)


@dataclass(frozen=True)
class Purchase:
	"""A purchase order planned by hand.

	`received` is the day the goods arrive; `None` leaves the order open, due `due_in` days after the
	order date. Services (galvanising, crane hire) are not received; they are invoiced on `invoiced`.
	`rate=None` on a line takes the supplier's price list rate.
	"""

	key: str
	supplier: str
	ordered: int
	lines: tuple[tuple[str, float, float | None], ...]
	received: int | None = None
	invoiced: int | None = None
	project: str | None = None
	cost_centre: str = "Fabrication"
	# For open orders: when the goods are due, in days after the order date. Worked out from today
	# for orders due this week (see `due_this_week`).
	due_this_week: bool = False
	note: str = ""


# Pacific Fasteners put up the M20 bolt price in the last month. The two latest orders for it are
# at the old and the new rate, and the supplier price list follows the new one.
M20_OLD_RATE = 2.85
M20_NEW_RATE = 3.12
M20 = "FAS-M20-60"
M20_SUPPLIER = "Pacific Fasteners Ltd"

PURCHASES = (
	Purchase("P-M20-1", M20_SUPPLIER, 124, ((M20, 700, M20_OLD_RATE),), received=121, invoiced=119),
	Purchase(
		"P-M20-2",
		M20_SUPPLIER,
		26,
		((M20, 370, M20_NEW_RATE),),
		received=24,
		invoiced=22,
		note="New price from Pacific Fasteners from this month",
	),
	# Galvanising and crane hire, booked to the project.
	Purchase(
		"P-GALV-1", "Te Awa Galvanisers Ltd", 158, (("GALV-HDG", 1850, None),), invoiced=141, project=TE_RAPA
	),
	Purchase(
		"P-GALV-2", "Te Awa Galvanisers Ltd", 110, (("GALV-HDG", 2600, None),), invoiced=96, project=COASTAL
	),
	Purchase(
		"P-GALV-3", "Te Awa Galvanisers Ltd", 70, (("GALV-HDG", 950, None),), invoiced=55, project=HARBOUR
	),
	Purchase(
		"P-GALV-4", "Te Awa Galvanisers Ltd", 18, (("GALV-HDG", 640, None),), invoiced=6, project=LIBRARY
	),
	Purchase(
		"P-CRANE-1",
		"Hilltop Crane Hire Ltd",
		127,
		(("SVC-CRANE-25T", 32, None),),
		invoiced=96,
		project=TE_RAPA,
		cost_centre="Construction",
	),
	Purchase(
		"P-CRANE-2",
		"Hilltop Crane Hire Ltd",
		96,
		(("SVC-CRANE-55T", 40, None),),
		invoiced=64,
		project=COASTAL,
		cost_centre="Construction",
	),
	Purchase(
		"P-CRANE-3",
		"Hilltop Crane Hire Ltd",
		44,
		(("SVC-CRANE-55T", 28, None),),
		invoiced=29,
		project=COASTAL,
		cost_centre="Construction",
		note="Second crane call-out after the wet-weather stand-down",
	),
	# Open orders due this week, not yet received.
	Purchase(
		"P-OPEN-1",
		"Brightwater Metals Ltd",
		4,
		(("Z200-15", 360, None), ("C150-15", 240, None)),
		due_this_week=True,
	),
	Purchase(
		"P-OPEN-2",
		"Tui Protective Coatings Ltd",
		2,
		(("PNT-ZP-PRIMER", 80, None), ("PNT-PU-TOPCOAT", 60, None)),
		due_this_week=True,
	),
	Purchase(
		"P-OPEN-3",
		"Tarawera Plate and Section Ltd",
		8,
		(("PL-16", 1500, None), ("PL-20", 1200, None)),
		due_this_week=True,
	),
	Purchase(
		"P-OPEN-4",
		"Kaimai Steel Distributors Ltd",
		6,
		(("310UB40", 96, None), ("200UB25", 48, None)),
		due_this_week=True,
	),
)

# Items the planner must not buy on its own: the M20 bolts are bought only by the orders above.
HAND_BOUGHT = frozenset({M20})

# The shortage the demo asks about: what 20 PF-18 frames need that the yard does not hold.
SHORT_FOR_HARBOUR = frozenset({"410UB54", "360UB45", M20})
HARBOUR_FRAMES = 20
