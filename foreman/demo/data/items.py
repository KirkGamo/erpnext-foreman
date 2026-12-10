"""Units, item groups and the item master, with standard buying and selling prices in NZD (excl. GST).

Steel is priced per kilogram by the distributor and stocked per metre, so section prices are derived
from the section's mass per metre. Prices are what a mid-size New Zealand fabricator might pay in 2026;
they only need to be plausible and consistent with each other.
"""

from dataclasses import dataclass

from foreman.demo.helpers import money, price_per_metre

# Units ERPNext's setup wizard creates (erpnext/setup/setup_wizard/data/uom_data.json).
ERPNEXT_UOMS = ("Nos", "Kg", "Litre", "Hour")
# Units the seed adds. ERPNext ships "Meter"; the demo uses NZ spelling and disables "Meter" so
# pickers offer only one.
NEW_UOMS = ("Metre",)
DISABLED_UOMS = ("Meter",)

ITEM_GROUPS = (
	"Steel Sections",
	"Plate",
	"Purlins and Girts",
	"Fasteners",
	"Paint and Coatings",
	"Workshop Consumables",
	"Fabricated Assemblies",
	"Services",
)

# Selling price of stocked steel sold supply-only, as a multiple of the buying price.
STEEL_MARKUP = 1.3

# Days from order to delivery, by item group; a few items differ from their group.
LEAD_TIME_DAYS = {
	"Steel Sections": 7,
	"Plate": 10,
	"Purlins and Girts": 5,
	"Fasteners": 2,
	"Paint and Coatings": 3,
	"Workshop Consumables": 2,
}
ITEM_LEAD_TIME_DAYS = {"GALV-HDG": 5}


@dataclass(frozen=True)
class Item:
	code: str
	name: str
	group: str
	uom: str
	description: str
	buying_rate: float | None = None
	selling_rate: float | None = None
	is_stock_item: bool = True
	weight_per_unit: float | None = None
	weight_uom: str | None = None
	# Where it is stocked; empty for services.
	warehouse: str | None = None
	selling_cost_centre: str = "Fabrication"

	@property
	def is_purchase_item(self) -> bool:
		return self.buying_rate is not None

	@property
	def is_sales_item(self) -> bool:
		return self.selling_rate is not None

	@property
	def lead_time_days(self) -> int:
		return ITEM_LEAD_TIME_DAYS.get(self.code, LEAD_TIME_DAYS.get(self.group, 0))


def _steel(
	code: str, name: str, group: str, kg_per_metre: float, rate_per_kg: float, description: str
) -> Item:
	buying = price_per_metre(kg_per_metre, rate_per_kg)
	return Item(
		code=code,
		name=name,
		group=group,
		uom="Metre",
		description=description,
		buying_rate=buying,
		selling_rate=money(buying * STEEL_MARKUP),
		weight_per_unit=kg_per_metre,
		weight_uom="Kg",
		warehouse="Raw Steel Yard",
	)


def _section(code: str, name: str, kg_per_metre: float, description: str) -> Item:
	return _steel(code, name, "Steel Sections", kg_per_metre, 3.65, description)


def _hollow(code: str, name: str, kg_per_metre: float, description: str) -> Item:
	return _steel(code, name, "Steel Sections", kg_per_metre, 3.95, description)


def _purlin(code: str, name: str, kg_per_metre: float, description: str) -> Item:
	return _steel(code, name, "Purlins and Girts", kg_per_metre, 5.20, description)


def _plate(code: str, name: str, description: str, rate_per_kg: float = 2.60) -> Item:
	return Item(
		code=code,
		name=name,
		group="Plate",
		uom="Kg",
		description=description,
		buying_rate=rate_per_kg,
		selling_rate=money(rate_per_kg * STEEL_MARKUP),
		warehouse="Raw Steel Yard",
	)


def _stores(code: str, name: str, group: str, uom: str, buying_rate: float, description: str) -> Item:
	return Item(
		code=code,
		name=name,
		group=group,
		uom=uom,
		description=description,
		buying_rate=buying_rate,
		warehouse="Consumables Store",
	)


def _assembly(code: str, name: str, selling_rate: float, weight_kg: float, description: str) -> Item:
	return Item(
		code=code,
		name=name,
		group="Fabricated Assemblies",
		uom="Nos",
		description=description,
		selling_rate=selling_rate,
		weight_per_unit=weight_kg,
		weight_uom="Kg",
		warehouse="Finished Goods",
	)


def _service(
	code: str,
	name: str,
	uom: str,
	description: str,
	*,
	buying_rate: float | None = None,
	selling_rate: float | None = None,
	cost_centre: str = "Construction",
) -> Item:
	return Item(
		code=code,
		name=name,
		group="Services",
		uom=uom,
		description=description,
		buying_rate=buying_rate,
		selling_rate=selling_rate,
		is_stock_item=False,
		selling_cost_centre=cost_centre,
	)


ITEMS: tuple[Item, ...] = (
	# Hot-rolled sections, AS/NZS 3679.1 grade 300, stocked in 12 m lengths and sold per metre.
	_section(
		"310UB40", "310UB40.4 universal beam", 40.4, "310UB40.4 universal beam, grade 300, 12 m lengths"
	),
	_section(
		"360UB45", "360UB44.7 universal beam", 44.7, "360UB44.7 universal beam, grade 300, 12 m lengths"
	),
	_section(
		"410UB54", "410UB53.7 universal beam", 53.7, "410UB53.7 universal beam, grade 300, 12 m lengths"
	),
	_section(
		"200UB25", "200UB25.4 universal beam", 25.4, "200UB25.4 universal beam, grade 300, 12 m lengths"
	),
	_section(
		"250UC73", "250UC72.9 universal column", 72.9, "250UC72.9 universal column, grade 300, 12 m lengths"
	),
	_section(
		"200UC46", "200UC46.2 universal column", 46.2, "200UC46.2 universal column, grade 300, 12 m lengths"
	),
	_section("200PFC", "200PFC parallel flange channel", 22.9, "200 mm parallel flange channel, grade 300"),
	_section("150PFC", "150PFC parallel flange channel", 17.7, "150 mm parallel flange channel, grade 300"),
	# Cold-formed hollow sections, grade C350L0.
	_hollow("SHS-100x100x6", "100 x 100 x 6.0 SHS", 16.7, "Square hollow section 100 x 100 x 6.0, C350L0"),
	_hollow("SHS-75x75x5", "75 x 75 x 5.0 SHS", 10.5, "Square hollow section 75 x 75 x 5.0, C350L0"),
	_hollow(
		"RHS-150x100x6", "150 x 100 x 6.0 RHS", 21.4, "Rectangular hollow section 150 x 100 x 6.0, C350L0"
	),
	_hollow(
		"RHS-200x100x6", "200 x 100 x 6.0 RHS", 26.1, "Rectangular hollow section 200 x 100 x 6.0, C350L0"
	),
	# Plate, grade 250, bought and stocked by weight.
	_plate("PL-10", "10 mm plate", "10 mm mild steel plate, grade 250, 2400 x 1200 sheets"),
	_plate("PL-12", "12 mm plate", "12 mm mild steel plate, grade 250, 2400 x 1200 sheets"),
	_plate("PL-16", "16 mm plate", "16 mm mild steel plate, grade 250, 2400 x 1200 sheets"),
	_plate("PL-20", "20 mm plate", "20 mm mild steel plate, grade 250, 2400 x 1200 sheets"),
	_plate(
		"PL-CHQ-6",
		"6 mm chequer plate",
		"6 mm mild steel chequer (floor) plate, 2400 x 1200 sheets, for stair treads and landings",
		rate_per_kg=2.95,
	),
	# Galvanised cold-formed purlins and girts.
	_purlin("Z200-15", "Z200 purlin 1.5 mm", 4.7, "Z200 purlin, 1.5 mm, galvanised, G450"),
	_purlin("Z250-18", "Z250 purlin 1.8 mm", 6.6, "Z250 purlin, 1.8 mm, galvanised, G450"),
	_purlin("C150-15", "C150 girt 1.5 mm", 3.7, "C150 girt, 1.5 mm, galvanised, G450"),
	_purlin("C200-15", "C200 girt 1.5 mm", 4.6, "C200 girt, 1.5 mm, galvanised, G450"),
	# Fasteners. Bolts are sold with a nut and washer.
	_stores(
		"FAS-M20-60",
		"M20 x 60 bolt, grade 8.8",
		"Fasteners",
		"Nos",
		2.85,
		"M20 x 60 structural bolt, grade 8.8, hot-dip galvanised, with nut and washer",
	),
	_stores(
		"FAS-M16-50",
		"M16 x 50 bolt, grade 8.8",
		"Fasteners",
		"Nos",
		1.65,
		"M16 x 50 structural bolt, grade 8.8, hot-dip galvanised, with nut and washer",
	),
	_stores(
		"FAS-M24-80",
		"M24 x 80 bolt, grade 8.8",
		"Fasteners",
		"Nos",
		4.90,
		"M24 x 80 structural bolt, grade 8.8, hot-dip galvanised, with nut and washer",
	),
	_stores(
		"FAS-M12-40",
		"M12 x 40 purlin bolt",
		"Fasteners",
		"Nos",
		0.42,
		"M12 x 40 purlin bolt, grade 4.6, galvanised, with nut",
	),
	_stores(
		"FAS-HD-M20",
		"M20 holding-down bolt set",
		"Fasteners",
		"Nos",
		38.50,
		"M20 x 500 cast-in holding-down bolt with plate washer and two nuts",
	),
	# Paint for the blast and paint booth.
	_stores(
		"PNT-ZP-PRIMER",
		"Zinc phosphate epoxy primer",
		"Paint and Coatings",
		"Litre",
		28.50,
		"Zinc phosphate epoxy primer, 75 micron DFT per coat",
	),
	_stores(
		"PNT-EPOXY-MIO",
		"Epoxy MIO intermediate coat",
		"Paint and Coatings",
		"Litre",
		34.00,
		"High-build epoxy micaceous iron oxide intermediate coat",
	),
	_stores(
		"PNT-PU-TOPCOAT",
		"Polyurethane topcoat",
		"Paint and Coatings",
		"Litre",
		41.00,
		"Two-pack polyurethane gloss topcoat, colour to order",
	),
	# Workshop consumables.
	_stores(
		"CON-WELD-WIRE",
		"Flux-cored welding wire 1.2 mm",
		"Workshop Consumables",
		"Kg",
		11.00,
		"1.2 mm E71T-1 flux-cored welding wire, bought in 15 kg spools",
	),
	_stores(
		"CON-GRIT",
		"Steel grit G40",
		"Workshop Consumables",
		"Kg",
		2.10,
		"G40 steel grit for the blast booth",
	),
	_stores(
		"CON-CUT-DISC",
		"125 mm cutting disc",
		"Workshop Consumables",
		"Nos",
		3.20,
		"125 x 1.0 mm thin cutting disc for steel",
	),
	# Fabricated assemblies, made to a BOM in the workshop.
	_assembly(
		"PF-12",
		"Portal frame, 12 m span",
		7450.00,
		1035,
		"Single-span portal frame, 12 m span, 4.8 m eaves, 310UB columns and rafters, primed and painted",
	),
	_assembly(
		"PF-18",
		"Portal frame, 18 m span",
		11950.00,
		1715,
		"Single-span portal frame, 18 m span, 6 m eaves, 410UB columns and 360UB rafters, primed and painted",
	),
	_assembly(
		"PF-24",
		"Portal frame, 24 m span",
		17600.00,
		2350,
		"Single-span portal frame, 24 m span, 7 m eaves, 410UB columns and rafters, primed and painted",
	),
	_assembly(
		"TR-12",
		"Roof truss, 12 m",
		4350.00,
		640,
		"Pratt roof truss, 12 m span, SHS chords and webs, primed and painted",
	),
	_assembly(
		"TR-15",
		"Roof truss, 15 m",
		5450.00,
		810,
		"Pratt roof truss, 15 m span, SHS chords and webs, primed and painted",
	),
	_assembly(
		"ST-3000",
		"Stair unit, 3.0 m rise",
		5200.00,
		390,
		"Straight stair, 3.0 m rise, 200PFC stringers, chequer plate treads, primed and painted",
	),
	_assembly(
		"ST-4200",
		"Stair unit, 4.2 m rise",
		6900.00,
		560,
		"Straight stair with mid landing, 4.2 m rise, 200PFC stringers, chequer plate treads",
	),
	_assembly(
		"MB-6000",
		"Mezzanine beam, 6 m",
		2150.00,
		352,
		"410UB53.7 mezzanine beam, 6 m, end plates fitted, drilled, primed and painted",
	),
	# Services. Galvanising and crane hire are bought in; erection, detailing and delivery are our own.
	_service(
		"SVC-ERECTION",
		"Steel erection",
		"Hour",
		"Steel erection crew (two riggers and a leading hand), per hour on site",
		selling_rate=245.00,
	),
	_service(
		"SVC-CRANE-25T",
		"Crane hire, 25 t mobile",
		"Hour",
		"25 tonne mobile crane with operator, per hour, minimum four hours",
		buying_rate=210.00,
		selling_rate=265.00,
	),
	_service(
		"SVC-CRANE-55T",
		"Crane hire, 55 t mobile",
		"Hour",
		"55 tonne mobile crane with operator and dogman, per hour, minimum four hours",
		buying_rate=345.00,
		selling_rate=430.00,
	),
	_service(
		"SVC-DETAILING",
		"Shop detailing",
		"Hour",
		"Shop drawings and NC files from the engineer's design, per hour",
		selling_rate=135.00,
		cost_centre="Fabrication",
	),
	_service(
		"SVC-DELIVERY",
		"Delivery, truck and trailer",
		"Nos",
		"Delivery to site on our own truck and trailer, per load, within 80 km of the workshop",
		selling_rate=650.00,
	),
	_service(
		"GALV-HDG",
		"Hot-dip galvanising",
		"Kg",
		"Hot-dip galvanising to AS/NZS 4680, per kilogram of steel",
		buying_rate=1.35,
		cost_centre="Fabrication",
	),
)

ITEMS_BY_CODE = {item.code: item for item in ITEMS}

# Hot-rolled sections are bought from the distributor in whole stock lengths, so their purchase unit
# is a length and a material request asks for whole lengths. Set after the history is posted, so the
# six months of orders keep their per-metre lines.
LENGTH_UOM = "Length"
STOCK_LENGTH_METRES = 12.0
PURCHASE_LENGTHS = {
	item.code: STOCK_LENGTH_METRES for item in ITEMS if item.description.endswith("12 m lengths")
}
