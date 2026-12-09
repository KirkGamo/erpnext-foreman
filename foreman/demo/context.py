"""What every seed step needs to know about the run. No Frappe imports."""

from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from foreman.demo.data.company import ABBR, COMPANY, TIME_ZONE
from foreman.demo.helpers import HISTORY_DAYS, days_ago, with_abbr


def today_in_new_zealand() -> date:
	# Read the clock in the company's zone directly: before setup the site has no time zone yet.
	return datetime.now(ZoneInfo(TIME_ZONE)).date()


@dataclass(frozen=True)
class SeedContext:
	today: date = field(default_factory=today_in_new_zealand)
	company: str = COMPANY
	abbr: str = ABBR

	@property
	def opening_date(self) -> date:
		"""The day opening stock is posted: one day before the history starts."""
		return days_ago(self.today, HISTORY_DAYS + 1)

	def named(self, name: str) -> str:
		"""A company-owned record's full name, e.g. "Raw Steel Yard - TRS"."""
		return with_abbr(name, self.abbr)
