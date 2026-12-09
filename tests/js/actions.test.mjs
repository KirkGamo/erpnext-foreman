// Proposals in the panel: dockets drawn from action_proposed, decisions from action_updated and
// the action endpoints, restore from get_session, and what the docket shows (turns.js, client.js,
// docket.js). Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import * as turns from "../../foreman/public/js/foreman/turns.js";
import { make_client } from "../../foreman/public/js/foreman/client.js";
import {
	cell_view,
	docket_labels,
	docket_tag,
	field_view,
	local_datetime,
	receipt_chip,
} from "../../foreman/public/js/foreman/docket.js";

const S = "ses_aaaaaaaaaaaaaaaa";
const T = "turn_bbbbbbbbbbbbbbbb";
const NOW = Date.parse("2026-12-10T01:00:00Z");

function event(type, seq, fields = {}, turn = T, session = S) {
	return { v: 1, session, turn, seq, type, ...fields };
}

function proposal(fields = {}) {
	return {
		id: "act_1",
		turn: T,
		call_id: "call_1",
		status: "pending",
		kind: "create",
		doctype: "Purchase Order",
		title: "Purchase order",
		noun: "purchase order",
		primary_label: "Create draft purchase order",
		done_label: "Draft purchase order created",
		fields: [],
		items: null,
		totals: [],
		currency: "NZD",
		notice: null,
		expires_at: "2026-12-10T01:30:00Z",
		decided_at: null,
		doc: null,
		message: null,
		payload_hash: "a".repeat(64),
		can_discard_draft: false,
		...fields,
	};
}

const EXECUTED = {
	status: "executed",
	decided_at: "2026-12-10T01:02:00Z",
	doc: {
		doctype: "Purchase Order",
		name: "PUR-ORD-2026-00041",
		title: null,
		status: "Draft",
		indicator: "red",
	},
	can_discard_draft: true,
};

// A conversation with one running turn that has proposed a purchase order.
function proposed() {
	const state = turns.make_state();
	state.session = S;
	const turn = turns.add_local_turn(state, { text: "Order bolts", client_ref: "fm-1", now: 0 });
	turns.accept_response(state, turn, { ok: true, session: S, turn: T }, 1);
	turns.apply_event(state, event("turn_started", 1, { client_ref: "fm-1" }), 2);
	turns.apply_event(state, event("action_proposed", 2, { action: proposal() }), 3);
	return { state, turn };
}

test("action_proposed draws a docket on its turn", () => {
	const { turn } = proposed();
	assert.equal(turn.actions.length, 1);
	assert.equal(turn.actions[0].status, "pending");
});

test("the finished answer is announced with the proposal first", () => {
	const { state } = proposed();
	turns.apply_event(state, event("turn_completed", 3, { text: "Ready for you to check." }), 4);
	assert.equal(
		state.announcement,
		"Purchase order proposal waiting for your sign-off. Ready for you to check."
	);
});

test("action_updated has no seq, comes after the turn ended, and is read out once", () => {
	const { state, turn } = proposed();
	turns.apply_event(state, event("turn_completed", 3, { text: "Ready." }), 4);
	const count = state.announcements;
	const update = { ...event("action_updated", null), action: proposal(EXECUTED) };
	assert.equal(turns.apply_event(state, update, 5), "applied");
	assert.equal(turn.actions[0].status, "executed");
	assert.equal(state.announcement, "Draft purchase order PUR-ORD-2026-00041 created.");
	assert.equal(state.announcements, count + 1);
	// The same update again (the HTTP answer and the event both bring it) changes nothing.
	assert.equal(turns.apply_event(state, update, 6), "applied");
	assert.equal(state.announcements, count + 1);
	assert.equal(turn.actions.length, 1);
});

test("action_updated for another conversation or without an action is ignored", () => {
	const { state, turn } = proposed();
	const other = {
		...event("action_updated", null, {}, T, "ses_other"),
		action: proposal(EXECUTED),
	};
	assert.equal(turns.apply_event(state, other, 5), "ignored");
	assert.equal(turns.apply_event(state, { ...event("action_updated", null) }, 5), "ignored");
	assert.equal(turn.actions[0].status, "pending");
});

test("action_updated for a turn the panel has not drawn asks for the conversation", () => {
	const { state } = proposed();
	const update = {
		...event("action_updated", null, {}, "turn_cccccccccccccccc"),
		action: proposal({ turn: "turn_cccccccccccccccc" }),
	};
	assert.equal(turns.apply_event(state, update, 5), "gap");
});

test("action_updated waits in the buffer while the conversation reloads", () => {
	const { state } = proposed();
	turns.begin_sync(state);
	const update = { ...event("action_updated", null), action: proposal(EXECUTED) };
	assert.equal(turns.apply_event(state, update, 5), "buffered");
});

test("get_session restores dockets on their turns, in every status", () => {
	const state = turns.make_state();
	state.session = S;
	const second = "turn_cccccccccccccccc";
	const payload = {
		ok: true,
		server_now: "2026-12-10T01:00:05Z",
		session: { session: S, title: "x", status: "open", closed_reason: null },
		turns: [
			{
				turn: T,
				status: "completed",
				user_text: "Order bolts",
				text: "Ready.",
				last_seq: 3,
			},
			{ turn: second, status: "completed", user_text: "Quote", text: "Ready.", last_seq: 3 },
		],
		actions: [
			proposal(EXECUTED),
			proposal({ id: "act_2", turn: second, status: "discarded" }),
			{ id: "act_bad" },
		],
	};
	assert.equal(turns.load_session(state, payload, NOW), "loaded");
	assert.equal(state.turns[0].actions[0].status, "executed");
	assert.equal(state.turns[1].actions[0].status, "discarded");
	assert.equal(state.clock_offset, 5000);
});

test("a pending proposal past its time shows expired, corrected for the server clock", () => {
	const state = turns.make_state();
	const action = proposal();
	const expires = Date.parse(action.expires_at);
	assert.equal(turns.action_view_status(state, action, expires - 1000), "pending");
	assert.equal(turns.action_view_status(state, action, expires), "expired");
	state.clock_offset = 2000;
	assert.equal(turns.action_view_status(state, action, expires - 1000), "expired");
	assert.equal(turns.action_view_status(state, proposal(EXECUTED), expires + 1), "executed");
});

test("outcome words follow the button: create draft leads to draft created", () => {
	assert.equal(
		turns.action_outcome_text(proposal(EXECUTED)),
		"Draft purchase order PUR-ORD-2026-00041 created."
	);
	assert.equal(
		turns.action_outcome_text(proposal({ status: "discarded" })),
		"Purchase order proposal discarded."
	);
	assert.equal(
		turns.action_outcome_text(proposal({ ...EXECUTED, status: "draft_discarded" })),
		"Draft purchase order PUR-ORD-2026-00041 discarded."
	);
	const task = proposal({
		doctype: "Task",
		noun: "task",
		status: "draft_discarded",
		doc: { doctype: "Task", name: "TASK-2026-00031", status: null },
	});
	assert.equal(turns.action_outcome_text(task), "Task TASK-2026-00031 deleted.");
	assert.equal(
		turns.action_outcome_text(proposal({ status: "failed", message: "Prices have changed." })),
		"Prices have changed."
	);
});

// The client against a stubbed server.
function setup() {
	const { state } = proposed();
	const calls = [];
	const client = make_client({
		state,
		storage: { get: () => null, set: () => {} },
		now: () => NOW,
		new_ref: () => "fm-x",
		messages: {
			send_failed: () => "Couldn't send",
			stalled: () => "No reply yet",
			new_conversation: () => "New conversation started.",
			action_failed: () => "Couldn't reach ERPNext. Nothing was changed. Try again.",
		},
		call(method, args, type) {
			return new Promise((resolve, reject) =>
				calls.push({ method, args, type, resolve, reject })
			);
		},
	});
	return { state, client, calls, action: () => state.turns[0].actions[0] };
}

test("confirm posts the action and the docket's hash, once at a time", async () => {
	const t = setup();
	const pending = t.client.confirm("act_1");
	assert.equal(t.client.confirm("act_1"), null);
	assert.equal(t.calls.length, 1);
	assert.deepEqual(t.calls[0].args, { action: "act_1", payload_hash: "a".repeat(64) });
	assert.equal(t.calls[0].method, "confirm_action");
	assert.equal(t.calls[0].type, "POST");
	assert.equal(t.state.action_requests.act_1, "confirm");
	t.calls[0].resolve({ ok: true, action: proposal(EXECUTED) });
	assert.equal(await pending, true);
	assert.equal(t.action().status, "executed");
	assert.equal(t.state.action_requests.act_1, undefined);
});

test("a stale proposal fails on the docket without a second notice", async () => {
	const t = setup();
	const pending = t.client.confirm("act_1");
	const failed = proposal({ status: "failed", message: "Prices or defaults have changed." });
	t.calls[0].resolve({
		ok: false,
		error: { code: "changed", message: "Prices or defaults have changed." },
		action: failed,
	});
	assert.equal(await pending, false);
	assert.equal(t.action().status, "failed");
	assert.equal(t.state.action_errors.act_1, undefined);
	assert.equal(t.state.announcement, "Prices or defaults have changed.");
});

test("an expired proposal is shown expired when the server says so", async () => {
	const t = setup();
	const pending = t.client.confirm("act_1");
	t.calls[0].resolve({
		ok: false,
		error: { code: "not_pending", message: "This proposal expired." },
		action: proposal({ status: "expired" }),
	});
	await pending;
	assert.equal(t.action().status, "expired");
});

test("a refused draft deletion keeps the receipt and shows why", async () => {
	const t = setup();
	turns.apply_action(t.state, t.state.turns[0], proposal(EXECUTED));
	const pending = t.client.discard_draft("act_1");
	assert.equal(t.calls[0].method, "discard_draft");
	assert.deepEqual(t.calls[0].args, { action: "act_1" });
	t.calls[0].resolve({
		ok: false,
		error: { code: "not_draft", message: "The document is no longer a draft." },
		action: proposal(EXECUTED),
	});
	assert.equal(await pending, false);
	assert.equal(t.action().status, "executed");
	assert.equal(t.state.action_errors.act_1, "The document is no longer a draft.");
});

test("a lost connection leaves the proposal pending and says nothing changed", async () => {
	const t = setup();
	const pending = t.client.discard("act_1");
	assert.equal(t.calls[0].method, "discard_action");
	t.calls[0].reject(new Error("offline"));
	assert.equal(await pending, false);
	assert.equal(t.action().status, "pending");
	assert.equal(
		t.state.action_errors.act_1,
		"Couldn't reach ERPNext. Nothing was changed. Try again."
	);
	// The buttons work again.
	assert.notEqual(t.client.discard("act_1"), null);
});

test("an unknown action is not sent", () => {
	const t = setup();
	assert.equal(t.client.confirm("act_unknown"), null);
	assert.equal(t.calls.length, 0);
});

test("the tag shows Proposal, then the document number", () => {
	assert.equal(docket_tag("pending", proposal()), "Proposal");
	assert.equal(docket_tag("executed", proposal(EXECUTED)), "PUR-ORD-2026-00041");
	assert.equal(docket_tag("failed", proposal()), "Not created");
	assert.equal(docket_tag("expired", proposal()), "Expired");
});

test("buttons carry the record type in their accessible names", () => {
	const labels = docket_labels(proposal(EXECUTED));
	assert.equal(labels.primary, "Create draft purchase order");
	assert.equal(labels.change, "Change purchase order");
	assert.equal(labels.discard, "Discard purchase order proposal");
	assert.equal(labels.undo, "Discard draft");
	assert.equal(labels.undo_label, "Discard draft purchase order PUR-ORD-2026-00041");
	assert.equal(labels.receipt, "Draft purchase order created");
});

test("the receipt chip links the draft with its status", () => {
	const chip = receipt_chip(proposal(EXECUTED), (indicator) => `c-${indicator}`);
	assert.equal(chip.route, "/desk/purchase-order/PUR-ORD-2026-00041");
	assert.equal(chip.status, "Draft");
	assert.equal(chip.colour, "c-red");
	assert.equal(
		receipt_chip(proposal(), () => "gray"),
		null
	);
});

test("fields and cells are text, links come only from doc values", () => {
	const date = (value) => `d:${value}`;
	assert.deepEqual(
		field_view(
			{
				type: "doc",
				label: "Supplier",
				value: { doctype: "Supplier", name: "Pacific Fasteners Ltd", title: null },
			},
			date
		),
		{
			text: "Pacific Fasteners Ltd",
			route: "/desk/supplier/Pacific%20Fasteners%20Ltd",
			number: false,
		}
	);
	assert.deepEqual(field_view({ type: "date", value: "2026-12-12" }, date), {
		text: "d:2026-12-12",
		route: null,
		number: true,
	});
	// Markup in a value stays text: Vue escapes it.
	assert.equal(field_view({ type: "text", value: "<b>x</b>" }, date).text, "<b>x</b>");
	const formats = { money: (v) => `$${v}`, number: (v) => `${v}`, date };
	const row = { item: "M20 x 60 bolt", code: "FAS-M20-60", qty: 2000, unit: "", rate: 3.12 };
	assert.deepEqual(cell_view({ key: "item", type: "text", sub_key: "code" }, row, formats), {
		text: "M20 x 60 bolt",
		sub: "FAS-M20-60",
		number: false,
	});
	assert.equal(
		cell_view({ key: "qty", type: "number", unit_key: "unit" }, row, formats).text,
		"2000"
	);
	assert.equal(
		cell_view({ key: "qty", type: "number", unit_key: "unit" }, { ...row, unit: "m" }, formats)
			.text,
		"2000 m"
	);
	assert.equal(cell_view({ key: "rate", type: "currency" }, row, formats).text, "$3.12");
});

test("decision times are shown in the user's time zone for Desk's formatter", () => {
	assert.match(local_datetime("2026-12-10T01:02:03Z"), /^2026-12-\d\d \d\d:\d\d:03$/);
	// In the user's ERPNext time zone, not the browser's.
	assert.equal(
		local_datetime("2026-12-09T22:34:54Z", "Pacific/Auckland"),
		"2026-12-10 11:34:54"
	);
	assert.equal(local_datetime("2026-12-09T22:34:54Z", "UTC"), "2026-12-09 22:34:54");
	assert.match(local_datetime("2026-12-09T22:34:54Z", "Not/AZone"), /^2026-12-\d\d /);
	assert.equal(local_datetime("nonsense"), null);
	assert.equal(local_datetime(null), null);
});
