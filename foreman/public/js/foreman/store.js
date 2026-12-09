// The panel's reactive state. The rules for changing it live in turns.js.

import { reactive } from "vue";
import * as turns from "./turns";

export const EVENT_NAME = "foreman_event";

export const state = reactive(turns.make_state());

const messages = {
	send_failed: () => __("Couldn't send your message. Try again."),
	stalled: () => __("No reply yet. Check your connection and try again."),
};

let ref_counter = 0;

function new_client_ref() {
	ref_counter += 1;
	const random = Math.random().toString(36).slice(2, 8);
	return `fm-${Date.now().toString(36)}-${ref_counter}-${random}`;
}

export const is_busy = () => turns.is_busy(state);

export const add_local_turn = (text) => turns.add_local_turn(state, text, new_client_ref());

export const accept_response = (turn, response) =>
	turns.accept_response(state, turn, response, Date.now(), messages.send_failed());

export const fail_send = (turn) => turns.fail_send(state, turn, messages.send_failed());

export const expire_stalled = () => turns.expire_stalled(state, Date.now(), messages.stalled());

export const apply_event = (event) => turns.apply_event(state, event, Date.now());
