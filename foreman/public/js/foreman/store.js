// The panel's state, and how `foreman_event` payloads change it (docs/contracts.md section 4).

import { reactive } from "vue";

export const EVENT_NAME = "foreman_event";
export const EVENT_VERSION = 1;

export const state = reactive({
	open: false,
	// The conversation shown; set by the first turn's response or its turn_started event.
	session: null,
	turns: [],
});

let ref_counter = 0;

export function new_client_ref() {
	ref_counter += 1;
	const random = Math.random().toString(36).slice(2, 8);
	return `fm-${Date.now().toString(36)}-${ref_counter}-${random}`;
}

function make_turn({ client_ref = null, turn = null, user_text }) {
	return {
		client_ref,
		turn,
		user_text,
		text: "",
		// sending: waiting for the server; streaming: text is arriving; completed; rejected
		status: "sending",
		error: null,
		last_seq: 0,
	};
}

export function add_local_turn(user_text) {
	const turn = make_turn({ client_ref: new_client_ref(), user_text });
	state.turns.push(turn);
	// The reactive proxy, so later changes re-render.
	return state.turns[state.turns.length - 1];
}

export function accept_response(turn, response) {
	if (!response || response.ok !== true) {
		turn.status = "rejected";
		turn.error =
			(response && response.error && response.error.message) ||
			__("Couldn't send your message. Try again.");
		return;
	}
	if (!state.session) state.session = response.session;
	if (!turn.turn) turn.turn = response.turn;
}

export function fail_turn(turn, message) {
	turn.status = "rejected";
	turn.error = message || __("Couldn't send your message. Try again.");
}

function find_turn(event) {
	return state.turns.find((turn) => turn.turn === event.turn);
}

// Events can arrive before the HTTP response, so the panel recognises its own turn by the
// client_ref echoed in turn_started.
function claim_turn(event) {
	let turn = state.turns.find((t) => !t.turn && t.client_ref === event.client_ref);
	if (turn) {
		turn.turn = event.turn;
		return turn;
	}
	// A turn started in another tab on this conversation.
	state.turns.push(make_turn({ turn: event.turn, user_text: event.user_text || "" }));
	return state.turns[state.turns.length - 1];
}

export function apply_event(event) {
	if (!event || event.v !== EVENT_VERSION || !event.turn) return;

	let turn = find_turn(event);
	if (!turn && event.type === "turn_started") {
		const own = state.turns.some((t) => !t.turn && t.client_ref === event.client_ref);
		if (!own && event.session !== state.session) return;
		if (!state.session) state.session = event.session;
		turn = claim_turn(event);
	}
	if (!turn || event.session !== state.session) return;

	// A replayed or duplicated event changes nothing.
	if (typeof event.seq === "number") {
		if (event.seq <= turn.last_seq) return;
		turn.last_seq = event.seq;
	}

	switch (event.type) {
		case "turn_started":
			if (turn.status === "sending") turn.status = "streaming";
			break;
		case "text_delta":
			turn.status = "streaming";
			turn.text += event.text || "";
			break;
		case "turn_completed":
			turn.status = "completed";
			turn.text = event.text || "";
			break;
	}
}
