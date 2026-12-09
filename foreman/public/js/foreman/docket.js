// What a docket shows for a proposal (docs/contracts.md section 4.1; PLAN section 8a): its tag,
// the words on its buttons and receipt, and its figures. Plain functions, so they can be tested
// without Vue or Desk; the formatters are handed in.

import { doc_route } from "./routes.js";
import { is_draft } from "./turns.js";
import { __ } from "./text.js";

// The paint-marker tag in the docket's header.
export function docket_tag(status, action) {
	switch (status) {
		case "executed":
			return (action.doc && action.doc.name) || __("Done");
		case "failed":
			return __("Not created");
		case "expired":
			return __("Expired");
	}
	return __("Proposal");
}

// Accessible names carry the record type (PLAN 8a, Accessibility).
export function docket_labels(action) {
	const noun = action.noun || __("proposal");
	const name = (action.doc && action.doc.name) || "";
	const draft = is_draft(action);
	return {
		primary: action.primary_label || __("Create {0}", [noun]),
		change: __("Change {0}", [noun]),
		discard: __("Discard {0} proposal", [noun]),
		receipt: action.done_label || __("Created"),
		undo: draft ? __("Discard draft") : __("Delete {0}", [noun]),
		undo_label: draft
			? __("Discard draft {0} {1}", [noun, name]).trim()
			: __("Delete {0} {1}", [noun, name]).trim(),
	};
}

// The document chip on the receipt: the written draft, or the record a comment went on.
export function receipt_chip(action, pill_colour) {
	const ref = action.doc;
	const route = doc_route(ref);
	if (!route) return null;
	return {
		route,
		doctype: ref.doctype,
		name: ref.name,
		title: ref.title || null,
		status: ref.status || null,
		colour: pill_colour(ref.indicator),
	};
}

// A field value as text, with the link for a `doc` value.
export function field_view(field, format_date) {
	const value = field.value;
	if (field.type === "doc" && value && typeof value === "object") {
		return {
			text: value.title || value.name || "",
			route: doc_route(value),
			number: false,
		};
	}
	if (field.type === "date") return { text: format_date(value), route: null, number: true };
	return {
		text: value === null || value === undefined ? "" : String(value),
		route: null,
		number: false,
	};
}

// One cell of the items table; `sub` is the code shown beneath the item's name.
export function cell_view(column, row, formats) {
	const value = row[column.key];
	let text;
	if (column.type === "currency") text = formats.money(value);
	else if (column.type === "number") {
		const unit = column.unit_key ? row[column.unit_key] : "";
		text = formats.number(value) + (unit ? ` ${unit}` : "");
	} else if (column.type === "date") text = formats.date(value);
	else text = value === null || value === undefined ? "" : String(value);
	const sub = column.sub_key && row[column.sub_key] ? String(row[column.sub_key]) : null;
	return { text, sub, number: column.type !== "text" };
}

// An ISO time as "YYYY-MM-DD HH:mm:ss" in `time_zone` (the user's ERPNext time zone; the
// browser's when none is given), the shape Desk's date formatter takes; null when it does not parse.
export function local_datetime(iso, time_zone) {
	const at = new Date(iso);
	if (!iso || Number.isNaN(at.getTime())) return null;
	let parts;
	try {
		parts = new Intl.DateTimeFormat("en-GB", {
			timeZone: time_zone || undefined,
			year: "numeric",
			month: "2-digit",
			day: "2-digit",
			hour: "2-digit",
			minute: "2-digit",
			second: "2-digit",
			hourCycle: "h23",
		}).formatToParts(at);
	} catch {
		// An unknown zone name: fall back to the browser's.
		return time_zone ? local_datetime(iso, null) : null;
	}
	const part = (type) => parts.find((p) => p.type === type).value;
	return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}:${part("second")}`;
}
