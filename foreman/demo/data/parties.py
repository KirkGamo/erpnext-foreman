"""Suppliers, customers, their groups, payment terms and who supplies what.

Every name is invented. Email domains are subdomains of example.com, and no phone numbers are
seeded, so nothing here can reach a real business.
"""

from dataclasses import dataclass

from foreman.demo.data.items import ITEMS
from foreman.demo.helpers import money

SUPPLIER_GROUPS = (
	"Steel Distributors",
	"Steel Merchants",
	"Fasteners",
	"Coatings and Galvanising",
	"Crane Hire",
)
CUSTOMER_GROUPS = ("Developers", "Main Contractors", "Councils", "Commercial")
# Children of the "New Zealand" territory that ERPNext's setup creates.
TERRITORIES = ("Auckland", "Waikato", "Bay of Plenty", "Wellington", "Canterbury")


@dataclass(frozen=True)
class PaymentTerms:
	name: str
	due_date_based_on: str
	credit_days: int
	description: str


PAYMENT_TERMS = (
	PaymentTerms(
		"20th of the month following",
		"Day(s) after the end of the invoice month",
		20,
		"Due on the 20th of the month after the invoice",
	),
	PaymentTerms("Net 30", "Day(s) after invoice date", 30, "Due 30 days after the invoice date"),
	PaymentTerms("Net 7", "Day(s) after invoice date", 7, "Due 7 days after the invoice date"),
)


@dataclass(frozen=True)
class Address:
	line1: str
	city: str
	postcode: str
	line2: str = ""


@dataclass(frozen=True)
class Contact:
	first_name: str
	last_name: str
	designation: str


@dataclass(frozen=True)
class Party:
	name: str
	group: str
	territory: str
	payment_terms: str
	domain: str
	address: Address
	contact: Contact

	@property
	def email(self) -> str:
		return f"{self.contact.first_name}.{self.contact.last_name}@{self.domain}".lower()


SUPPLIERS = (
	Party(
		"Kaimai Steel Distributors Ltd",
		"Steel Distributors",
		"Waikato",
		"20th of the month following",
		"kaimaisteel.example.com",
		Address("140 Kapua Road", "Hamilton", "3204", "Horotiu"),
		Contact("Grant", "Whitfield", "Sales Manager"),
	),
	Party(
		"Tarawera Plate and Section Ltd",
		"Steel Distributors",
		"Bay of Plenty",
		"20th of the month following",
		"taraweraplate.example.com",
		Address("8 Smelter Lane", "Kawerau", "3127"),
		Contact("Leanne", "Paewai", "Account Manager"),
	),
	Party(
		"Ranui Steel Merchants Ltd",
		"Steel Merchants",
		"Auckland",
		"20th of the month following",
		"ranuisteel.example.com",
		Address("52 Kahika Street", "Auckland", "0612", "Henderson"),
		Contact("Daniel", "Ko", "Branch Manager"),
	),
	Party(
		"Brightwater Metals Ltd",
		"Steel Merchants",
		"Waikato",
		"Net 30",
		"brightwatermetals.example.com",
		Address("19 Kahu Crescent", "Hamilton", "3200", "Te Rapa"),
		Contact("Hannah", "Rewiti", "Internal Sales"),
	),
	Party(
		"Pacific Fasteners Ltd",
		"Fasteners",
		"Auckland",
		"Net 30",
		"pacificfasteners.example.com",
		Address("6 Toroa Place", "Auckland", "2013", "East Tamaki"),
		Contact("Vikram", "Nair", "Trade Sales"),
	),
	Party(
		"Te Awa Galvanisers Ltd",
		"Coatings and Galvanising",
		"Waikato",
		"Net 30",
		"teawagalv.example.com",
		Address("230 Riverbank Road", "Ngaruawahia", "3720"),
		Contact("Mere", "Tamati", "Plant Coordinator"),
	),
	Party(
		"Tui Protective Coatings Ltd",
		"Coatings and Galvanising",
		"Bay of Plenty",
		"Net 30",
		"tuicoatings.example.com",
		Address("11 Kotare Drive", "Tauranga", "3112", "Mount Maunganui"),
		Contact("Craig", "Dunstan", "Technical Sales"),
	),
	Party(
		"Hilltop Crane Hire Ltd",
		"Crane Hire",
		"Waikato",
		"Net 7",
		"hilltopcranes.example.com",
		Address("3 Rata Street", "Cambridge", "3434"),
		Contact("Shane", "Hohaia", "Dispatcher"),
	),
)

CUSTOMERS = (
	Party(
		"Coastal Developments Ltd",
		"Developers",
		"Bay of Plenty",
		"20th of the month following",
		"coastaldev.example.com",
		Address("Level 2, 45 Harbour Parade", "Tauranga", "3110"),
		Contact("Olivia", "Brennan", "Development Manager"),
	),
	Party(
		"Harbourview Properties Ltd",
		"Developers",
		"Auckland",
		"20th of the month following",
		"harbourviewprop.example.com",
		Address("Level 9, 120 Wharf Street", "Auckland", "1010"),
		Contact("James", "Tuilagi", "Project Director"),
	),
	Party(
		"Ridgeline Commercial Ltd",
		"Developers",
		"Waikato",
		"20th of the month following",
		"ridgelinecommercial.example.com",
		Address("33 Anglesea Street", "Hamilton", "3204"),
		Contact("Sophie", "Lindqvist", "Asset Manager"),
	),
	Party(
		"Kowhai Construction Ltd",
		"Main Contractors",
		"Waikato",
		"20th of the month following",
		"kowhaiconstruction.example.com",
		Address("71 Maui Street", "Hamilton", "3200", "Te Rapa"),
		Contact("Ben", "Carrington", "Contracts Manager"),
	),
	Party(
		"Summit Build Group Ltd",
		"Main Contractors",
		"Wellington",
		"20th of the month following",
		"summitbuild.example.com",
		Address("200 Hutt Road", "Wellington", "5010", "Petone"),
		Contact("Aroha", "Wiremu", "Senior Quantity Surveyor"),
	),
	Party(
		"Pukeko Construction Ltd",
		"Main Contractors",
		"Canterbury",
		"20th of the month following",
		"pukekoconstruction.example.com",
		Address("58 Shakespeare Road", "Christchurch", "8042", "Hornby"),
		Contact("Liam", "Fraser", "Project Manager"),
	),
	Party(
		"Pohutukawa District Council",
		"Councils",
		"Bay of Plenty",
		"Net 30",
		"pohutukawa-dc.example.com",
		Address("1 Civic Square", "Whakatane", "3120"),
		Contact("Rachel", "Ngata", "Property and Facilities Lead"),
	),
	Party(
		"Northbank Industrial Ltd",
		"Commercial",
		"Auckland",
		"20th of the month following",
		"northbank.example.com",
		Address("14 Kiwi Road", "Auckland", "2022", "Wiri"),
		Contact("Michael", "Chen", "Operations Manager"),
	),
)

# Which suppliers carry each stock and bought-in group, main supplier first. A second supplier
# charges a little more; "our usual supplier at the last price" is the first one.
SUPPLIERS_BY_GROUP = {
	"Steel Sections": ("Kaimai Steel Distributors Ltd", "Ranui Steel Merchants Ltd"),
	"Plate": ("Tarawera Plate and Section Ltd", "Brightwater Metals Ltd"),
	"Purlins and Girts": ("Brightwater Metals Ltd", "Ranui Steel Merchants Ltd"),
	"Fasteners": ("Pacific Fasteners Ltd",),
	"Paint and Coatings": ("Tui Protective Coatings Ltd",),
	"Workshop Consumables": ("Tui Protective Coatings Ltd",),
}
SUPPLIERS_BY_ITEM = {
	"GALV-HDG": ("Te Awa Galvanisers Ltd",),
	"SVC-CRANE-25T": ("Hilltop Crane Hire Ltd",),
	"SVC-CRANE-55T": ("Hilltop Crane Hire Ltd",),
}
# The second supplier's price over the main supplier's.
SECOND_SUPPLIER_PREMIUM = 1.06


def item_suppliers() -> list[tuple[str, tuple[str, ...]]]:
	"""(item code, suppliers) for every purchased item, main supplier first."""
	links = []
	for item in ITEMS:
		if not item.is_purchase_item:
			continue
		suppliers = SUPPLIERS_BY_ITEM.get(item.code) or SUPPLIERS_BY_GROUP.get(item.group)
		if suppliers:
			links.append((item.code, suppliers))
	return links


def supplier_prices() -> list[tuple[str, str, float]]:
	"""(item code, supplier, rate) for every supplier link: the supplier price list."""
	rates = {item.code: item.buying_rate for item in ITEMS}
	prices = []
	for code, suppliers in item_suppliers():
		for rank, supplier in enumerate(suppliers):
			rate = rates[code] if rank == 0 else money(rates[code] * SECOND_SUPPLIER_PREMIUM)
			prices.append((code, supplier, rate))
	return prices
