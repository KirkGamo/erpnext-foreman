// The panel's reactive state, wired to Frappe and the browser. The conversation with the server is
// in client.js and its rules in turns.js; this file adds Vue, Frappe, storage and the page.

import { reactive, watch } from "vue";
import * as turns from "./turns.js";
import { make_client } from "./client.js";
import { lost_answer_text } from "./docket.js";
import { return_key, return_path } from "./routes.js";
import { route_state } from "./full_page.js";
import { carry_draft } from "./drafts.js";
import * as layout from "./layout.js";
import * as prompts from "./prompts.js";

export const EVENT_NAME = "foreman_event";
const API = "foreman.api.";
const WATCHDOG_MS = 1000;

export const state = reactive(turns.make_state());

// Text typed but not sent, per conversation (drafts.js), shared by the drawer and the full page.
export const drafts = reactive({});

// Run as the id is set, before any component sees it: when the server names a new conversation
// its first message is on screen, which tells it apart from opening another conversation (that
// clears the screen first).
watch(
	() => state.session,
	(to, from) => carry_draft(drafts, from, to, state.turns.length > 0),
	{ flush: "sync" }
);

// What is not the conversation: the page the user is on, starter prompts and layout.
export const ui = reactive({
	page: null,
	page_label: null,
	page_removed: false,
	prompts: null,
	prompts_for: null,
	prompts_status: null,
	last_prompt: "",
	// The drawer width the user chose with its handle, or null for the default (layout.js).
	width: null,
	// The full-page view is on screen, and the conversation its URL names.
	full_page: false,
	route_session: null,
	// Open the drawer once the user has gone back from the full page.
	reopen_drawer: false,
	// A clock for "still working", ticked by the watchdog.
	now: Date.now(),
});

const messages = {
	send_failed: () => __("Couldn't send your message. Try again."),
	stalled: () => __("No reply yet. Check your connection and try again."),
	new_conversation: () => __("New conversation started."),
	action_failed: lost_answer_text,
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

const storage = {
	get(name) {
		try {
			return localStorage.getItem(storage_key(name));
		} catch {
			return null;
		}
	},
	set(name, value) {
		try {
			if (value === null || value === undefined || value === false) {
				localStorage.removeItem(storage_key(name));
			} else {
				localStorage.setItem(storage_key(name), String(value));
			}
		} catch {
			// Storage can be full or blocked; the panel works without it.
		}
	},
};

function call(method, args, type) {
	return new Promise((resolve, reject) => {
		frappe
			.call({ method: API + method, type, args })
			.then((r) => resolve(r && r.message), reject);
	});
}

const client = make_client({
	state,
	call,
	storage,
	now: () => Date.now(),
	new_ref: new_client_ref,
	messages,
	on_reset: () => load_prompts(),
});

export const resync = client.resync;
export const retry = client.retry;
export const resend = client.resend;
export const stop = client.stop;
export const confirm_action = client.confirm;
export const discard_action = client.discard;
export const discard_draft = client.discard_draft;

// The drawer, opening with nothing loaded, takes up the conversation the user's other tab
// remembered. The full page shows the conversation its URL names, or a new one, never another
// tab's in its place.
function joins_other_tabs() {
	return !ui.full_page;
}

export function send(text) {
	if (turns.is_busy(state) || state.closed || !(text || "").trim()) return false;
	if (client.has_other_tab_conversation({ join: joins_other_tabs() })) {
		ask(text);
		return true;
	}
	const page = ui.page_removed ? null : ui.page;
	client.send(text, page);
	ui.last_prompt = text.trim();
	// The chip comes back for the next message.
	ui.page_removed = false;
	return true;
}

// A prompt from outside the panel. While a turn is still running it waits in the composer
// instead, and the panel says so.
export function ask(text) {
	const page = ui.page_removed ? null : ui.page;
	return client.ask(text, page, { join: joins_other_tabs() }).then((outcome) => {
		if (outcome === "sent") {
			ui.last_prompt = text.trim();
			ui.page_removed = false;
		} else {
			state.restore_draft = text;
			turns.announce(
				state,
				__("Foreman is still answering. Your question is in the message box to send next.")
			);
		}
		return outcome;
	});
}

export function new_conversation() {
	client.new_conversation();
	load_prompts();
}

// Show one of the user's conversations (the full page). Resolves "not_found" when it is gone or
// is not theirs; the conversation shown before stays.
export function open_session(session) {
	return client.open_session(session).then((result) => {
		if (!state.turns.length) load_prompts();
		return result;
	});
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
	const now = route_state(route, window.location.pathname);
	ui.full_page = now.full_page;
	ui.route_session = now.route_session;
	const page = now.page;
	const changed = JSON.stringify(page) !== JSON.stringify(ui.page);
	ui.page = page;
	ui.page_label = !page || page.view === "other" ? null : page_title(page, route || []);
	if (changed) {
		ui.page_removed = false;
		if (!state.turns.length) load_prompts();
	}
}

export function remove_page() {
	ui.page_removed = true;
	prompts.forget_prompts(ui);
	if (!state.turns.length) load_prompts();
}

export function load_prompts() {
	const page = ui.page_removed ? null : ui.page;
	const key = prompts.prompts_key(page);
	if (!prompts.needs_prompts(ui, key, state.turns.length > 0)) return;
	prompts.begin_prompts(ui, key);
	const args = page ? { page: JSON.stringify(page) } : {};
	call("get_starter_prompts", args, "GET").then(
		(r) => prompts.settle_prompts(ui, key, r),
		() => prompts.settle_prompts(ui, key, null)
	);
}

// ---------------------------------------------------------------------------------------------
// Start-up

// The drawer's width, remembered per user in this browser: the width suits the screen it was
// chosen on, so another computer keeps its own. null goes back to the default.
// While the handle is dragged the width is only stored when the drag ends.
export function set_width(width, { remember = true } = {}) {
	ui.width = layout.clamp_width(width);
	if (remember) storage.set("width", ui.width);
}

export function drawer_width() {
	return layout.drawer_width(ui.width, window.innerWidth);
}

// The conversation is on screen in the drawer or on the full page.
export function is_visible() {
	return state.open || ui.full_page;
}

// Called each time the panel opens: pick up the remembered conversation and bring it up to date.
export function on_open() {
	update_page();
	client.recover();
	if (!state.turns.length) load_prompts();
}

// Called each time the full page is shown: the conversation its URL names, or else the one the
// drawer had. Resolves "not_found" for a link to a conversation that is gone or not the user's.
export function on_page_show() {
	update_page();
	const shown = ui.route_session
		? open_session(ui.route_session)
		: client.recover({ join: false });
	if (!state.turns.length) load_prompts();
	return shown;
}

// Back from the full page to where the user was (foreman.bundle.js keeps the path), with this
// conversation in the drawer.
export function leave_page() {
	let path = null;
	try {
		path = return_path(sessionStorage.getItem(return_key(frappe.session.user)));
	} catch {
		// Without storage the user goes to the Desk home.
	}
	ui.reopen_drawer = true;
	return frappe.set_route(path || "/desk");
}

let watchdog = null;
let stop_watching = null;

// The clock runs only while the conversation is on screen and a turn is waiting on the server.
function set_watchdog(running) {
	if (running && !watchdog) {
		ui.now = Date.now();
		watchdog = setInterval(() => {
			ui.now = Date.now();
			client.tick();
		}, WATCHDOG_MS);
	} else if (!running && watchdog) {
		clearInterval(watchdog);
		watchdog = null;
	}
}

let started = false;

export function start() {
	if (started) return;
	started = true;
	ui.width = layout.migrate_wide(storage.get("wide"), storage.get("width"));
	if (storage.get("wide")) {
		// The header's old "Wider panel" toggle, now the widest the handle allows.
		storage.set("wide", null);
		storage.set("width", ui.width);
	}
	frappe.realtime.on(EVENT_NAME, client.on_event);
	// After a dropped connection the panel may have missed events.
	const socket = frappe.realtime.socket;
	if (socket && typeof socket.on === "function") {
		let connected_once = socket.connected;
		socket.on("connect", () => {
			if (connected_once && is_visible()) client.recover({ join: joins_other_tabs() });
			connected_once = true;
		});
	}
	if (window.$) $(document).on("page-change", () => setTimeout(update_page, 0));
	update_page();
	// The panel can empty without passing through here (a remembered conversation that is gone,
	// another one opened that has no turns yet), and the page may have changed while it was full.
	watch(
		() => state.turns.length === 0,
		(empty) => empty && load_prompts()
	);
	stop_watching = watch(
		() => is_visible() && turns.is_busy(state),
		(running) => set_watchdog(running),
		{ immediate: true }
	);
}

export function stop_watchdog() {
	if (stop_watching) stop_watching();
	set_watchdog(false);
}
