"""Opening stock and reorder levels.

Opening stock is posted as one stock reconciliation dated just before the six months of history
(helpers.HISTORY_DAYS), valued at each item's standard buying price, in the item's own warehouse
(OPENING_STOCK) or on the workshop floor (OPENING_STOCK_ON_FLOOR).

Notes for the transactions package (issue #16):

- The quantities leave enough for normal work, but FAS-M20-60 starts at 900 against a reorder
  level of 500. Consume about 600 of them (work orders for PF-18 and PF-24 frames use 24 each) so it
  ends near 300, below the reorder level, and building 20 PF-18 frames (480 bolts) is then short.
  410UB54 (144 m) and 360UB45 (180 m) also fall short of 20 PF-18 frames (248 m and 376 m) on
  purpose.
- Server-side `set_missing_values` does not apply the default GST template. Code that creates sales
  or purchase documents must set `taxes_and_charges` to "NZ GST 15% - TRS" and then call
  `doc.append_taxes_from_master()` (on an unsaved `frappe.get_doc`, `set_taxes()` added no rows in
  testing), and the seeder should check that the tax on what it creates is not zero. Item rates are
  not fetched server-side either; set `rate` on each row.
- A site that already has a snapshot does not run new seed steps on `up`; run
  `bench --site foreman.localhost foreman-seed` once after the new steps land (it snapshots again).
"""

OPENING_STOCK = {
	# Raw Steel Yard, metres
	"310UB40": 78,
	"360UB45": 180,
	"410UB54": 144,
	"200UB25": 72,
	"250UC73": 48,
	"200UC46": 60,
	"200PFC": 72,
	"150PFC": 48,
	"SHS-100x100x6": 120,
	"SHS-75x75x5": 96,
	"RHS-150x100x6": 72,
	"RHS-200x100x6": 48,
	"Z200-15": 600,
	"Z250-18": 360,
	"C150-15": 420,
	"C200-15": 300,
	# Raw Steel Yard, kilograms
	"PL-10": 2400,
	"PL-12": 1800,
	"PL-16": 1500,
	"PL-20": 1200,
	"PL-CHQ-6": 1200,
	# Consumables Store
	"FAS-M20-60": 900,
	"FAS-M16-50": 600,
	"FAS-M24-80": 240,
	"FAS-M12-40": 2500,
	"FAS-HD-M20": 64,
	"PNT-ZP-PRIMER": 160,
	"PNT-EPOXY-MIO": 120,
	"PNT-PU-TOPCOAT": 100,
	"CON-WELD-WIRE": 180,
	"CON-GRIT": 800,
	"CON-CUT-DISC": 150,
}

# Cut lengths already issued to the workshop floor, in Fabrication WIP.
OPENING_STOCK_ON_FLOOR = {"310UB40": 18}
FLOOR_WAREHOUSE = "Fabrication WIP"

# Item code: (reorder level, reorder quantity), all in Consumables Store.
REORDER_LEVELS = {
	"FAS-M20-60": (500, 2000),
	"FAS-M12-40": (1000, 5000),
	"PNT-ZP-PRIMER": (40, 120),
	"CON-WELD-WIRE": (60, 150),
}
REORDER_WAREHOUSE = "Consumables Store"
