// The panel's conversation with the server: sends, Stop, recovery and the watchdog, over the rules
// in turns.js. Everything it needs from Frappe and the browser is handed in, so it runs under
// Node's test runner with stubs; store.js wires it to the real ones.

import * as turns from "./turns.js";

// Reloading the conversation more often than this in a row means something else is wrong.
export const MAX_RESYNC_ATTEMPTS = 3;

// deps:
//   state     the conversation (turns.make_state(), reactive in Desk)
//   call      (method, args, type) => Promise of the method's message
//   storage   { get(name), set(name, value) }, remembered per user
//   now       () => milliseconds
//   new_ref   () => a fresh client_ref
//   messages  { send_failed, stalled, new_conversation, action_failed(kind, action) } => text
//   on_reset  called when the conversation is gone and the panel starts afresh
export function make_client(deps) {
	const { state, call, storage, now, new_ref, messages } = deps;
	const on_reset = deps.on_reset || (() => {});
	let resync_attempts = 0;
	// The reload in flight, so a prompt sent from outside the panel can wait for it.
	let syncing = null;
	// Bumped when the panel switches conversation, so an answer for the one it left changes nothing.
	let generation = 0;
	// The user started a new conversation here, so another tab's conversation is not joined in its
	// place: only a panel that opens with nothing loaded picks up the remembered one.
	let started_here = false;

	function remember_session() {
		if (storage.get("session") !== (state.session || null)) {
			storage.set("session", state.session || null);
		}
	}

	function stop_turn(turn_id) {
		call("stop_turn", { turn: turn_id }, "POST").catch(() => {});
	}

	// Send every Stop that was waiting for its turn to be named.
	function flush_stops() {
		for (const turn_id of turns.take_pending_stops(state)) stop_turn(turn_id);
	}

	// Rebuild the conversation from get_session (contracts section 4, "Ordering and recovery").
	// Resolves with what load_session made of it ("loaded", "gap", "not_found"), or undefined.
	function resync({ from_watchdog = false } = {}) {
		if (!state.session) return Promise.resolve();
		if (state.syncing) return syncing || Promise.resolve();
		const session = state.session;
		const mine = generation;
		turns.begin_sync(state);
		const done = call("get_session", { session }, "GET").then(
			(payload) => {
				// The panel switched to another conversation, which has its own reload.
				if (mine !== generation) return undefined;
				if (state.session !== session) {
					// The user started another conversation meanwhile.
					turns.end_sync_failed(state, now());
					return undefined;
				}
				const result = turns.load_session(state, payload, now());
				remember_session();
				flush_stops();
				if (result === "not_found") on_reset();
				if (result === "gap" && resync_attempts < MAX_RESYNC_ATTEMPTS) {
					resync_attempts += 1;
					return resync({ from_watchdog });
				}
				resync_attempts = 0;
				return result;
			},
			() => {
				if (mine !== generation) return undefined;
				resync_attempts = 0;
				const result = turns.end_sync_failed(state, now());
				if (from_watchdog || result === "gap") {
					turns.mark_stalled(state, now(), messages.stalled());
				}
			}
		);
		const tracked = done.finally(() => {
			if (syncing === tracked) syncing = null;
		});
		syncing = tracked;
		return tracked;
	}

	function on_event(event) {
		const result = turns.apply_event(state, event, now());
		if (result === "gap") {
			resync();
			return;
		}
		if (result === "applied") {
			remember_session();
			flush_stops();
		}
	}

	function post_message(turn, args) {
		// Left out until there is one: form encoding would send null as an empty string.
		if (state.session) args.session = state.session;
		return call("send_message", args, "POST").then(
			(response) => {
				const outcome = turns.accept_response(state, turn, response, now());
				if (outcome.orphan) {
					// The user moved on; a Stop pressed on the way still reaches the server.
					if (turn.stop_requested && turn.turn) stop_turn(turn.turn);
					return;
				}
				remember_session();
				flush_stops();
				if (outcome.resync) return resync();
			},
			() => turns.fail_send(state, turn, messages.send_failed())
		);
	}

	function send(text, page = null) {
		const clean = (text || "").trim();
		if (!clean || turns.is_busy(state) || state.closed) return null;
		const turn = turns.add_local_turn(state, {
			text: clean,
			client_ref: new_ref(),
			page,
			now: now(),
		});
		const args = { text: clean, client_ref: turn.client_ref };
		if (page) args.page = JSON.stringify(page);
		return post_message(turn, args);
	}

	// A prompt from outside the panel (the workspace's "Ask Foreman" block). It waits for the
	// remembered conversation to load, so the new turn follows the older ones; a finished
	// conversation gives way to a new one. "busy" when a turn is still running, and nothing is sent.
	// `join: false` (the full page) never takes up another tab's conversation.
	function ask(text, page = null, { join = true } = {}) {
		return recover({ join }).then(() => {
			if (turns.is_busy(state)) return "busy";
			if (state.closed) new_conversation();
			return send(text, page) ? "sent" : "busy";
		});
	}

	// Another tab of this user's has a conversation this one has not loaded: a message typed here
	// joins it (through ask) rather than starting a second one. Not after the user started a new
	// conversation here, and not with `join: false`.
	function has_other_tab_conversation({ join = true } = {}) {
		return join && !started_here && !state.session && Boolean(storage.get("session"));
	}

	function retry(turn) {
		if (turns.is_busy(state)) return null;
		const args = turns.start_retry(state, turn, { client_ref: new_ref(), now: now() });
		return args ? post_message(turn, args) : null;
	}

	// Send again a message that never reached the server, under its first client_ref.
	function resend(turn) {
		if (turns.is_busy(state)) return null;
		const outcome = turns.start_resend(state, turn, { now: now() });
		if (!outcome) return null;
		return outcome.resync ? resync() : post_message(turn, outcome.args);
	}

	function stop() {
		if (turns.request_stop(state, turns.active_turn(state))) flush_stops();
	}

	// A running turn is stopped on the server first, so it does not carry on unseen.
	function new_conversation() {
		const active = turns.active_turn(state);
		if (active && turns.request_stop(state, active)) flush_stops();
		turns.new_conversation(state);
		started_here = true;
		remember_session();
		turns.announce(state, messages.new_conversation());
	}

	// Show another of the user's conversations (the full page's list, or a link to one). A turn
	// still running in the one left behind carries on at the server, and its events are ignored
	// here until the user comes back to it. Resolves with load_session's result, so a link to a
	// conversation that is gone or not the user's can say so ("not_found"); the conversation shown
	// before then comes back.
	function open_session(session) {
		if (!session) return Promise.resolve(undefined);
		if (session === state.session) return resync();
		const previous = state.session;
		generation += 1;
		syncing = null;
		resync_attempts = 0;
		turns.new_conversation(state);
		state.session = session;
		return resync().then((result) => {
			if (result !== "not_found" || !previous || state.session) return result;
			return open_session(previous).then(() => result);
		});
	}

	// The watchdog, once a second while a turn is open: ask the server about a silent turn.
	function tick() {
		if (turns.needs_resync(state, now())) return resync({ from_watchdog: true });
		return null;
	}

	// Called when the panel opens and after a dropped connection comes back. With nothing loaded it
	// takes up the remembered conversation, unless the user started a new one here or `join` is
	// false.
	function recover({ join = true } = {}) {
		if (!state.session && join && !started_here) {
			const remembered = storage.get("session");
			if (remembered) state.session = remembered;
		}
		return state.session ? resync() : Promise.resolve();
	}

	// Sign off, discard, or discard the draft (contracts section 5.1). One request per action at a
	// time; the answer, and the action_updated event that follows it, both redraw the docket.
	const DECISIONS = {
		confirm: "confirm_action",
		discard: "discard_action",
		discard_draft: "discard_draft",
	};

	function decide(action_id, kind) {
		const method = DECISIONS[kind];
		if (!method || !turns.find_action(state, action_id)) return null;
		if (!turns.begin_action_request(state, action_id, kind)) return null;
		const args = { action: action_id };
		const found = turns.find_action(state, action_id);
		// The sign-off names the docket on screen, so a different stored proposal is refused.
		if (kind === "confirm" && found.action.payload_hash) {
			args.payload_hash = found.action.payload_hash;
		}
		return call(method, args, "POST").then(
			(response) =>
				turns.finish_action_request(
					state,
					action_id,
					response,
					messages.action_failed(kind, found.action)
				),
			() => {
				// The request may have reached the server before the connection dropped, so the
				// docket asks the server what became of it rather than guess.
				const result = turns.finish_action_request(
					state,
					action_id,
					null,
					messages.action_failed(kind, found.action)
				);
				resync();
				return result;
			}
		);
	}

	return {
		resync,
		on_event,
		send,
		ask,
		has_other_tab_conversation,
		retry,
		resend,
		stop,
		new_conversation,
		open_session,
		tick,
		recover,
		confirm: (id) => decide(id, "confirm"),
		discard: (id) => decide(id, "discard"),
		discard_draft: (id) => decide(id, "discard_draft"),
	};
}
