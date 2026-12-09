// What the activity line shows (docs/contracts.md section 4, "Display rules"). Plain functions.

import { __ } from "./text.js";
import { safe_desk_route } from "./routes.js";

// "interrupted": the turn ended while the tool was still running (failed, stopped, timed out or
// recovered from get_session that way). It keeps its label and loses the spinner.
const FINISHED = new Set(["done", "error", "interrupted"]);

function words(entry) {
	return entry.summary || entry.label;
}

// Insert or replace an entry by its call_id; a running entry is replaced when it finishes.
export function upsert_entry(entries, event) {
	const entry = {
		call_id: event.call_id,
		state: event.state,
		label: event.label || "",
		summary: event.summary || "",
		trace: event.trace || null,
		refs: Array.isArray(event.refs) ? event.refs : [],
	};
	const index = entries.findIndex((existing) => existing.call_id === entry.call_id);
	if (index === -1) entries.push(entry);
	else entries.splice(index, 1, entry);
	return entries;
}

// A turn that has ended has nothing running any more.
export function settle_entries(entries) {
	for (const entry of entries || []) {
		if (entry.state === "running") entry.state = "interrupted";
	}
	return entries;
}

// The collapsed line. While a tool runs it shows that tool's label. Once tools have finished it
// shows the last finished entry's summary, plus "and N more" when there were several.
export function collapsed_line(entries) {
	const list = entries || [];
	const running = list.filter((entry) => entry.state === "running").pop();
	if (running) return { running: true, label: running.label, error: false, expandable: false };

	const finished = list.filter((entry) => FINISHED.has(entry.state));
	if (!finished.length) return null;
	const last = finished[finished.length - 1];
	const more = finished.length - 1;
	return {
		running: false,
		label: more ? __("{0} and {1} more", [words(last), more]) : words(last),
		error: last.state === "error",
		expandable: more > 0 || finished.some((entry) => Boolean(entry.trace)),
	};
}

function count_text(trace, format_number) {
	const rows = trace.row_count;
	if (typeof rows !== "number") return null;
	const total = trace.total_count;
	if (typeof total === "number") {
		return __("{0} of {1}", [format_number(rows), format_number(total)]);
	}
	return format_number(rows);
}

// The expanded trace: one entry per finished tool, with what it read.
export function trace_entries(entries, format_number = String) {
	return (entries || [])
		.filter((entry) => FINISHED.has(entry.state))
		.map((entry) => {
			const trace = entry.trace || null;
			return {
				call_id: entry.call_id,
				summary: words(entry),
				error: entry.state === "error",
				record_type: trace ? trace.doctype || trace.report || null : null,
				filters: trace && Array.isArray(trace.filters) ? trace.filters : [],
				rows: trace ? count_text(trace, format_number) : null,
				route: trace ? safe_desk_route(trace.list_route) : null,
			};
		});
}

// The one "Open in list view" link under an answer: the last entry that has a route.
export function last_route(entries) {
	let route = null;
	for (const entry of entries || []) {
		const candidate = entry.trace ? safe_desk_route(entry.trace.list_route) : null;
		if (candidate) route = candidate;
	}
	return route;
}
