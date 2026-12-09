"""The five projects, their tasks, and what labour and site work is booked against them.

Days are counted back from the day of the seed: 10 is ten days ago, -30 is thirty days from now.
Each project carries six tasks in the order the work runs. A task's status is worked out from its
dates and its `done` share when the seed runs, so the same table gives the right picture on any day.

A project's cost to date, for any tool or report that judges budget, is the sum of the Project's
`total_costing_amount` (timesheet labour), `total_purchase_cost` (non-stock purchases such as
galvanising and crane hire) and `total_consumed_material_cost` (stock delivered or issued to the
project). Lateness is judged from `expected_end_date` and the tasks' `exp_end_date` and status.
Do not use `actual_end_date` (it is only the last timesheet date) or `per_gross_margin` (it compares
billing with cost, not cost with the estimate) to judge lateness or risk. The company's wage and
overhead journals are not tagged to projects and do not change these figures.
"""

from dataclasses import dataclass

# Every task's weight in the project's percent complete (Task Weight method).
TASK_WEIGHTS = {
	"Shop detailing": 10,
	"Procurement": 10,
	"Fabrication": 35,
	"Galvanising": 5,
	"Delivery": 10,
	"Erection": 30,
}
TASK_DESCRIPTIONS = {
	"Shop detailing": "Shop drawings and NC files from the engineer's design, issued for approval",
	"Procurement": "Order sections, plate, fasteners and paint against the cutting list",
	"Fabrication": "Cut, drill, fit up, weld, blast and paint in the workshop",
	"Galvanising": "Send bracing, cleats and handrails to the galvaniser and get them back",
	"Delivery": "Load out and truck to site in erection sequence",
	"Erection": "Stand, plumb, bolt up and torque on site, with crane hire",
}


@dataclass(frozen=True)
class Task:
	subject: str
	start: int
	end: int
	# Share of the work done, 0 to 1. A task at 1 is completed on `end` (or `finished`, if given).
	done: float
	finished: int | None = None

	@property
	def weight(self) -> int:
		return TASK_WEIGHTS[self.subject]


@dataclass(frozen=True)
class Project:
	name: str
	customer: str
	start: int
	end: int
	# Estimated cost at completion, in NZD. Compared with ERPNext's cost to date (labour, purchases
	# and materials) to tell whether the project is over budget.
	estimate: float
	tasks: tuple[Task, ...]
	# Warehouse for materials held on site, for projects that are still running.
	site_store: str | None = None
	priority: str = "Medium"
	notes: str = ""


TE_RAPA = "Te Rapa Cold Store"
COASTAL = "Coastal Distribution Centre"
HARBOUR = "Harbour Warehouse"
LIBRARY = "Whakatane Library Mezzanine"
PETONE = "Petone Trade Showroom"

PROJECTS = (
	Project(
		TE_RAPA,
		"Kowhai Construction Ltd",
		176,
		70,
		140000.0,
		(
			Task("Shop detailing", 176, 166, 1),
			Task("Procurement", 172, 150, 1),
			Task("Fabrication", 166, 137, 1),
			Task("Galvanising", 160, 140, 1),
			Task("Delivery", 148, 137, 1),
			Task("Erection", 136, 116, 1),
		),
		notes="Cold store for a Te Rapa food distributor: ten 18 m portal frames, erected by our crew.",
	),
	Project(
		COASTAL,
		"Coastal Developments Ltd",
		150,
		12,
		226000.0,
		(
			Task("Shop detailing", 150, 140, 1),
			Task("Procurement", 146, 118, 1),
			Task("Fabrication", 140, 96, 1),
			Task("Galvanising", 112, 96, 1),
			Task("Delivery", 116, 94, 1),
			Task("Erection", 112, 92, 0.85),
		),
		site_store="Coastal DC Site Store",
		priority="High",
		notes="Distribution centre at Tauriko: twelve 24 m portal frames and two stair units. Erection "
		"ran three weeks long after wet weather and a second crane call-out. Coastal are holding payment "
		"of the second delivery invoice until the stair unit defects (balustrade welds) are signed off; "
		"the punch list is the last of the erection task.",
	),
	Project(
		HARBOUR,
		"Harbourview Properties Ltd",
		104,
		6,
		330000.0,
		(
			Task("Shop detailing", 104, 86, 1),
			Task("Procurement", 98, 20, 0.5),
			Task("Fabrication", 86, 10, 0.25),
			Task("Galvanising", 70, 12, 0.3),
			Task("Delivery", 66, 8, 0.2),
			Task("Erection", 24, 10, 0),
		),
		site_store="Harbour Site Store",
		priority="High",
		notes="Warehouse and office wing at Wiri: 26 portal frames of 18 m. The office wing's six frames "
		"are on site; the main warehouse's twenty are waiting on 410UB and 360UB sections.",
	),
	Project(
		LIBRARY,
		"Pohutukawa District Council",
		63,
		-35,
		52000.0,
		(
			Task("Shop detailing", 63, 55, 1),
			Task("Procurement", 58, 40, 1),
			Task("Fabrication", 52, -7, 0.7),
			Task("Galvanising", 20, -10, 0.2),
			Task("Delivery", 33, -14, 0.5),
			Task("Erection", 8, -8, 0.15),
		),
		site_store="Library Site Store",
		notes="Mezzanine floor and two stairs for the Whakatane library refit.",
	),
	Project(
		PETONE,
		"Summit Build Group Ltd",
		6,
		-100,
		112000.0,
		(
			Task("Shop detailing", 6, -10, 0.3),
			Task("Procurement", 3, -20, 0),
			Task("Fabrication", -15, -55, 0),
			Task("Galvanising", -30, -55, 0),
			Task("Delivery", -50, -70, 0),
			Task("Erection", -80, -100, 0),
		),
		site_store="Petone Site Store",
		notes="Trade showroom in Petone: eight 12 m portal frames and six 15 m roof trusses.",
	),
)

PROJECTS_BY_NAME = {project.name: project for project in PROJECTS}


@dataclass(frozen=True)
class ActivityType:
	name: str
	# Cost and charge-out rate per hour. Erection is booked in crew hours (two riggers and a leading
	# hand), so its rates are the crew's; a big job runs two crews, booking two crew hours an hour.
	costing_rate: float
	billing_rate: float


ACTIVITY_TYPES = (
	ActivityType("Shop detailing", 85.0, 135.0),
	ActivityType("Steel erection", 155.0, 245.0),
)


@dataclass(frozen=True)
class Labour:
	"""Work on a project's task every working day from `start` to `end`, one timesheet a week.

	Each day books between 6 and 8.5 hours for each of `crews` people or crews, varying from day to
	day."""

	project: str
	task: str
	activity: str
	start: int
	end: int
	crews: int = 1


LABOUR = (
	Labour(TE_RAPA, "Shop detailing", "Shop detailing", 176, 167),
	Labour(TE_RAPA, "Erection", "Steel erection", 134, 117, crews=2),
	Labour(COASTAL, "Shop detailing", "Shop detailing", 150, 141),
	# Two stints: the first six frames and the stairs, then the rest after the second delivery, which
	# ran well past the three weeks planned.
	Labour(COASTAL, "Erection", "Steel erection", 112, 96, crews=2),
	Labour(COASTAL, "Erection", "Steel erection", 93, 70, crews=2),
	Labour(HARBOUR, "Shop detailing", "Shop detailing", 104, 87),
	Labour(LIBRARY, "Shop detailing", "Shop detailing", 63, 56),
	Labour(LIBRARY, "Erection", "Steel erection", 8, 1),
	Labour(PETONE, "Shop detailing", "Shop detailing", 6, 1),
)


@dataclass(frozen=True)
class SiteMove:
	"""Fasteners sent from the Consumables Store to a project's site store, or used up there.

	A project without a site store (one that finished before stores were kept on site) uses them
	straight from the Consumables Store."""

	project: str
	day: int
	lines: tuple[tuple[str, float], ...]
	# "send" moves stock to the site store; "use" issues it to the project from there.
	kind: str


SITE_MOVES = (
	SiteMove(TE_RAPA, 125, (("FAS-M20-60", 200), ("FAS-HD-M20", 24), ("FAS-M12-40", 400)), "use"),
	SiteMove(COASTAL, 112, (("FAS-M20-60", 300), ("FAS-HD-M20", 32), ("FAS-M12-40", 600)), "send"),
	SiteMove(COASTAL, 90, (("FAS-M20-60", 180), ("FAS-HD-M20", 32), ("FAS-M12-40", 400)), "use"),
	SiteMove(COASTAL, 78, (("FAS-M20-60", 100), ("FAS-M12-40", 150)), "use"),
	SiteMove(HARBOUR, 62, (("FAS-HD-M20", 40),), "send"),
	SiteMove(HARBOUR, 58, (("FAS-HD-M20", 40),), "use"),
	SiteMove(LIBRARY, 10, (("FAS-M20-60", 60), ("FAS-HD-M20", 16)), "send"),
	SiteMove(LIBRARY, 4, (("FAS-M20-60", 30), ("FAS-HD-M20", 8)), "use"),
)
