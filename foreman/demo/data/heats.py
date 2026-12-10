"""Heat-number traceability: which steel is tracked by heat, the mills it comes from, and the custom
fields that carry the mill certificate on each ERPNext Batch.

A heat is one melt of steel at the mill; every length rolled from it shares the heat number and the
mill test certificate that reports its chemistry and strength. ERPNext records it as a Batch whose ID
is the heat number. The seed tracks the universal beams the portal frames are built from, which only
ever move by purchase receipt, transfer to the workshop and manufacture, so every movement can carry
its heats without changing a quantity or a document number. Plate, bolts, paint and the other
sections stay untracked.

All mills and certificate numbers are invented.
"""

from dataclasses import dataclass

# The universal beams in the PF-12, PF-18, PF-24 and MB-6000 bills of materials.
TRACKED = ("310UB40", "360UB45", "410UB54")

# The grade the item master already gives these sections (foreman.demo.data.items).
GRADE = "AS/NZS 3679.1 grade 300"

# Days from casting at the mill to arriving in the yard: rolling, testing and shipping.
CAST_TO_ARRIVAL_DAYS = 26


@dataclass(frozen=True)
class Mill:
	name: str
	# Heat numbers are the code followed by a five-digit number; certificates are "<code>-MTC-<number>".
	code: str
	first_heat: int
	first_certificate: int
	# Heat numbers run in steps, as a mill's heats for one section are not consecutive.
	step: int = 7


KAURI_POINT = Mill("Kauri Point Steelworks Ltd", "KP", 41860, 30512)
HOKIANGA = Mill("Hokianga Rolling Mills Ltd", "HR", 24110, 58201)
MILLS = (KAURI_POINT, HOKIANGA)
MILL_FOR = {"310UB40": KAURI_POINT, "410UB54": KAURI_POINT, "360UB45": HOKIANGA}

# The heat the demo says the mill has recalled: the first heat of 360UB45 bought during the history.
# Its figures are worked out by `foreman.demo.heats` and checked by the story step and the unit tests.
RECALLED_ITEM = "360UB45"
RECALLED_HEAT = "HR24117"

# Custom fields the seed adds to Batch. Batch already has the supplier, the source document and the
# manufacturing date (the day the heat was cast); the mill, its certificate and the grade are new.
BATCH_FIELDS = (
	{
		"fieldname": "mill",
		"label": "Mill",
		"fieldtype": "Data",
		"insert_after": "supplier",
		"in_standard_filter": 1,
		"description": "The steel mill that cast and rolled this heat.",
	},
	{
		"fieldname": "mill_certificate",
		"label": "Mill certificate number",
		"fieldtype": "Data",
		"insert_after": "mill",
		"in_list_view": 1,
		"in_standard_filter": 1,
		"description": "The mill test certificate that covers this heat.",
	},
	{
		"fieldname": "steel_grade",
		"label": "Grade",
		"fieldtype": "Data",
		"insert_after": "mill_certificate",
		"description": "Grade and standard the certificate reports, e.g. AS/NZS 3679.1 grade 300.",
	},
)

# The role that reads stock records but, as ERPNext ships it, not Batch.
HEAT_READERS = ("Stock User",)
