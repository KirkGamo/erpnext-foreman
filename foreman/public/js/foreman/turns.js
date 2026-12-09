// How the panel's conversation state changes: sends, server responses and `foreman_event`
// payloads (docs/contracts.md section 4). Plain functions over a plain state object, with no Vue
// or Frappe imports, so they can be tested on their own. User-facing text is passed in.

export const EVENT_VERSION = 1;

// A turn that hears nothing for this long, after the server accepted it or since its last event,
// is given up on so the composer is released.
export const STALL_MS = 20000;

const FINAL = new Set(["completed", "failed", "rejected"]);
const ANNOUNCE_LIMIT = 200;

export function make_state() {
	return {
		open: false,
		// The conversation shown; set by the first turn's response or its turn_started event.
		session: null,
		turns: [],
		// The text of the visually hidden status region.
		announcement: "",
	};
}

function make_turn({ client_ref = null, turn = null, user_text, status = "sending" }) {
	return {
		client_ref,
		turn,
		user_text,
		text: "",
		// sending: waiting for the server; streaming: text is arriving; then completed, failed
		// (the turn ended early) or rejected (the server refused the message)
		status,
		error: null,
		last_seq: 0,
		// Set once the server has accepted the message; the stall timer runs from then on.
		last_activity: null,
	};
}

export function is_busy(state) {
	return state.turns.some((turn) => !FINAL.has(turn.status));
}

export function add_local_turn(state, user_text, client_ref) {
	state.turns.push(make_turn({ client_ref, user_text }));
	// The stored object, which is the reactive proxy when state is reactive.
	return state.turns[state.turns.length - 1];
}

function announce(state, text) {
	const clean = (text || "").trim();
	state.announcement =
		clean.length > ANNOUNCE_LIMIT ? clean.slice(0, ANNOUNCE_LIMIT - 1) + "…" : clean;
}

function finish(state, turn, status, error) {
	turn.status = status;
	turn.error = error || null;
	turn.last_activity = null;
	announce(state, status === "completed" ? turn.text : error);
}

export function accept_response(state, turn, response, now, fallback_message) {
	if (!response || response.ok !== true) {
		const message = (response && response.error && response.error.message) || fallback_message;
		finish(state, turn, "rejected", message);
		return;
	}
	if (!state.session) state.session = response.session;
	if (!turn.turn) turn.turn = response.turn;
	if (!FINAL.has(turn.status)) turn.last_activity = now;
}

export function fail_send(state, turn, message) {
	finish(state, turn, "rejected", message);
}

export function expire_stalled(state, now, message, limit = STALL_MS) {
	for (const turn of state.turns) {
		if (FINAL.has(turn.status) || turn.last_activity === null) continue;
		if (now - turn.last_activity >= limit) finish(state, turn, "failed", message);
	}
}

// Events can arrive before the HTTP response, so the panel recognises its own turn by the
// client_ref echoed in turn_started.
function claim_turn(state, event) {
	const own = state.turns.find((t) => !t.turn && t.client_ref === event.client_ref);
	if (own) {
		own.turn = event.turn;
		return own;
	}
	// A turn started in another tab on this conversation.
	state.turns.push(
		make_turn({ turn: event.turn, user_text: event.user_text || "", status: "streaming" })
	);
	return state.turns[state.turns.length - 1];
}

export function apply_event(state, event, now) {
	if (!event || event.v !== EVENT_VERSION || !event.turn) return;

	let turn = state.turns.find((t) => t.turn === event.turn);
	if (!turn && event.type === "turn_started") {
		const own = state.turns.some((t) => !t.turn && t.client_ref === event.client_ref);
		if (!own && event.session !== state.session) return;
		if (!state.session) state.session = event.session;
		turn = claim_turn(state, event);
	}
	if (!turn || event.session !== state.session || FINAL.has(turn.status)) return;

	// A replayed or duplicated event changes nothing.
	if (typeof event.seq === "number") {
		if (event.seq <= turn.last_seq) return;
		turn.last_seq = event.seq;
	}
	turn.last_activity = now;

	switch (event.type) {
		case "turn_started":
			turn.status = "streaming";
			break;
		case "text_delta":
			turn.status = "streaming";
			turn.text += event.text || "";
			break;
		case "turn_completed":
			turn.text = event.text || "";
			finish(state, turn, "completed");
			break;
		case "turn_failed":
			turn.text = event.text || "";
			finish(state, turn, "failed", event.message);
			break;
	}
}
