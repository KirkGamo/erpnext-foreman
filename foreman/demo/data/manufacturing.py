"""Workstations, operations and bills of materials for the fabricated assemblies.

Quantities are per finished unit. Plate is in kilograms (base plates, haunches, cleats and
stiffeners), sections in metres including cutting allowance, paint in litres.
"""

from dataclasses import dataclass

OPERATING_COMPONENTS = ("Labour", "Power", "Consumables and maintenance")


@dataclass(frozen=True)
class Workstation:
	name: str
	description: str
	# Hourly cost per operating component, in NZD.
	costs: tuple[tuple[str, float], ...]

	@property
	def hour_rate(self) -> float:
		return round(sum(cost for _, cost in self.costs), 2)


WORKSTATIONS = (
	Workstation(
		"Cold Saw",
		"Band saw and cold saw line for cutting sections to length",
		(("Labour", 68.0), ("Power", 9.0), ("Consumables and maintenance", 18.0)),
	),
	Workstation(
		"Drill Line",
		"CNC beam drill line with automatic marking",
		(("Labour", 72.0), ("Power", 16.0), ("Consumables and maintenance", 32.0)),
	),
	Workstation(
		"Weld Bay 1",
		"Fit-up and welding bay with 10 t overhead crane",
		(("Labour", 70.0), ("Power", 6.0), ("Consumables and maintenance", 9.0)),
	),
	Workstation(
		"Weld Bay 2",
		"Fit-up and welding bay with 5 t overhead crane",
		(("Labour", 70.0), ("Power", 6.0), ("Consumables and maintenance", 9.0)),
	),
	Workstation(
		"Blast and Paint Booth",
		"Enclosed grit blast and spray booth",
		(("Labour", 66.0), ("Power", 19.0), ("Consumables and maintenance", 25.0)),
	),
)

# Every workstation runs one shift, Monday to Friday.
SHIFT = ("07:00:00", "15:30:00")

# Operation name, default workstation, description.
OPERATIONS = (
	("Saw", "Cold Saw", "Cut sections to length and mitre"),
	("Drill", "Drill Line", "Drill and mark bolt holes"),
	("Weld", "Weld Bay 1", "Fit up and weld plates, haunches and stiffeners"),
	("Blast and Paint", "Blast and Paint Booth", "Grit blast to Sa 2.5 and apply the paint system"),
)
DEFAULT_WORKSTATIONS = {name: workstation for name, workstation, _ in OPERATIONS}

# Trusses and stairs are lighter work and go to the second weld bay.
LIGHT_WORK = (("Weld", "Weld Bay 2"),)


@dataclass(frozen=True)
class Bom:
	item: str
	components: tuple[tuple[str, float], ...]
	# Operation name and minutes per unit; each runs at the operation's default workstation unless
	# `workstations` names another for it.
	operations: tuple[tuple[str, float], ...]
	workstations: tuple[tuple[str, str], ...] = ()

	def workstation_for(self, operation: str) -> str:
		return dict(self.workstations).get(operation) or DEFAULT_WORKSTATIONS[operation]


BOMS = (
	Bom(
		"PF-18",
		(
			("410UB54", 12.4),
			("360UB45", 18.8),
			("PL-20", 62),
			("PL-16", 38),
			("PL-12", 26),
			("PL-10", 18),
			("FAS-M20-60", 24),
			("FAS-M24-80", 8),
			("FAS-M12-40", 28),
			("PNT-ZP-PRIMER", 9),
			("PNT-EPOXY-MIO", 7),
			("PNT-PU-TOPCOAT", 5),
			("CON-WELD-WIRE", 9),
			("CON-GRIT", 45),
		),
		(("Saw", 45), ("Drill", 60), ("Weld", 480), ("Blast and Paint", 240)),
	),
	Bom(
		"PF-12",
		(
			("310UB40", 22.8),
			("PL-16", 40),
			("PL-12", 20),
			("PL-10", 12),
			("FAS-M20-60", 16),
			("FAS-M12-40", 20),
			("PNT-ZP-PRIMER", 6),
			("PNT-EPOXY-MIO", 5),
			("PNT-PU-TOPCOAT", 4),
			("CON-WELD-WIRE", 6),
			("CON-GRIT", 30),
		),
		(("Saw", 35), ("Drill", 45), ("Weld", 330), ("Blast and Paint", 170)),
	),
	Bom(
		"PF-24",
		(
			("410UB54", 38.6),
			("PL-20", 85),
			("PL-16", 50),
			("PL-12", 30),
			("PL-10", 20),
			("FAS-M24-80", 16),
			("FAS-M20-60", 24),
			("FAS-M12-40", 36),
			("PNT-ZP-PRIMER", 13),
			("PNT-EPOXY-MIO", 10),
			("PNT-PU-TOPCOAT", 7),
			("CON-WELD-WIRE", 13.5),
			("CON-GRIT", 65),
		),
		(("Saw", 60), ("Drill", 80), ("Weld", 620), ("Blast and Paint", 330)),
	),
	Bom(
		"TR-12",
		(
			("SHS-100x100x6", 24.5),
			("SHS-75x75x5", 18),
			("PL-12", 14),
			("FAS-M20-60", 8),
			("PNT-ZP-PRIMER", 4),
			("PNT-PU-TOPCOAT", 3),
			("CON-WELD-WIRE", 4.5),
			("CON-GRIT", 18),
		),
		(("Saw", 70), ("Weld", 300), ("Blast and Paint", 120)),
		LIGHT_WORK,
	),
	Bom(
		"TR-15",
		(
			("SHS-100x100x6", 31),
			("SHS-75x75x5", 23),
			("PL-12", 18),
			("FAS-M20-60", 8),
			("PNT-ZP-PRIMER", 5),
			("PNT-PU-TOPCOAT", 4),
			("CON-WELD-WIRE", 6),
			("CON-GRIT", 22),
		),
		(("Saw", 85), ("Weld", 370), ("Blast and Paint", 150)),
		LIGHT_WORK,
	),
	Bom(
		"ST-3000",
		(
			("200PFC", 9.6),
			("PL-CHQ-6", 96),
			("PL-10", 24),
			("SHS-75x75x5", 4),
			("FAS-M16-50", 24),
			("PNT-ZP-PRIMER", 5),
			("PNT-EPOXY-MIO", 4),
			("PNT-PU-TOPCOAT", 3),
			("CON-WELD-WIRE", 4.5),
			("CON-GRIT", 20),
		),
		(("Saw", 40), ("Drill", 30), ("Weld", 360), ("Blast and Paint", 150)),
		LIGHT_WORK,
	),
	Bom(
		"ST-4200",
		(
			("200PFC", 13.2),
			("PL-CHQ-6", 140),
			("PL-10", 30),
			("SHS-75x75x5", 7),
			("FAS-M16-50", 32),
			("PNT-ZP-PRIMER", 7),
			("PNT-EPOXY-MIO", 5),
			("PNT-PU-TOPCOAT", 4),
			("CON-WELD-WIRE", 6),
			("CON-GRIT", 28),
		),
		(("Saw", 55), ("Drill", 40), ("Weld", 480), ("Blast and Paint", 200)),
		LIGHT_WORK,
	),
	Bom(
		"MB-6000",
		(
			("410UB54", 6.1),
			("PL-16", 14),
			("FAS-M20-60", 8),
			("PNT-ZP-PRIMER", 2),
			("PNT-EPOXY-MIO", 1.5),
			("PNT-PU-TOPCOAT", 1),
			("CON-WELD-WIRE", 1.5),
			("CON-GRIT", 6),
		),
		(("Saw", 15), ("Drill", 20), ("Weld", 90), ("Blast and Paint", 60)),
	),
)
