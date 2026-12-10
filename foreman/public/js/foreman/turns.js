// How the panel's conversation state changes: sends and their responses, `foreman_event` payloads
// (docs/contracts.md section 4), recovery from `get_session` (section 5.2) and the client's own
// watchdog. Plain functions over a plain state object, with no Vue or Frappe imports, so they can
// be tested on their own.

import { settle_entries, upsert_entry } from "./activity.js";
import { plain_text } from "./markdown.js";
import { __ } from "./text.js";

export const EVENT_VERSION = 1;

// After this much silence on a running turn the panel asks the server where the turn is, rather
// than declaring it failed. The model can take 25 seconds before its first word, and every
// activity event resets the clock. The server itself gives up on a turn after its timeout.
export const RESYNC_AFTER_MS = 45000;
// After this much silence the activity line says Foreman is still working.
export const QUIET_AFTER_MS = 8000;
// Longest text the status region reads out.
const ANNOUNCE_LIMIT = 200;

const OPEN = new Set(["sending", "running"]);
const ENDED = new Set(["completed", "failed", "rejected"]);

export function make_state() {
	return {
		open: false,
		// The conversation shown, and why it can take no more messages ({ code, message }).
		session: null,
		closed: null,
		turns: [],
		// The status region: its text, and a counter so the same words can be read out again.
		announcement: "",
		announcements: 0,
		// A get_session request is in flight; events that arrive meanwhile wait in the buffer.
		syncing: false,
		buffer: [],
		// A rejection about the text itself, shown by the composer, and text to put back in it.
		composer_error: null,
		restore_draft: null,
		// Server time minus browser time, from get_session's server_now, for proposal expiry.
		clock_offset: 0,
		// Per action id: the decision on its way to the server ("confirm", "discard" or
		// "discard_draft"), and a refusal to show on the docket.
		action_requests: {},
		action_errors: {},
	};
}

function make_turn(fields) {
	return {
		// Stable for the life of the entry, through a retry, so the list does not redraw it.
		key: fields.client_ref || fields.turn,
		client_ref: null,
		turn: null,
		retry_of: null,
		user_text: "",
		page: null,
		// sending: waiting for the server to accept it; running; then completed, failed (the turn
		// ended early) or rejected (the server refused the message, or it never got there)
		status: "sending",
		text: "",
		refs: [],
		activity: [],
		// Proposals the turn made (docs/contracts.md section 4.1), drawn as dockets after the answer.
		actions: [],
		error: null,
		last_seq: 0,
		last_event_at: null,
		stop_requested: false,
		// stop_turn has been sent for this turn.
		stop_sent: false,
		...fields,
	};
}

export function announce(state, text) {
	const clean = (text || "").trim();
	state.announcement =
		clean.length > ANNOUNCE_LIMIT ? clean.slice(0, ANNOUNCE_LIMIT - 1) + "…" : clean;
	state.announcements += 1;
}

export function is_open_turn(turn) {
	return OPEN.has(turn.status);
}

export function is_busy(state) {
	return state.turns.some(is_open_turn);
}

export function active_turn(state) {
	return state.turns.filter(is_open_turn).pop() || null;
}

// The silence since the turn last heard anything; null for a turn that has ended.
export function silence(turn, now) {
	if (!is_open_turn(turn) || turn.last_event_at === null) return null;
	return now - turn.last_event_at;
}

export function is_quiet(turn, now) {
	const quiet = silence(turn, now);
	return quiet !== null && quiet >= QUIET_AFTER_MS;
}

// ---------------------------------------------------------------------------------------------
// Sending

export function add_local_turn(state, { text, client_ref, page = null, now }) {
	state.composer_error = null;
	state.turns.push(make_turn({ client_ref, user_text: text, page, last_event_at: now }));
	// The stored object, which is the reactive proxy when state is reactive.
	return state.turns[state.turns.length - 1];
}

// Rerun a failed turn (send_message with `retry_of`). The same entry is reused: the server marks
// the old turn superseded, so it disappears from the conversation.
export function start_retry(state, turn, { client_ref, now }) {
	if (!can_retry(turn)) return null;
	Object.assign(turn, {
		retry_of: turn.turn,
		client_ref,
		turn: null,
		status: "sending",
		text: "",
		refs: [],
		activity: [],
		error: null,
		last_seq: 0,
		last_event_at: now,
		stop_requested: false,
		stop_sent: false,
	});
	state.composer_error = null;
	return { retry_of: turn.retry_of, client_ref };
}

// Send again a message that never got an answer from the server. The client_ref stays the same,
// so if the first request did arrive, the server returns the turn it already started. When the
// turn's own events have already named it, the server has it: ask where it is instead
// ({ resync: true }).
export function start_resend(state, turn, { now }) {
	if (!turn || turn.status !== "rejected" || !turn.error?.resend) return null;
	state.composer_error = null;
	state.restore_draft = null;
	if (turn.turn) {
		Object.assign(turn, { status: "running", error: null, last_event_at: now });
		return { resync: true };
	}
	Object.assign(turn, { status: "sending", error: null, last_event_at: now });
	const args = { text: turn.user_text, client_ref: turn.client_ref };
	if (turn.page) args.page = JSON.stringify(turn.page);
	return { args };
}

export function can_retry(turn) {
	return Boolean(turn && turn.status === "failed" && turn.turn && turn.error?.retryable);
}

function remove_turn(state, turn) {
	const index = state.turns.indexOf(turn);
	if (index !== -1) state.turns.splice(index, 1);
}

// Codes that end the conversation: the composer gives way to "Start a new conversation".
const CLOSING = new Set(["session_full", "session_closed", "not_found"]);
// Codes about the text itself: it goes back into the composer.
const ABOUT_TEXT = new Set(["too_long", "empty"]);
// Codes where the message was not taken: its text goes back into the composer as well.
const NOT_TAKEN = new Set(["hourly_limit", "busy"]);

// A refused or unsent retry leaves the failed turn as it was, under its own id.
function undo_retry(turn) {
	turn.turn = turn.retry_of;
	turn.retry_of = null;
}

// An expected rejection from send_message (section 5.1). Returns true when the panel should ask
// the server for the conversation again (it is busy with a turn this panel did not see).
export function apply_rejection(state, turn, error) {
	const code = (error && error.code) || "unknown";
	const message = (error && error.message) || __("Couldn't send your message. Try again.");
	announce(state, message);
	settle_entries(turn.activity);
	const retrying = Boolean(turn.retry_of);
	if (retrying) undo_retry(turn);
	if (CLOSING.has(code)) {
		if (!retrying) {
			remove_turn(state, turn);
			state.restore_draft = turn.user_text;
		} else {
			Object.assign(turn, {
				status: "failed",
				error: { code, message, retryable: false },
				last_event_at: null,
			});
		}
		state.closed = { code, message };
		return false;
	}
	if (ABOUT_TEXT.has(code) && !retrying) {
		remove_turn(state, turn);
		state.restore_draft = turn.user_text;
		state.composer_error = message;
		return false;
	}
	if (NOT_TAKEN.has(code) && !retrying) state.restore_draft = turn.user_text;
	Object.assign(turn, {
		status: retrying ? "failed" : "rejected",
		// A retry refused because another turn was running can be tried again once it ends.
		error: { code, message, retryable: retrying && code === "busy" },
		last_event_at: null,
	});
	return code === "busy";
}

// The response to send_message. Returns { resync } when the panel should reload the
// conversation, and { orphan } when the turn is no longer shown (the user started a new
// conversation while it was on its way): nothing changes, and the caller stops it on the server
// if Stop was pressed.
export function accept_response(state, turn, response, now) {
	if (!state.turns.includes(turn)) {
		if (response && response.ok === true && !turn.turn) turn.turn = response.turn;
		return { resync: false, orphan: true };
	}
	if (!response || response.ok !== true) {
		const resync = apply_rejection(state, turn, response && response.error);
		return { resync, orphan: false };
	}
	if (!state.session) state.session = response.session;
	if (!turn.turn) {
		// get_session may already have drawn this turn under its id; keep that copy.
		const known = state.turns.find((other) => other !== turn && other.turn === response.turn);
		if (known) {
			if (turn.stop_requested) known.stop_requested = true;
			remove_turn(state, turn);
			return { resync: false, orphan: false };
		}
		turn.turn = response.turn;
	}
	if (turn.status === "sending") {
		turn.status = "running";
		turn.last_event_at = now;
	}
	return { resync: false, orphan: false };
}

// The request never reached the server, or it failed in a way the API does not describe. The
// turn's own events can still bring it back (the server may have started it after all).
export function fail_send(state, turn, message) {
	if (!state.turns.includes(turn)) return;
	const retrying = Boolean(turn.retry_of);
	if (retrying) undo_retry(turn);
	else state.restore_draft = turn.user_text;
	settle_entries(turn.activity);
	Object.assign(turn, {
		status: retrying ? "failed" : "rejected",
		error: { code: "send_failed", message, retryable: retrying, resend: !retrying },
		last_event_at: null,
	});
	announce(state, message);
}

// Turns whose Stop has not reached the server yet and now can: the caller sends stop_turn for
// each, and they are marked as sent.
export function take_pending_stops(state) {
	const ids = [];
	for (const turn of state.turns) {
		if (turn.stop_requested && !turn.stop_sent && turn.turn && is_open_turn(turn)) {
			turn.stop_sent = true;
			ids.push(turn.turn);
		}
	}
	return ids;
}

// Stop: marked on the turn, and sent (take_pending_stops) as soon as the server has named it.
export function request_stop(state, turn) {
	if (!turn || !is_open_turn(turn)) return false;
	turn.stop_requested = true;
	return true;
}

// ---------------------------------------------------------------------------------------------
// Events

function claim_turn(state, event, now) {
	const own = state.turns.find(
		(t) => !t.turn && t.client_ref && t.client_ref === event.client_ref
	);
	if (own) {
		own.turn = event.turn;
		return own;
	}
	if (event.session !== state.session) return null;
	// A turn started in another tab on this conversation.
	state.turns.push(
		make_turn({
			turn: event.turn,
			user_text: event.user_text || "",
			page: event.page || null,
			status: "running",
			last_event_at: now,
		})
	);
	return state.turns[state.turns.length - 1];
}

// Ended on the client's word only: the turn's own events show the server is still on it.
function revivable(turn) {
	if (!turn.error) return false;
	if (turn.status === "failed") return turn.error.code === "stalled";
	return turn.status === "rejected" && turn.error.code === "send_failed";
}

// Apply one `foreman_event`. Returns "applied", "ignored", "buffered" (a reload is under way) or
// "gap" (events were missed: reload the conversation with get_session).
export function apply_event(state, event, now) {
	if (!event || event.v !== EVENT_VERSION || !event.turn || !event.session) return "ignored";
	const update = event.type === "action_updated";
	// Only action_updated goes without a seq: it can come long after its turn ended.
	if (typeof event.seq !== "number" && !update) return "ignored";
	if (state.syncing) {
		state.buffer.push(event);
		return "buffered";
	}
	if (update) {
		if (event.session !== state.session || !is_action(event.action)) return "ignored";
		const owner = state.turns.find((t) => t.turn === event.turn);
		// A docket for a turn this panel has not drawn: get_session brings both.
		if (!owner) return "gap";
		apply_action(state, owner, event.action);
		return "applied";
	}

	let turn = state.turns.find((t) => t.turn === event.turn);
	if (!turn && event.type === "turn_started") {
		const own = state.turns.some((t) => !t.turn && t.client_ref === event.client_ref);
		if (!own && event.session !== state.session) return "ignored";
		if (!state.session) state.session = event.session;
		turn = claim_turn(state, event, now);
	}
	if (!turn) {
		// A turn of this conversation whose start this panel missed.
		return event.session === state.session ? "gap" : "ignored";
	}
	if (event.session !== state.session) return "ignored";
	if (ENDED.has(turn.status) && !revivable(turn)) return "ignored";

	// A replayed or duplicated event changes nothing; a skipped one means the panel must reload.
	if (event.seq <= turn.last_seq) return "ignored";
	if (event.seq > turn.last_seq + 1) return "gap";
	turn.last_seq = event.seq;
	turn.last_event_at = now;
	if (revivable(turn)) Object.assign(turn, { status: "running", error: null });

	switch (event.type) {
		case "turn_started":
			if (turn.status === "sending") turn.status = "running";
			if (!turn.user_text) turn.user_text = event.user_text || "";
			if (event.page !== undefined) turn.page = event.page;
			break;
		case "activity":
			upsert_entry(turn.activity, event);
			break;
		case "text_delta":
			turn.text += event.text || "";
			break;
		case "text_reset":
			turn.text = event.text || "";
			break;
		case "action_proposed":
			if (is_action(event.action)) apply_action(state, turn, event.action);
			break;
		case "turn_completed":
			settle_entries(turn.activity);
			Object.assign(turn, {
				status: "completed",
				text: event.text || "",
				refs: Array.isArray(event.refs) ? event.refs : [],
				error: null,
				last_event_at: null,
			});
			announce(state, proposal_notice(turn) + plain_text(turn.text));
			break;
		case "turn_failed":
			settle_entries(turn.activity);
			Object.assign(turn, {
				status: "failed",
				text: event.text || "",
				error: {
					code: event.code || "internal",
					message: event.message || "",
					retryable: Boolean(event.retryable),
				},
				last_event_at: null,
			});
			announce(state, failure_view(turn.error).message);
			break;
	}
	return "applied";
}

// ---------------------------------------------------------------------------------------------
// Recovery

export function begin_sync(state) {
	state.syncing = true;
	state.buffer = [];
}

function replay(state, now) {
	const pending = state.buffer;
	state.buffer = [];
	let gap = false;
	for (const event of pending) {
		if (apply_event(state, event, now) === "gap") gap = true;
	}
	return gap;
}

// get_session could not be reached: carry on with the events that arrived meanwhile.
export function end_sync_failed(state, now) {
	state.syncing = false;
	return replay(state, now) ? "gap" : "applied";
}

const CLOSED_MESSAGES = {
	session_full: () =>
		__("This conversation has reached its length limit. Start a new one to continue."),
	session_closed: () =>
		__(
			"Foreman's settings have changed since this conversation began. Start a new one to continue."
		),
};

function server_turn(data, now) {
	const status = ["running", "completed", "failed"].includes(data.status)
		? data.status
		: "failed";
	const error =
		status === "failed"
			? {
					code: (data.error && data.error.code) || "internal",
					message: (data.error && data.error.message) || "",
					retryable: Boolean(data.error && data.error.retryable),
				}
			: null;
	const activity = Array.isArray(data.activity)
		? data.activity.filter(Boolean).map((entry) => ({ ...entry }))
		: [];
	if (status !== "running") settle_entries(activity);
	return {
		turn: data.turn,
		user_text: data.user_text || "",
		page: data.page || null,
		status,
		text: data.text || "",
		refs: Array.isArray(data.refs) ? data.refs : [],
		activity,
		error,
		last_seq: typeof data.last_seq === "number" ? data.last_seq : 0,
		last_event_at: status === "running" ? now : null,
	};
}

// Draw the conversation get_session returned (section 5.2), then apply the events that arrived
// while it was on its way. Returns "loaded", "gap" (still missing events: reload again) or
// "not_found" (the conversation is gone: the panel starts afresh).
export function load_session(state, payload, now) {
	state.syncing = false;
	if (!payload || payload.ok !== true) {
		state.buffer = [];
		if (payload && payload.error && payload.error.code === "not_found") {
			state.session = null;
			state.closed = null;
			state.turns = state.turns.filter((turn) => !turn.turn);
			return "not_found";
		}
		return replay(state, now) ? "gap" : "loaded";
	}
	const info = payload.session || {};
	if (state.session && info.session && info.session !== state.session) {
		// The panel moved on to another conversation while this one was loading.
		state.buffer = [];
		return "loaded";
	}
	state.session = info.session || state.session;
	const reason = info.closed_reason;
	state.closed =
		reason && CLOSED_MESSAGES[reason]
			? { code: reason, message: CLOSED_MESSAGES[reason]() }
			: null;

	const server_now = Date.parse(payload.server_now || "");
	if (Number.isFinite(server_now)) state.clock_offset = server_now - now;
	const proposals = new Map();
	const shown = new Map();
	for (const turn of state.turns) {
		for (const action of turn.actions || []) shown.set(action.id, action.status);
	}
	for (const action of Array.isArray(payload.actions) ? payload.actions : []) {
		if (!is_action(action)) continue;
		if (!proposals.has(action.turn)) proposals.set(action.turn, []);
		proposals.get(action.turn).push(action);
		// A decision whose answer was lost has since been settled: the docket says how.
		if (shown.has(action.id) && shown.get(action.id) !== action.status) {
			delete state.action_errors[action.id];
		}
	}

	const server = (payload.turns || []).filter((data) => data && data.turn);
	const known = new Set(state.turns.map((turn) => turn.turn).filter(Boolean));
	// A retry on its way replaces the turn it reruns; the server may not have seen it yet.
	const rerun = new Set(state.turns.map((turn) => turn.retry_of).filter(Boolean));
	// A message still on its way that the server has already started: same text, a turn this
	// panel has not seen. Adopting it keeps one copy, and keeps a Stop pressed meanwhile.
	for (const local of state.turns) {
		if (local.turn || local.status !== "sending" || local.retry_of) continue;
		const match = server.find(
			(data) =>
				!known.has(data.turn) &&
				!rerun.has(data.turn) &&
				(data.user_text || "") === local.user_text
		);
		if (match) {
			local.turn = match.turn;
			known.add(match.turn);
		}
	}

	const merged = [];
	for (const data of server) {
		const local = state.turns.find((turn) => turn.turn === data.turn);
		if (!local && rerun.has(data.turn)) continue;
		const fresh = server_turn(data, now);
		// The server's dockets are the latest: decisions are not numbered, so they never lag.
		fresh.actions = proposals.get(data.turn) || [];
		if (!local) {
			merged.push(make_turn(fresh));
			continue;
		}
		// Events can overtake the response; keep whichever copy has seen more.
		const local_ahead =
			(ENDED.has(local.status) && !revivable(local)) || local.last_seq > fresh.last_seq;
		if (!local_ahead) Object.assign(local, fresh);
		else if (fresh.actions.length) local.actions = fresh.actions;
		merged.push(local);
	}
	// Messages still on their way to the server, and local notices the server never saw, keep
	// their place after the turn they followed.
	let anchor = -1;
	for (const turn of state.turns) {
		const at = merged.indexOf(turn);
		if (at !== -1) {
			anchor = at;
			continue;
		}
		if (turn.turn) continue;
		merged.splice(anchor + 1, 0, turn);
		anchor += 1;
	}
	state.turns = merged;
	return replay(state, now) ? "gap" : "loaded";
}

// The watchdog: true when a running turn has been silent long enough to ask the server.
export function needs_resync(state, now) {
	if (state.syncing) return false;
	return state.turns.some((turn) => {
		const quiet = silence(turn, now);
		return turn.status === "running" && quiet !== null && quiet >= RESYNC_AFTER_MS;
	});
}

// The server could not be reached about a silent turn: release the composer. A late event for the
// turn brings it back.
export function mark_stalled(state, now, message) {
	for (const turn of state.turns) {
		const quiet = silence(turn, now);
		if (quiet === null || quiet < RESYNC_AFTER_MS) continue;
		settle_entries(turn.activity);
		Object.assign(turn, {
			status: "failed",
			error: { code: "stalled", message, retryable: false },
			last_event_at: null,
		});
		announce(state, message);
	}
}

export function new_conversation(state) {
	Object.assign(state, {
		session: null,
		closed: null,
		turns: [],
		syncing: false,
		buffer: [],
		composer_error: null,
		action_requests: {},
		action_errors: {},
	});
}

// ---------------------------------------------------------------------------------------------
// Proposals (docs/contracts.md section 4.1)

const ACTION_STATUSES = new Set([
	"pending",
	"executed",
	"discarded",
	"expired",
	"failed",
	"draft_discarded",
	"superseded",
]);

export function is_action(action) {
	return Boolean(
		action &&
		typeof action === "object" &&
		typeof action.id === "string" &&
		action.id &&
		typeof action.turn === "string" &&
		ACTION_STATUSES.has(action.status)
	);
}

export function find_action(state, id) {
	for (const turn of state.turns) {
		const action = (turn.actions || []).find((a) => a.id === id);
		if (action) return { turn, action };
	}
	return null;
}

// Expiry is not pushed: a pending proposal past its time is shown expired (section 4.1).
export function action_view_status(state, action, now) {
	if (action.status !== "pending" || !action.expires_at) return action.status;
	const expires = Date.parse(action.expires_at);
	if (!Number.isFinite(expires)) return action.status;
	return now + (state.clock_offset || 0) >= expires ? "expired" : "pending";
}

// What the status region reads out when a proposal is decided. `noun` is the server's own,
// already in the user's language.
export function action_outcome_text(action) {
	const noun = action.noun || __("proposal");
	// After a draft is discarded there is no document to name, only the name it had.
	const name = (action.doc && action.doc.name) || action.draft_name || "";
	switch (action.status) {
		case "executed":
			if (action.doctype === "Comment") return __("Comment added.");
			if (action.kind === "update")
				return __("Draft {0} {1} updated. It is still a draft.", [noun, name]);
			return is_draft(action)
				? __("Draft {0} {1} created.", [noun, name])
				: __("{0} {1} created.", [capitalise(noun), name]);
		case "discarded":
			return __("{0} proposal discarded.", [capitalise(noun)]);
		case "draft_discarded":
			if (action.doctype === "Comment") return __("Comment deleted.");
			return is_draft(action)
				? __("Draft {0} {1} discarded.", [noun, name])
				: __("{0} {1} deleted.", [capitalise(noun), name]);
		case "expired":
			return __("This proposal expired. Ask again to get a fresh one.");
		case "failed":
			return (
				action.message ||
				(action.kind === "update"
					? __("Nothing was changed.")
					: __("Nothing was created."))
			);
		case "superseded":
			return __("Replaced by a newer proposal.");
	}
	return "";
}

// The written document is a draft that still needs submitting in ERPNext (the server says so,
// from its record type, so it holds after the draft is gone).
export function is_draft(action) {
	if (typeof action.draft === "boolean") return action.draft;
	return Boolean(action.doc && action.doc.status === "Draft");
}

// Read out first with the answer, so a proposal is never missed when the answer is long.
function proposal_notice(turn) {
	const pending = (turn.actions || []).find((action) => action.status === "pending");
	if (!pending) return "";
	return (
		__("{0} proposal waiting for your sign-off.", [
			capitalise(pending.noun || pending.title),
		]) + " "
	);
}

function capitalise(text) {
	const value = String(text || "");
	return value.charAt(0).toUpperCase() + value.slice(1);
}

// Draw a proposal or a decision about one. Whatever the server sends is the truth; the outcome is
// read out once, when the status changes.
export function apply_action(state, turn, action) {
	const list = turn.actions || (turn.actions = []);
	const index = list.findIndex((a) => a.id === action.id);
	const before = index === -1 ? null : list[index].status;
	if (index === -1) list.push(action);
	else list.splice(index, 1, action);
	if (before !== null && before !== action.status) {
		delete state.action_errors[action.id];
		announce(state, action_outcome_text(action));
	}
	return before !== action.status;
}

// Ask the server to decide (kind: confirm, discard or discard_draft). Returns false when a
// decision on this action is already on its way.
export function begin_action_request(state, id, kind) {
	if (state.action_requests[id]) return false;
	state.action_requests[id] = kind;
	delete state.action_errors[id];
	return true;
}

// The server's answer. It carries the action when there is one to show, even when refused.
export function finish_action_request(state, id, response, fallback) {
	delete state.action_requests[id];
	const found = find_action(state, id);
	let changed = false;
	if (response && is_action(response.action) && found) {
		changed = apply_action(state, found.turn, response.action);
	}
	if (response && response.ok === true) return true;
	// A refusal the docket now shows as its new status (expired, failed) needs no second notice.
	if (!changed) {
		const error = response && response.error;
		const message = (error && error.message) || fallback;
		state.action_errors[id] = message;
		announce(state, message);
	}
	return false;
}

// ---------------------------------------------------------------------------------------------
// How each ending is shown

// tone: quiet (a line, no box), amber or red notice. icon: a name from icons.js.
export function failure_view(error) {
	const code = (error && error.code) || "internal";
	const message = (error && error.message) || __("Something went wrong. Try again.");
	const retry = Boolean(error && error.retryable);
	switch (code) {
		case "stopped":
			return {
				tone: "quiet",
				icon: "minus-circle",
				message: __("Stopped. Nothing was changed. Foreman won't remember this answer."),
				retry: false,
			};
		case "model_unreachable":
		case "stalled":
			return { tone: "amber", icon: "cloud-off", message, retry };
		case "rate_limited":
		case "hourly_limit":
			return { tone: "amber", icon: "clock", message, retry };
		case "timeout":
		case "tool_limit":
		case "token_limit":
		case "truncated":
		case "refused":
		case "busy":
		case "not_retryable":
			return { tone: "amber", icon: "info", message, retry };
		case "internal":
			return { tone: "amber", icon: "alert", message, retry };
		default:
			return { tone: "red", icon: "alert", message, retry, resend: Boolean(error?.resend) };
	}
}
