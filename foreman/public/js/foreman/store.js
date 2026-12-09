// The panel's reactive state and its conversations with the server. The rules for changing the
// conversation live in turns.js; this file adds Vue, Frappe and the browser.

import { reactive } from "vue";
import * as turns from "./turns.js";
import { page_context } from "./routes.js";

export const EVENT_NAME = "foreman_event";
const API = "foreman.api.";
const WATCHDOG_MS = 1000;
// Reloading the conversation more often than this in a row means something else is wrong.
const MAX_RESYNC_ATTEMPTS = 3;

export const state = reactive(turns.make_state());

// What is not the conversation: the page the user is on, starter prompts and layout.
export const ui = reactive({
	page: null,
	page_label: null,
	page_removed: false,
	prompts: null,
	prompts_for: null,
	last_prompt: "",
	wide: false,
	// A clock for "still working", ticked by the watchdog.
	now: Date.now(),
});

const messages = {
	send_failed: () => __("Couldn't send your message. Try again."),
	stalled: () => __("No reply yet. Check your connection and try again."),
	new_conversation: () => __("New conversation started."),
};

let ref_counter = 0;

function new_client_ref() {
	ref_counter += 1;
	const random = Math.random().toString(36).slice(2, 8);
	return `fm-${Date.now().toString(36)}-${ref_counter}-${random}`;
}

// ---------------------------------------------------------------------------------------------
// Remembered per user in this browser

function storage_key(name) {
	return `foreman:${name}:${frappe.session.user}`;
}

function remember(name, value) {
	try {
		if (value === null || value === undefined || value === false) {
			localStorage.removeItem(storage_key(name));
		} else {
			localStorage.setItem(storage_key(name), String(value));
		}
	} catch {
		// Storage can be full or blocked; the panel works without it.
	}
}

function recall(name) {
	try {
		return localStorage.getItem(storage_key(name));
	} catch {
		return null;
	}
}

// ---------------------------------------------------------------------------------------------
// Server calls

function call(method, args, type) {
	return new Promise((resolve, reject) => {
		frappe
			.call({ method: API + method, type, args })
			.then((r) => resolve(r && r.message), reject);
	});
}

function set_session(session) {
	if (session && session !== state.session) state.session = session;
	remember("session", state.session);
}

let resync_attempts = 0;

// Rebuild the conversation from get_session (contracts section 4, "Ordering and recovery").
export function resync({ from_watchdog = false } = {}) {
	if (!state.session || state.syncing) return Promise.resolve();
	const session = state.session;
	turns.begin_sync(state);
	return call("get_session", { session }, "GET").then(
		(payload) => {
			if (state.session !== session) {
				// The user started another conversation meanwhile.
				turns.end_sync_failed(state, Date.now());
				return;
			}
			const result = turns.load_session(state, payload, Date.now());
			if (result === "not_found") {
				remember("session", null);
				load_prompts();
			}
			if (result === "gap" && resync_attempts < MAX_RESYNC_ATTEMPTS) {
				resync_attempts += 1;
				return resync();
			}
			resync_attempts = 0;
		},
		() => {
			const result = turns.end_sync_failed(state, Date.now());
			if (from_watchdog) turns.mark_stalled(state, Date.now(), messages.stalled());
			else if (result === "gap") turns.mark_stalled(state, Date.now(), messages.stalled());
		}
	);
}

export function on_event(event) {
	if (turns.apply_event(state, event, Date.now()) === "gap") resync();
}

function stop_turn(turn_id) {
	call("stop_turn", { turn: turn_id }, "POST").catch(() => {});
}

function post_message(turn, args) {
	// Left out until there is one: form encoding would send null as an empty string.
	if (state.session) args.session = state.session;
	return call("send_message", args, "POST").then(
		(response) => {
			const outcome = turns.accept_response(state, turn, response, Date.now());
			if (response && response.ok) set_session(response.session);
			if (outcome.stop && turn.turn) stop_turn(turn.turn);
			if (outcome.resync) resync();
		},
		() => turns.fail_send(state, turn, messages.send_failed())
	);
}

export function send(text) {
	const clean = (text || "").trim();
	if (!clean || turns.is_busy(state) || state.closed) return false;
	const page = ui.page_removed ? null : ui.page;
	const turn = turns.add_local_turn(state, {
		text: clean,
		client_ref: new_client_ref(),
		page,
		now: Date.now(),
	});
	ui.last_prompt = clean;
	// The chip comes back for the next message.
	ui.page_removed = false;
	const args = { text: clean, client_ref: turn.client_ref };
	if (page) args.page = JSON.stringify(page);
	post_message(turn, args);
	return true;
}

export function retry(turn) {
	if (turns.is_busy(state)) return;
	const args = turns.start_retry(state, turn, { client_ref: new_client_ref(), now: Date.now() });
	if (args) post_message(turn, args);
}

// Send again a message that never reached the server.
export function resend(turn) {
	if (turns.is_busy(state)) return;
	const index = state.turns.indexOf(turn);
	if (index !== -1) state.turns.splice(index, 1);
	send(turn.user_text);
}

export function stop() {
	const turn = turns.active_turn(state);
	const turn_id = turns.request_stop(state, turn);
	if (turn_id) stop_turn(turn_id);
}

export function new_conversation() {
	turns.new_conversation(state);
	remember("session", null);
	turns.announce(state, messages.new_conversation());
	load_prompts();
}

// ---------------------------------------------------------------------------------------------
// The page the user is on

function page_title(page, route) {
	if (page.view === "workspace") return route[1] ? String(route[1]) : null;
	if (page.view !== "form") return page.doctype || null;
	const frm = window.cur_frm;
	if (frm && frm.doctype === page.doctype && frm.docname === page.docname && frm.doc) {
		try {
			const title = frm.get_title ? frm.get_title() : null;
			if (title) return String(title);
		} catch {
			// Fall back to the record's name.
		}
	}
	return page.docname;
}

export function update_page() {
	const route = typeof frappe.get_route === "function" ? frappe.get_route() : [];
	const page = page_context(route, window.location.pathname);
	const changed = JSON.stringify(page) !== JSON.stringify(ui.page);
	ui.page = page;
	ui.page_label = page.view === "other" ? null : page_title(page, route || []);
	if (changed) {
		ui.page_removed = false;
		if (!state.turns.length) load_prompts();
	}
}

export function remove_page() {
	ui.page_removed = true;
	ui.prompts_for = null;
	if (!state.turns.length) load_prompts();
}

export function load_prompts() {
	const page = ui.page_removed ? null : ui.page;
	const key = JSON.stringify(page);
	if (ui.prompts_for === key) return;
	ui.prompts_for = key;
	const args = page ? { page: JSON.stringify(page) } : {};
	call("get_starter_prompts", args, "GET").then(
		(r) => {
			if (ui.prompts_for === key) ui.prompts = (r && r.ok && r.prompts) || [];
		},
		() => {
			if (ui.prompts_for === key) ui.prompts = [];
		}
	);
}

// ---------------------------------------------------------------------------------------------
// Start-up

export function set_wide(wide) {
	ui.wide = wide;
	remember("wide", wide ? "1" : null);
}

// Called each time the panel opens: pick up the remembered conversation and bring it up to date.
export function on_open() {
	update_page();
	if (!state.session) {
		const remembered = recall("session");
		if (remembered) state.session = remembered;
	}
	if (state.session) resync();
	if (!state.turns.length) load_prompts();
}

let watchdog = null;

export function start() {
	ui.wide = recall("wide") === "1";
	frappe.realtime.on(EVENT_NAME, on_event);
	// After a dropped connection the panel may have missed events.
	const socket = frappe.realtime.socket;
	if (socket && typeof socket.on === "function") {
		let connected_once = socket.connected;
		socket.on("connect", () => {
			if (connected_once) resync();
			connected_once = true;
		});
	}
	if (window.$) $(document).on("page-change", () => setTimeout(update_page, 0));
	watchdog = setInterval(() => {
		ui.now = Date.now();
		if (turns.needs_resync(state, ui.now)) resync({ from_watchdog: true });
	}, WATCHDOG_MS);
}

export function stop_watchdog() {
	clearInterval(watchdog);
}
