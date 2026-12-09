"""Frappe stores Datetime fields as naive times in the system time zone; the agent works in aware UTC."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import frappe


def utcnow() -> datetime:
	return datetime.now(UTC)


def _zone() -> ZoneInfo:
	return ZoneInfo(frappe.utils.get_system_timezone())


def to_db(moment: datetime) -> datetime:
	return moment.astimezone(_zone()).replace(tzinfo=None)


def from_db(value: datetime | str | None) -> datetime | None:
	if not value:
		return None
	moment = frappe.utils.get_datetime(value)
	if moment.tzinfo is None:
		moment = moment.replace(tzinfo=_zone())
	return moment.astimezone(UTC)
