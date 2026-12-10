// The full page's list of the user's conversations (list_sessions, docs/contracts.md 5.3), without
// Vue or Frappe, so it runs under Node's test runner. FullPage.vue makes `state` reactive and
// hands in Frappe's `call`.

import { local_datetime, readable_date, expiry_time } from "./docket.js";
import { __ } from "./text.js";

export const PAGE_LENGTH = 20;
// list_sessions returns at most this many rows a call.
export const MAX_PAGE_LENGTH = 50;

export function make_list_state() {
	return {
		rows: [],
		// Another page exists after the rows loaded so far.
		more: false,
		loading: false,
		// The first answer has arrived.
		loaded: false,
		failed: false,
	};
}

function valid_row(row) {
	return Boolean(row && typeof row.session === "string" && row.session);
}

// The rows a page brings, placed at `start`. Rows loaded earlier that the page does not bring
// keep their order after it (they slid down when another conversation had a newer message), and
// a conversation appears only once, where the server put it now.
export function merge_rows(existing, incoming, start) {
	const fresh = (incoming || []).filter(valid_row);
	const ids = new Set(fresh.map((row) => row.session));
	const before = existing.slice(0, start).filter((row) => !ids.has(row.session));
	const after = existing.slice(start).filter((row) => !ids.has(row.session));
	const seen = new Set();
	return [...before, ...fresh, ...after].filter((row) => {
		if (seen.has(row.session)) return false;
		seen.add(row.session);
		return true;
	});
}

// deps:
//   state  make_list_state(), reactive in Desk
//   call   (method, args, type) => Promise of the method's message
export function make_session_list({ state, call }) {
	// A refresh makes any page still on its way out of date.
	let generation = 0;
	// A next page is on its way; a refresh that overtakes it asks for it again afterwards, since
	// nothing else would (the "Show more" button never left the screen, so it is not seen again).
	let paging = false;
	// That page was overtaken and is still wanted, until a refresh succeeds.
	let resume = false;

	function request(start, page_length) {
		return call("list_sessions", { start, page_length }, "GET");
	}

	function load_more() {
		if (state.loading || (state.loaded && !state.more)) return Promise.resolve(false);
		const mine = generation;
		const start = state.rows.length;
		state.loading = true;
		paging = true;
		return request(start, PAGE_LENGTH).then(
			(answer) => {
				if (mine !== generation) return false;
				paging = false;
				state.loading = false;
				if (!answer || answer.ok !== true) {
					state.failed = true;
					return false;
				}
				state.rows = merge_rows(state.rows, answer.sessions, start);
				state.more = Boolean(answer.more);
				state.loaded = true;
				state.failed = false;
				return true;
			},
			() => {
				if (mine !== generation) return false;
				paging = false;
				state.loading = false;
				state.failed = true;
				return false;
			}
		);
	}

	// Bring the top of the list up to date, as far down as it was loaded (to the most one call
	// returns), after a message is sent or answered or a proposal is decided.
	function refresh() {
		generation += 1;
		const mine = generation;
		if (paging) resume = true;
		paging = false;
		const length = Math.min(MAX_PAGE_LENGTH, Math.max(PAGE_LENGTH, state.rows.length));
		state.loading = true;
		return request(0, length).then(
			(answer) => {
				if (mine !== generation) return false;
				state.loading = false;
				if (!answer || answer.ok !== true) {
					state.failed = true;
					return false;
				}
				// The top is the server's; rows loaded further down stay below it.
				const loaded = state.rows.length;
				state.rows = merge_rows(state.rows, answer.sessions, 0);
				if (loaded <= length) state.more = Boolean(answer.more);
				state.loaded = true;
				state.failed = false;
				if (!resume) return true;
				resume = false;
				return state.more ? load_more().then(() => true) : true;
			},
			() => {
				if (mine !== generation) return false;
				state.loading = false;
				state.failed = true;
				return false;
			}
		);
	}

	return { load_more, refresh };
}

// ---------------------------------------------------------------------------------------------
// How a row reads

export function row_title(row) {
	const title =
		row && typeof row.title === "string" ? row.title.replace(/\s+/g, " ").trim() : "";
	return title || __("Untitled conversation");
}

// The local calendar date of an ISO time in `time_zone`, as "YYYY-MM-DD", or null.
function local_date(iso, time_zone) {
	const local = local_datetime(iso, time_zone);
	return local ? local.slice(0, 10) : null;
}

function day_before(date) {
	const [year, month, day] = date.split("-").map(Number);
	const before = new Date(Date.UTC(year, month - 1, day - 1));
	return before.toISOString().slice(0, 10);
}

// "today", "yesterday" or "earlier", in the user's time zone.
export function day_group(iso, now, time_zone) {
	const day = local_date(iso, time_zone);
	const today = local_date(new Date(now).toISOString(), time_zone);
	if (!day || !today) return "earlier";
	if (day === today) return "today";
	if (day === day_before(today)) return "yesterday";
	return "earlier";
}

export const GROUP_LABELS = {
	today: () => __("Today"),
	yesterday: () => __("Yesterday"),
	earlier: () => __("Earlier"),
};

// Rows in runs of the same day group, in the order given (newest first).
export function group_rows(rows, now, time_zone) {
	const groups = [];
	for (const row of rows) {
		const key = day_group(row.last_message_at, now, time_zone);
		const last = groups[groups.length - 1];
		if (last && last.key === key) last.rows.push(row);
		else groups.push({ key, label: GROUP_LABELS[key](), rows: [row] });
	}
	return groups;
}

// When the conversation was last active, in plain words: "Just now", "5 min ago", "2:14 pm" for
// today and yesterday (the group heading says which), "7 Dec" this year, "7 Dec 2025" before.
export function last_active(iso, now, time_zone) {
	const at = Date.parse(iso || "");
	if (!Number.isFinite(at)) return "";
	const minutes = Math.floor((now - at) / 60000);
	const group = day_group(iso, now, time_zone);
	if (group === "today" && minutes < 1) return __("Just now");
	if (group === "today" && minutes < 60) return __("{0} min ago", [minutes]);
	if (group !== "earlier") return expiry_time(iso, time_zone);
	const day = local_date(iso, time_zone);
	const this_year = local_date(new Date(now).toISOString(), time_zone).slice(0, 4);
	const full = readable_date(day);
	return day.slice(0, 4) === this_year ? full.replace(/ \d{4}$/, "") : full;
}

// The quiet markers on a row, each a word with an ERPNext indicator colour.
export function row_markers(row) {
	const markers = [];
	if (row && row.pending_actions > 0) {
		markers.push({ key: "pending", colour: "amber", text: __("Waiting for sign-off") });
	}
	if (row && row.closed_reason) {
		markers.push({ key: "closed", colour: "gray", text: __("Closed") });
	}
	return markers;
}
