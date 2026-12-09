// The panel's conversation state (turns.js) and the activity line rules (activity.js).
// Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import * as turns from "../../foreman/public/js/foreman/turns.js";
import {
	collapsed_line,
	trace_entries,
	last_route,
} from "../../foreman/public/js/foreman/activity.js";

const S = "ses_aaaaaaaaaaaaaaaa";
const T = "turn_bbbbbbbbbbbbbbbb";

function event(type, seq, fields = {}, turn = T, session = S) {
	return { v: 1, session, turn, seq, type, ...fields };
}

// A conversation with one turn the server has accepted.
function started({ session = S } = {}) {
	const state = turns.make_state();
	state.session = session;
	const turn = turns.add_local_turn(state, {
		text: "How much 310UB40?",
		client_ref: "fm-1",
		now: 0,
	});
	turns.accept_response(state, turn, { ok: true, session: S, turn: T }, 10);
	return { state, turn };
}

test("the own turn is recognised by client_ref, even before the HTTP response", () => {
	const state = turns.make_state();
	const turn = turns.add_local_turn(state, { text: "Hi", client_ref: "fm-1", now: 0 });
	const result = turns.apply_event(
		state,
		event("turn_started", 1, { client_ref: "fm-1", user_text: "Hi" }),
		5
	);
	assert.equal(result, "applied");
	assert.equal(turn.turn, T);
	assert.equal(turn.status, "running");
	assert.equal(state.session, S);
	// The response arrives afterwards and changes nothing.
	turns.accept_response(state, turn, { ok: true, session: S, turn: T }, 6);
	assert.equal(state.turns.length, 1);
});

test("a turn started in another tab on this conversation is drawn from its event", () => {
	const { state } = started();
	turns.apply_event(state, event("turn_completed", 2, { text: "Done" }), 20);
	turns.apply_event(
		state,
		event(
			"turn_started",
			1,
			{ client_ref: "fm-other", user_text: "From the other tab" },
			"turn_cccccccccccccccc"
		),
		30
	);
	assert.equal(state.turns.length, 2);
	assert.equal(state.turns[1].user_text, "From the other tab");
	// Another conversation's turns are not shown.
	turns.apply_event(
		state,
		event("turn_started", 1, { client_ref: "x" }, "turn_dddddddddddddddd", "ses_other"),
		40
	);
	assert.equal(state.turns.length, 2);
});

test("events apply in seq order; duplicates are ignored and a gap asks for a reload", () => {
	const { state, turn } = started();
	assert.equal(
		turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1),
		"applied"
	);
	assert.equal(
		turns.apply_event(state, event("text_delta", 2, { text: "312 m" }), 2),
		"applied"
	);
	assert.equal(
		turns.apply_event(state, event("text_delta", 2, { text: "312 m" }), 3),
		"ignored"
	);
	assert.equal(turn.text, "312 m");
	assert.equal(turns.apply_event(state, event("text_delta", 4, { text: " lost" }), 4), "gap");
	assert.equal(turn.text, "312 m");
	assert.equal(turn.last_seq, 2);
});

test("events of a turn this panel never saw start ask for a reload", () => {
	const state = turns.make_state();
	state.session = S;
	assert.equal(turns.apply_event(state, event("text_delta", 5, { text: "x" }), 1), "gap");
	assert.equal(
		turns.apply_event(state, event("text_delta", 5, { text: "x" }, T, "ses_other"), 1),
		"ignored"
	);
});

test("malformed events and other versions are ignored", () => {
	const { state } = started();
	for (const bad of [
		null,
		{},
		{ ...event("text_delta", 1), v: 2 },
		{ ...event("text_delta", 1), seq: null },
	]) {
		assert.equal(turns.apply_event(state, bad, 1), "ignored");
	}
});

test("action events do not break the turn", () => {
	const { state, turn } = started();
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1);
	assert.equal(
		turns.apply_event(state, event("action_proposed", 2, { action: { id: "act_1" } }), 2),
		"applied"
	);
	assert.equal(
		turns.apply_event(state, { ...event("action_updated", null), seq: null }, 3),
		"ignored"
	);
	assert.equal(turns.apply_event(state, event("text_delta", 3, { text: "ok" }), 4), "applied");
	assert.equal(turn.text, "ok");
});

test("text_reset replaces the streamed text and turn_completed has the last word", () => {
	const { state, turn } = started();
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1);
	turns.apply_event(state, event("text_delta", 2, { text: "First try" }), 2);
	turns.apply_event(state, event("text_reset", 3, { text: "" }), 3);
	assert.equal(turn.text, "");
	turns.apply_event(state, event("text_delta", 4, { text: "Second" }), 4);
	const refs = [{ doctype: "Bin", name: "B-1" }];
	turns.apply_event(state, event("turn_completed", 5, { text: "**Second** answer", refs }), 5);
	assert.equal(turn.status, "completed");
	assert.equal(turn.text, "**Second** answer");
	assert.deepEqual(turn.refs, refs);
	assert.equal(state.announcement, "Second answer");
	assert.equal(turns.is_busy(state), false);
	// Nothing changes a finished turn.
	assert.equal(turns.apply_event(state, event("text_delta", 6, { text: "late" }), 6), "ignored");
});

test("activity entries update in place by call_id", () => {
	const { state, turn } = started();
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1);
	turns.apply_event(
		state,
		event("activity", 2, { call_id: "c1", state: "running", label: "Checking stock" }),
		2
	);
	turns.apply_event(
		state,
		event("activity", 3, {
			call_id: "c1",
			state: "done",
			label: "Checking stock",
			summary: "Checked stock for 14 items",
			trace: { doctype: "Bin" },
			refs: [],
		}),
		3
	);
	assert.equal(turn.activity.length, 1);
	assert.equal(turn.activity[0].state, "done");
	assert.equal(turn.activity[0].summary, "Checked stock for 14 items");
});

test("the collapsed activity line follows the display rules", () => {
	assert.equal(collapsed_line([]), null);
	assert.deepEqual(
		collapsed_line([{ call_id: "a", state: "running", label: "Checking stock" }]),
		{
			running: true,
			label: "Checking stock",
			error: false,
			expandable: false,
		}
	);
	const one = [{ call_id: "a", state: "done", summary: "Read the BOM", trace: null }];
	assert.deepEqual(collapsed_line(one), {
		running: false,
		label: "Read the BOM",
		error: false,
		expandable: false,
	});
	const three = [
		{ call_id: "a", state: "done", summary: "Read the BOM", trace: { doctype: "BOM" } },
		{
			call_id: "b",
			state: "error",
			summary: "Could not read sales invoices: no permission",
			trace: null,
		},
		{ call_id: "c", state: "done", summary: "Checked stock for 14 items", trace: null },
	];
	assert.deepEqual(collapsed_line(three), {
		running: false,
		label: "Checked stock for 14 items and 2 more",
		error: false,
		expandable: true,
	});
	assert.equal(collapsed_line(three.slice(0, 2)).error, true);
	// While a tool runs, its label is shown.
	assert.equal(
		collapsed_line([...three, { call_id: "d", state: "running", label: "Looking for orders" }])
			.label,
		"Looking for orders"
	);
});

test("trace entries show record type, filters, rows as 'N of M' and safe list links", () => {
	const entries = [
		{
			call_id: "a",
			state: "done",
			summary: "Found 4 orders",
			trace: {
				doctype: "Purchase Order",
				report: null,
				filters: ["Item is FAS-M20-60"],
				row_count: 4,
				total_count: 11,
				list_route: "/desk/purchase-order?item_code=FAS-M20-60",
			},
		},
		{
			call_id: "b",
			state: "done",
			summary: "Ran the report",
			trace: {
				doctype: null,
				report: "Accounts Receivable",
				filters: [],
				row_count: 26,
				total_count: null,
				list_route: "javascript:alert(1)",
			},
		},
		{ call_id: "c", state: "error", summary: "Could not read invoices", trace: null },
		{ call_id: "d", state: "running", label: "Still going" },
	];
	const rows = trace_entries(entries);
	assert.equal(rows.length, 3);
	assert.deepEqual(rows[0], {
		call_id: "a",
		summary: "Found 4 orders",
		error: false,
		record_type: "Purchase Order",
		filters: ["Item is FAS-M20-60"],
		rows: "4 of 11",
		route: "/desk/purchase-order?item_code=FAS-M20-60",
	});
	assert.equal(rows[1].record_type, "Accounts Receivable");
	assert.equal(rows[1].rows, "26");
	assert.equal(rows[1].route, null);
	assert.equal(rows[2].error, true);
	// The one link under the answer comes from the last entry with a safe route.
	assert.equal(last_route(entries), "/desk/purchase-order?item_code=FAS-M20-60");
});

test("stopped keeps the partial text and says nothing was changed", () => {
	const { state, turn } = started();
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1);
	assert.equal(turns.request_stop(state, turn), true);
	assert.deepEqual(turns.take_pending_stops(state), [T]);
	assert.deepEqual(turns.take_pending_stops(state), []);
	turns.apply_event(
		state,
		event("turn_failed", 2, {
			code: "stopped",
			message: "You stopped this answer.",
			retryable: false,
			text: "Partial",
		}),
		2
	);
	assert.equal(turn.status, "failed");
	assert.equal(turn.text, "Partial");
	const view = turns.failure_view(turn.error);
	assert.deepEqual(view, {
		tone: "quiet",
		icon: "minus-circle",
		message: "Stopped. Nothing was changed. Foreman won't remember this answer.",
		retry: false,
	});
	assert.equal(
		state.announcement,
		"Stopped. Nothing was changed. Foreman won't remember this answer."
	);
});

test("Stop before the server has named the turn is sent once the turn has an id", () => {
	const state = turns.make_state();
	const turn = turns.add_local_turn(state, { text: "Hi", client_ref: "fm-1", now: 0 });
	assert.equal(turns.request_stop(state, turn), true);
	assert.deepEqual(turns.take_pending_stops(state), []);
	turns.accept_response(state, turn, { ok: true, session: S, turn: T }, 1);
	assert.deepEqual(turns.take_pending_stops(state), [T]);
});

test("Stop pressed while sending is kept when get_session already drew the turn", () => {
	const state = turns.make_state();
	state.session = S;
	const turn = turns.add_local_turn(state, {
		text: "Can we build 20?",
		client_ref: "fm-1",
		now: 0,
	});
	turns.request_stop(state, turn);
	// The reload finds the turn running under its id, with the same text: one copy, Stop kept.
	turns.begin_sync(state);
	turns.load_session(state, structuredClone(SESSION_PAYLOAD), 1);
	assert.equal(state.turns.filter((t) => t.user_text === "Can we build 20?").length, 1);
	assert.equal(turn.turn, T);
	assert.deepEqual(turns.take_pending_stops(state), [T]);
	// The late response changes nothing.
	turns.accept_response(state, turn, { ok: true, session: S, turn: T }, 2);
	assert.equal(state.turns.length, 3);
	assert.deepEqual(turns.take_pending_stops(state), []);
});

test("Stop is kept when the response finds the turn already drawn by a reload", () => {
	const state = turns.make_state();
	state.session = S;
	const turn = turns.add_local_turn(state, {
		text: "Different text",
		client_ref: "fm-1",
		now: 0,
	});
	turns.request_stop(state, turn);
	turns.begin_sync(state);
	turns.load_session(state, structuredClone(SESSION_PAYLOAD), 1);
	assert.equal(state.turns.length, 4);
	turns.accept_response(state, turn, { ok: true, session: S, turn: T }, 2);
	assert.equal(state.turns.length, 3);
	assert.deepEqual(turns.take_pending_stops(state), [T]);
});

test("each failure code is shown with its own treatment", () => {
	const cases = [
		["model_unreachable", true, "amber", "cloud-off", true],
		["internal", true, "amber", "alert", true],
		["rate_limited", true, "amber", "clock", true],
		["rate_limited", false, "amber", "clock", false],
		["not_configured", false, "red", "alert", false],
		["timeout", false, "amber", "info", false],
		["refused", false, "amber", "info", false],
	];
	for (const [code, retryable, tone, icon, retry] of cases) {
		const view = turns.failure_view({ code, message: `m-${code}`, retryable });
		assert.deepEqual(
			[view.tone, view.icon, view.message, view.retry],
			[tone, icon, `m-${code}`, retry],
			code
		);
	}
});

test("retry reruns a retryable failure with retry_of, in the same place", () => {
	const { state, turn } = started();
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1);
	turns.apply_event(
		state,
		event("turn_failed", 2, {
			code: "model_unreachable",
			message: "Couldn't reach the model.",
			retryable: true,
			text: "",
		}),
		2
	);
	assert.equal(turns.can_retry(turn), true);
	const key = turn.key;
	const args = turns.start_retry(state, turn, { client_ref: "fm-2", now: 50 });
	assert.deepEqual(args, { retry_of: T, client_ref: "fm-2" });
	assert.equal(turn.status, "sending");
	assert.equal(turn.error, null);
	assert.equal(turn.key, key);
	const T2 = "turn_eeeeeeeeeeeeeeee";
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-2" }, T2), 51);
	assert.equal(turn.turn, T2);
	assert.equal(state.turns.length, 1);
	// A turn that may not be retried cannot be.
	turns.apply_event(
		state,
		event(
			"turn_failed",
			2,
			{ code: "rate_limited", message: "Used up", retryable: false, text: "" },
			T2
		),
		52
	);
	assert.equal(turns.start_retry(state, turn, { client_ref: "fm-3", now: 53 }), null);
});

test("rejections: closing codes replace the composer and keep the text", () => {
	for (const code of ["session_full", "session_closed", "not_found"]) {
		const state = turns.make_state();
		state.session = S;
		const turn = turns.add_local_turn(state, { text: "One more", client_ref: "fm-1", now: 0 });
		turns.accept_response(
			state,
			turn,
			{ ok: false, error: { code, message: `m-${code}` } },
			1
		);
		assert.deepEqual(state.closed, { code, message: `m-${code}` });
		assert.equal(state.turns.length, 0);
		assert.equal(state.restore_draft, "One more");
		assert.equal(state.announcement, `m-${code}`);
	}
});

test("rejections: too long goes back to the composer with the reason", () => {
	const state = turns.make_state();
	const turn = turns.add_local_turn(state, {
		text: "x".repeat(5000),
		client_ref: "fm-1",
		now: 0,
	});
	turns.accept_response(
		state,
		turn,
		{ ok: false, error: { code: "too_long", message: "That message is too long." } },
		1
	);
	assert.equal(state.turns.length, 0);
	assert.equal(state.composer_error, "That message is too long.");
	assert.equal(state.restore_draft.length, 5000);
	assert.equal(state.closed, null);
});

test("rejections: hourly limit, busy, disabled and not configured stay on the turn", () => {
	for (const [code, tone] of [
		["hourly_limit", "amber"],
		["busy", "amber"],
		["disabled", "red"],
		["not_configured", "red"],
	]) {
		const state = turns.make_state();
		const turn = turns.add_local_turn(state, { text: "Hi", client_ref: "fm-1", now: 0 });
		const outcome = turns.accept_response(
			state,
			turn,
			{ ok: false, error: { code, message: `m-${code}` } },
			1
		);
		assert.equal(turn.status, "rejected");
		assert.equal(turns.is_busy(state), false);
		assert.equal(turns.failure_view(turn.error).tone, tone, code);
		assert.equal(turns.failure_view(turn.error).retry, false, code);
		// The server is working on a turn this panel did not see: reload the conversation.
		assert.equal(outcome.resync, code === "busy");
		// The message was not taken: its text goes back into the composer.
		const restored = code === "hourly_limit" || code === "busy";
		assert.equal(state.restore_draft, restored ? "Hi" : null, code);
	}
});

test("a message that never reached the server can be sent again", () => {
	const state = turns.make_state();
	const turn = turns.add_local_turn(state, { text: "Hi", client_ref: "fm-1", now: 0 });
	turns.fail_send(state, turn, "Couldn't send your message. Try again.");
	assert.equal(turn.status, "rejected");
	assert.equal(turns.failure_view(turn.error).resend, true);
	assert.equal(state.restore_draft, "Hi");
	// Sent again with the same client_ref, so the server can recognise a repeat.
	const outcome = turns.start_resend(state, turn, { now: 5 });
	assert.deepEqual(outcome, { args: { text: "Hi", client_ref: "fm-1" } });
	assert.equal(turn.status, "sending");
	assert.equal(state.turns.length, 1);
});

test("a failed send whose turn the server started comes back with its own events", () => {
	const state = turns.make_state();
	const turn = turns.add_local_turn(state, { text: "Hi", client_ref: "fm-1", now: 0 });
	turns.fail_send(state, turn, "Couldn't send your message. Try again.");
	assert.equal(turns.is_busy(state), false);
	assert.equal(
		turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 5),
		"applied"
	);
	assert.equal(turn.status, "running");
	assert.equal(turn.error, null);
	assert.equal(turn.turn, T);
	assert.equal(state.session, S);
	turns.apply_event(state, event("turn_completed", 2, { text: "Done", refs: [] }), 6);
	assert.equal(turn.status, "completed");
	assert.equal(state.turns.length, 1);
});

test("resending a turn the server has already named asks where it is instead of posting", () => {
	const state = turns.make_state();
	state.session = S;
	const turn = turns.add_local_turn(state, { text: "Hi", client_ref: "fm-1", now: 0 });
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1);
	turns.fail_send(state, turn, "Couldn't send your message. Try again.");
	assert.deepEqual(turns.start_resend(state, turn, { now: 2 }), { resync: true });
	assert.equal(turn.status, "running");
});

test("a response for a turn no longer shown changes nothing", () => {
	const state = turns.make_state();
	const turn = turns.add_local_turn(state, { text: "Old", client_ref: "fm-1", now: 0 });
	turns.request_stop(state, turn);
	turns.new_conversation(state);
	const outcome = turns.accept_response(state, turn, { ok: true, session: S, turn: T }, 1);
	assert.deepEqual(outcome, { resync: false, orphan: true });
	assert.equal(turn.turn, T);
	assert.equal(state.session, null);
	assert.equal(state.turns.length, 0);
	// Its events are not drawn either.
	assert.equal(
		turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 2),
		"ignored"
	);
	assert.equal(state.turns.length, 0);
	// A late network failure for it says nothing.
	turns.fail_send(state, turn, "Couldn't send");
	assert.equal(state.announcement, "");
	assert.equal(state.restore_draft, null);
	assert.equal(state.turns.length, 0);
});

test("an ended turn shows no spinner: running entries become interrupted", () => {
	for (const ending of [
		event("turn_failed", 3, { code: "internal", message: "Broke", retryable: true, text: "" }),
		event("turn_completed", 3, { text: "Done", refs: [] }),
	]) {
		const { state, turn } = started();
		turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1);
		turns.apply_event(
			state,
			event("activity", 2, { call_id: "a", state: "running", label: "Checking stock" }),
			2
		);
		assert.equal(collapsed_line(turn.activity).running, true);
		turns.apply_event(state, ending, 3);
		const line = collapsed_line(turn.activity);
		assert.equal(line.running, false, ending.type);
		assert.equal(line.label, "Checking stock");
		assert.equal(turn.activity[0].state, "interrupted");
		assert.equal(trace_entries(turn.activity)[0].summary, "Checking stock");
	}
});

test("a stalled turn and a failed turn from get_session show no spinner", () => {
	const { state, turn } = started();
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1);
	turns.apply_event(
		state,
		event("activity", 2, { call_id: "a", state: "running", label: "Reading" }),
		2
	);
	turns.mark_stalled(state, 2 + turns.RESYNC_AFTER_MS, "No reply yet.");
	assert.equal(collapsed_line(turn.activity).running, false);

	const fresh = turns.make_state();
	fresh.session = S;
	const payload = structuredClone(SESSION_PAYLOAD);
	payload.turns[2].status = "failed";
	payload.turns[2].error = { code: "timeout", message: "Took too long", retryable: false };
	turns.begin_sync(fresh);
	turns.load_session(fresh, payload, 1);
	assert.equal(collapsed_line(fresh.turns[2].activity).running, false);
	assert.equal(collapsed_line(fresh.turns[2].activity).label, "Reading the BOM");
	// A turn still running keeps its spinner.
	const running = turns.make_state();
	running.session = S;
	turns.begin_sync(running);
	turns.load_session(running, structuredClone(SESSION_PAYLOAD), 1);
	assert.equal(collapsed_line(running.turns[2].activity).running, true);
});

test("a retry refused as busy or not retryable does not duplicate the message after a reload", () => {
	for (const code of ["busy", "not_retryable"]) {
		const state = turns.make_state();
		state.session = S;
		turns.begin_sync(state);
		turns.load_session(state, structuredClone(SESSION_PAYLOAD), 1);
		const failed = state.turns[1];
		turns.start_retry(state, failed, { client_ref: "fm-9", now: 2 });
		const outcome = turns.accept_response(
			state,
			failed,
			{ ok: false, error: { code, message: `m-${code}` } },
			3
		);
		assert.equal(outcome.resync, code === "busy");
		assert.equal(failed.turn, "turn_2222222222222222");
		assert.equal(failed.status, "failed");
		turns.begin_sync(state);
		turns.load_session(state, structuredClone(SESSION_PAYLOAD), 4);
		assert.equal(state.turns.filter((t) => t.user_text === "Overdue?").length, 1, code);
		assert.equal(state.turns.length, 3);
		// Busy can be tried again once the other turn ends; not_retryable cannot.
		assert.equal(turns.can_retry(failed), code === "busy");
		assert.equal(state.restore_draft, null);
	}
});

test("a retry on its way is not doubled by a reload that still has the old turn", () => {
	const state = turns.make_state();
	state.session = S;
	turns.begin_sync(state);
	turns.load_session(state, structuredClone(SESSION_PAYLOAD), 1);
	const failed = state.turns[1];
	turns.start_retry(state, failed, { client_ref: "fm-9", now: 2 });
	turns.begin_sync(state);
	turns.load_session(state, structuredClone(SESSION_PAYLOAD), 3);
	assert.equal(state.turns.filter((t) => t.user_text === "Overdue?").length, 1);
	assert.equal(state.turns[1], failed);
	assert.equal(failed.status, "sending");
});

test("after a reload, local turns the server never saw keep their place", () => {
	const state = turns.make_state();
	state.session = S;
	turns.begin_sync(state);
	const first = structuredClone(SESSION_PAYLOAD);
	first.turns = first.turns.slice(0, 2);
	turns.load_session(state, first, 1);
	const refused = turns.add_local_turn(state, { text: "Refused", client_ref: "fm-5", now: 2 });
	turns.accept_response(
		state,
		refused,
		{ ok: false, error: { code: "hourly_limit", message: "Limit" } },
		3
	);
	turns.begin_sync(state);
	turns.load_session(state, structuredClone(SESSION_PAYLOAD), 4);
	assert.deepEqual(
		state.turns.map((t) => t.user_text),
		["How much 310UB40?", "Overdue?", "Refused", "Can we build 20?"]
	);
});

test("activity labels, summaries and filters stay plain strings for text interpolation", () => {
	const nasty = '<img src=x onerror="alert(1)">';
	const entries = [
		{
			call_id: "a",
			state: "done",
			label: `Checking stock for ${nasty}`,
			summary: `Checked stock for ${nasty}`,
			trace: {
				doctype: nasty,
				filters: [`Item is ${nasty}`],
				row_count: 1,
				total_count: null,
			},
		},
		{ call_id: "b", state: "running", label: `Reading ${nasty}` },
	];
	assert.equal(collapsed_line(entries).label, `Reading ${nasty}`);
	assert.equal(collapsed_line(entries.slice(0, 1)).label, `Checked stock for ${nasty}`);
	const [row] = trace_entries(entries);
	assert.equal(row.summary, `Checked stock for ${nasty}`);
	assert.equal(row.record_type, nasty);
	assert.deepEqual(row.filters, [`Item is ${nasty}`]);
});

const SESSION_PAYLOAD = {
	ok: true,
	server_now: "2026-12-10T03:00:00.000Z",
	session: { session: S, title: "Stock", status: "open", closed_reason: null },
	turns: [
		{
			turn: "turn_1111111111111111",
			status: "completed",
			user_text: "How much 310UB40?",
			page: null,
			activity: [
				{
					call_id: "c1",
					state: "done",
					label: "Checking",
					summary: "Checked stock",
					trace: null,
					refs: [],
				},
			],
			text: "312 m.",
			refs: [{ doctype: "Bin", name: "B-1" }],
			error: null,
			last_seq: 9,
		},
		{
			turn: "turn_2222222222222222",
			status: "failed",
			user_text: "Overdue?",
			activity: [],
			text: "",
			refs: [],
			error: {
				code: "model_unreachable",
				message: "Couldn't reach the model.",
				retryable: true,
			},
			last_seq: 3,
		},
		{
			turn: T,
			status: "running",
			user_text: "Can we build 20?",
			activity: [{ call_id: "c9", state: "running", label: "Reading the BOM" }],
			text: "PF-18 uses",
			refs: [],
			error: null,
			last_seq: 6,
		},
	],
	actions: [],
};

test("recovery rebuilds completed, failed and running turns from get_session", () => {
	const state = turns.make_state();
	state.session = S;
	turns.begin_sync(state);
	assert.equal(turns.load_session(state, structuredClone(SESSION_PAYLOAD), 100), "loaded");
	assert.equal(state.turns.length, 3);
	const [done, failed, running] = state.turns;
	assert.equal(done.status, "completed");
	assert.equal(done.text, "312 m.");
	assert.equal(failed.status, "failed");
	assert.equal(turns.can_retry(failed), true);
	assert.equal(running.status, "running");
	assert.equal(running.last_seq, 6);
	assert.equal(turns.is_busy(state), true);
	// Only events after the snapshot apply.
	assert.equal(
		turns.apply_event(state, event("text_delta", 6, { text: " old" }), 101),
		"ignored"
	);
	assert.equal(
		turns.apply_event(state, event("text_delta", 7, { text: " 14" }), 102),
		"applied"
	);
	assert.equal(running.text, "PF-18 uses 14");
});

test("events that arrive during a reload wait for it and then apply", () => {
	const state = turns.make_state();
	state.session = S;
	turns.begin_sync(state);
	assert.equal(turns.apply_event(state, event("text_delta", 7, { text: " 14" }), 1), "buffered");
	assert.equal(
		turns.apply_event(state, event("text_delta", 6, { text: " stale" }), 1),
		"buffered"
	);
	assert.equal(turns.load_session(state, structuredClone(SESSION_PAYLOAD), 2), "loaded");
	assert.equal(state.turns[2].text, "PF-18 uses 14");
	assert.equal(state.buffer.length, 0);
});

test("recovery keeps a local turn that is further along than the snapshot", () => {
	const { state, turn } = started();
	for (let seq = 1; seq <= 8; seq++) {
		const type = seq === 1 ? "turn_started" : "text_delta";
		turns.apply_event(
			state,
			event(type, seq, seq === 1 ? { client_ref: "fm-1" } : { text: "." }),
			seq
		);
	}
	turns.begin_sync(state);
	turns.load_session(state, structuredClone(SESSION_PAYLOAD), 200);
	assert.equal(state.turns.filter((t) => t.turn === T).length, 1);
	assert.equal(turn.last_seq, 8);
	assert.equal(turn.text, ".......");
});

test("recovery shows a closed conversation and forgets a missing one", () => {
	const state = turns.make_state();
	state.session = S;
	const payload = structuredClone(SESSION_PAYLOAD);
	payload.session.closed_reason = "session_full";
	turns.begin_sync(state);
	turns.load_session(state, payload, 1);
	assert.equal(state.closed.code, "session_full");
	assert.match(state.closed.message, /length limit/);

	turns.begin_sync(state);
	assert.equal(
		turns.load_session(state, { ok: false, error: { code: "not_found", message: "Gone" } }, 2),
		"not_found"
	);
	assert.equal(state.session, null);
	assert.equal(state.turns.length, 0);
	assert.equal(state.closed, null);
});

test("the watchdog waits through slow activity and asks the server after 45 seconds of silence", () => {
	const { state, turn } = started();
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 1000);
	assert.equal(turns.is_quiet(turn, 1000 + turns.QUIET_AFTER_MS - 1), false);
	assert.equal(turns.is_quiet(turn, 1000 + turns.QUIET_AFTER_MS), true);
	// Activity keeps arriving every 30 seconds: no reload.
	turns.apply_event(
		state,
		event("activity", 2, { call_id: "a", state: "running", label: "Reading" }),
		31000
	);
	turns.apply_event(
		state,
		event("activity", 3, { call_id: "a", state: "done", label: "Reading", summary: "Read" }),
		61000
	);
	assert.equal(turns.needs_resync(state, 61000 + 44999), false);
	assert.equal(turns.needs_resync(state, 61000 + turns.RESYNC_AFTER_MS), true);
	// The server could not be reached: the composer is released, and a late event revives the turn.
	turns.mark_stalled(state, 61000 + turns.RESYNC_AFTER_MS, "No reply yet.");
	assert.equal(turn.status, "failed");
	assert.equal(turns.is_busy(state), false);
	turns.apply_event(state, event("text_delta", 4, { text: "Back" }), 200000);
	assert.equal(turn.status, "running");
	assert.equal(turn.text, "Back");
});

test("a new conversation clears the old one", () => {
	const { state } = started();
	state.closed = { code: "session_full", message: "Full" };
	turns.new_conversation(state);
	assert.equal(state.session, null);
	assert.equal(state.turns.length, 0);
	assert.equal(state.closed, null);
});
