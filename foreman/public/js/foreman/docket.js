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
		case "superseded":
			return __("Replaced");
	}
	return __("Proposal");
}

// Accessible names carry the record type (PLAN 8a, Accessibility).
export function docket_labels(action) {
	const noun = action.noun || __("proposal");
	const name = (action.doc && action.doc.name) || action.draft_name || "";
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

// One cell of the items table. `sub` is the code shown beneath the item's name, and `place` the
// line's warehouse beneath that, when the lines go to different places.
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
	const place = column.place_key && row[column.place_key] ? String(row[column.place_key]) : null;
	return { text, sub, place, number: column.type !== "text" };
}

// A decision's answer did not arrive. The request may have reached ERPNext before the connection
// dropped, so this says what is not known rather than that nothing changed. It names what the
// action makes: "the draft purchase order", "the task", "the comment".
export function lost_answer_text(kind, action) {
	const comment = Boolean(action && action.doctype === "Comment");
	const noun = (action && action.noun) || __("document");
	const draft = !action || is_draft_action(action);
	const thing = comment ? __("comment") : draft ? __("draft {0}", [noun]) : noun;
	if (kind === "confirm") {
		if (comment)
			return __(
				"Couldn't reach ERPNext, so it's not certain the comment was added. Try again: signing off twice adds only one comment."
			);
		return __(
			"Couldn't reach ERPNext, so it's not certain the {0} was created. Try again: signing off twice creates only one {0}.",
			[thing]
		);
	}
	if (kind === "discard_draft") {
		const verb = draft && !comment ? __("discarded") : __("deleted");
		return __("Couldn't reach ERPNext, so it's not certain the {0} was {1}. Try again.", [
			thing,
			verb,
		]);
	}
	return __(
		"Couldn't reach ERPNext, so it's not certain the proposal was discarded. Try again."
	);
}

// A draft document still needs submitting in ERPNext; a task or comment is written as it is. The
// server says which on the action, and the document's status says so once it exists.
function is_draft_action(action) {
	if (typeof action.draft === "boolean") return action.draft;
	return Boolean(action.doc && action.doc.status === "Draft");
}

// Everything the docket body shows, as text, from the server's action: fields, the lines table,
// totals, and the assumed, note and warning lists. `formats` holds money, number and date.
export function docket_view(action, formats) {
	const columns = (action.items && action.items.columns) || [];
	const rows = (action.items && action.items.rows) || [];
	const list = (value) =>
		Array.isArray(value) ? value.filter((v) => typeof v === "string") : [];
	return {
		fields: (action.fields || []).map((field) => ({
			label: field.label,
			view: field_view(field, formats.date),
		})),
		columns,
		rows: rows.map((row) => columns.map((column) => cell_view(column, row, formats))),
		totals: (action.totals || []).map((total) => ({
			label: total.label,
			emphasis: Boolean(total.emphasis),
			text:
				total.type === "currency"
					? formats.money(total.value)
					: formats.number(total.value),
		})),
		assumptions: list(action.assumptions),
		notes: list(action.notes),
		warnings: list(action.warnings),
	};
}

const MONTHS = [
	"Jan",
	"Feb",
	"Mar",
	"Apr",
	"May",
	"Jun",
	"Jul",
	"Aug",
	"Sep",
	"Oct",
	"Nov",
	"Dec",
];

// A date-only value ("2026-12-12") as people read it on a docket: "12 Dec 2026". The month names
// go through __ so a translation can change them.
export function readable_date(value) {
	const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ""));
	if (!match) return value ? String(value) : "";
	const month = MONTHS[Number(match[2]) - 1];
	if (!month) return String(value);
	return `${Number(match[3])} ${__(month)} ${match[1]}`;
}

// The time a proposal expires, in the user's time zone: "2:44 pm". Empty when it does not parse.
export function expiry_time(iso, time_zone) {
	const at = new Date(iso);
	if (!iso || Number.isNaN(at.getTime())) return "";
	let parts;
	try {
		parts = new Intl.DateTimeFormat("en-GB", {
			timeZone: time_zone || undefined,
			hour: "numeric",
			minute: "2-digit",
			hourCycle: "h23",
		}).formatToParts(at);
	} catch {
		return time_zone ? expiry_time(iso, null) : "";
	}
	const hour = Number(parts.find((p) => p.type === "hour").value);
	const minute = parts.find((p) => p.type === "minute").value;
	const suffix = hour < 12 ? __("am") : __("pm");
	return `${hour % 12 || 12}:${minute} ${suffix}`;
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
