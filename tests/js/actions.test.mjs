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
	docket_view,
	expiry_time,
	local_datetime,
	lost_answer_text,
	readable_date,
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
			action_failed: (kind) => `lost ${kind}`,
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

test("a lost answer says what is not known, then asks the server what happened", async () => {
	const t = setup();
	const pending = t.client.discard("act_1");
	assert.equal(t.calls[0].method, "discard_action");
	t.calls[0].reject(new Error("offline"));
	assert.equal(await pending, false);
	assert.equal(t.action().status, "pending");
	assert.equal(t.state.action_errors.act_1, "lost discard");
	// The panel reloads the conversation to learn the action's real status.
	assert.equal(t.calls[1].method, "get_session");
	// The buttons work again.
	assert.notEqual(t.client.discard("act_1"), null);
});

test("a sign-off whose answer was lost shows the draft once the reload finds it", async () => {
	const t = setup();
	const pending = t.client.confirm("act_1");
	t.calls[0].reject(new Error("offline"));
	await pending;
	assert.equal(t.state.action_errors.act_1, "lost confirm");
	t.calls[1].resolve({
		ok: true,
		server_now: "2026-12-10T01:00:00Z",
		session: { session: S, title: "x", status: "open", closed_reason: null },
		turns: [
			{
				turn: T,
				status: "completed",
				user_text: "Order bolts",
				text: "Ready.",
				last_seq: 3,
			},
		],
		actions: [proposal(EXECUTED)],
	});
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(t.action().status, "executed");
	assert.equal(t.state.action_errors.act_1, undefined);
});

test("the lost-answer wording names what the action makes", () => {
	const order = { doctype: "Purchase Order", noun: "purchase order", draft: true };
	const task = { doctype: "Task", noun: "task", draft: false };
	const comment = { doctype: "Comment", noun: "comment", draft: false };
	assert.equal(
		lost_answer_text("confirm", order),
		"Couldn't reach ERPNext, so it's not certain the draft purchase order was created. Try again: signing off twice creates only one draft purchase order."
	);
	assert.equal(
		lost_answer_text("confirm", task),
		"Couldn't reach ERPNext, so it's not certain the task was created. Try again: signing off twice creates only one task."
	);
	assert.equal(
		lost_answer_text("confirm", comment),
		"Couldn't reach ERPNext, so it's not certain the comment was added. Try again: signing off twice adds only one comment."
	);
	assert.match(lost_answer_text("discard", task), /not certain the proposal was discarded/);
	assert.match(
		lost_answer_text("discard_draft", order),
		/not certain the draft purchase order was discarded/
	);
	assert.match(lost_answer_text("discard_draft", task), /not certain the task was deleted/);
	assert.match(
		lost_answer_text("discard_draft", comment),
		/not certain the comment was deleted/
	);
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
		place: null,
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

// A purchase order to two places, as the server previews it: everything the docket renders comes
// from these fields, never from the model's words.
function two_place_order() {
	return proposal({
		fields: [
			{
				label: "Supplier",
				type: "doc",
				value: { doctype: "Supplier", name: "Pacific Fasteners Ltd", title: null },
			},
			{ label: "Required by", type: "date", value: "2026-12-12" },
		],
		items: {
			columns: [
				{ key: "item", label: "Item", type: "text", sub_key: "code", place_key: "place" },
				{ key: "qty", label: "Qty", type: "number", unit_key: "unit" },
				{ key: "rate", label: "Rate", type: "currency" },
				{ key: "amount", label: "Amount", type: "currency" },
			],
			rows: [
				{
					item: "M20 x 60 bolt",
					code: "FAS-M20-60",
					qty: 2000,
					unit: "ea",
					rate: 3.12,
					amount: 6240,
					place: "Deliver to Consumables Store - TRS",
				},
				{
					item: "Flat bar 50 x 6",
					code: "FB-50-6",
					qty: 12,
					unit: "m",
					rate: 9.5,
					amount: 114,
					place: "Deliver to Raw Steel Yard - TRS",
				},
			],
		},
		totals: [
			{ label: "Subtotal", type: "currency", value: 6354 },
			{ label: "GST 15%", type: "currency", value: 953.1 },
			{ label: "Total", type: "currency", value: 7307.1, emphasis: true },
		],
		assumptions: [
			"Required by 12 Dec, from a 2-day lead time.",
			7,
			"GST from NZ GST 15% - TRS.",
		],
		notes: ["This order brings projected stock from -174 to 1,826."],
		warnings: ["Pacific Fasteners Ltd has never supplied FB-50-6."],
	});
}

const FORMATS = {
	money: (v) => `$${Number(v).toFixed(2)}`,
	number: (v) => `${v}`,
	date: readable_date,
};

test("the docket renders amounts, units and the warehouse of each line", () => {
	const view = docket_view(two_place_order(), FORMATS);
	assert.deepEqual(
		view.columns.map((c) => c.label),
		["Item", "Qty", "Rate", "Amount"]
	);
	assert.deepEqual(view.rows[0], [
		{
			text: "M20 x 60 bolt",
			sub: "FAS-M20-60",
			place: "Deliver to Consumables Store - TRS",
			number: false,
		},
		{ text: "2000 ea", sub: null, place: null, number: true },
		{ text: "$3.12", sub: null, place: null, number: true },
		{ text: "$6240.00", sub: null, place: null, number: true },
	]);
	assert.equal(view.rows[1][0].place, "Deliver to Raw Steel Yard - TRS");
	assert.equal(view.rows[1][1].text, "12 m");
	assert.equal(view.rows[1][3].text, "$114.00");
	assert.deepEqual(
		view.totals.map((t) => [t.label, t.text, t.emphasis]),
		[
			["Subtotal", "$6354.00", false],
			["GST 15%", "$953.10", false],
			["Total", "$7307.10", true],
		]
	);
	assert.equal(view.fields[1].view.text, "12 Dec 2026");
});

test("the docket lists what was assumed, then notes and warnings, as text", () => {
	const view = docket_view(two_place_order(), FORMATS);
	// Only strings are shown; anything else in the list is dropped.
	assert.deepEqual(view.assumptions, [
		"Required by 12 Dec, from a 2-day lead time.",
		"GST from NZ GST 15% - TRS.",
	]);
	assert.deepEqual(view.notes, ["This order brings projected stock from -174 to 1,826."]);
	assert.deepEqual(view.warnings, ["Pacific Fasteners Ltd has never supplied FB-50-6."]);
	const bare = docket_view(proposal(), FORMATS);
	assert.deepEqual([bare.assumptions, bare.notes, bare.warnings, bare.rows], [[], [], [], []]);
});

test("lines to one place carry no warehouse of their own", () => {
	const order = two_place_order();
	order.items.columns[0] = { key: "item", label: "Item", type: "text", sub_key: "code" };
	assert.equal(docket_view(order, FORMATS).rows[0][0].place, null);
});

test("dates read as on paper and expiry in the user's time zone", () => {
	assert.equal(readable_date("2026-12-12"), "12 Dec 2026");
	assert.equal(readable_date("2027-01-05"), "5 Jan 2027");
	assert.equal(readable_date(""), "");
	assert.equal(readable_date("soon"), "soon");
	assert.equal(expiry_time("2026-12-10T01:44:00Z", "Pacific/Auckland"), "2:44 pm");
	assert.equal(expiry_time("2026-12-09T11:05:00Z", "Pacific/Auckland"), "12:05 am");
	assert.equal(expiry_time("2026-12-10T01:44:00Z", "UTC"), "1:44 am");
	assert.equal(expiry_time("nonsense", "UTC"), "");
	assert.match(expiry_time("2026-12-10T01:44:00Z", "Not/AZone"), /^\d{1,2}:44 [ap]m$/);
});

test("a replaced proposal says so and cannot be decided", () => {
	const replaced = proposal({ status: "superseded" });
	assert.equal(docket_tag("superseded", replaced), "Replaced");
	assert.equal(turns.action_outcome_text(replaced), "Replaced by a newer proposal.");
	const state = turns.make_state();
	assert.equal(turns.action_view_status(state, replaced, NOW), "superseded");
});

test("a draft that is gone or discarded keeps its name and has no link", () => {
	const gone = proposal({
		...EXECUTED,
		doc: null,
		doc_gone: true,
		draft: true,
		draft_name: "PUR-ORD-2026-00041",
	});
	assert.equal(
		receipt_chip(gone, () => "gray"),
		null
	);
	assert.equal(turns.is_draft(gone), true);
	const discarded = proposal({
		...EXECUTED,
		status: "draft_discarded",
		doc: null,
		draft: true,
		draft_name: "PUR-ORD-2026-00041",
	});
	assert.equal(
		turns.action_outcome_text(discarded),
		"Draft purchase order PUR-ORD-2026-00041 discarded."
	);
});

// A change to draft PUR-ORD-2026-00041 as the server previews it (contracts 4.1, kind update):
// one line changed, one added, one removed, two left alone, totals before and after.
function change_order(fields = {}) {
	return proposal({
		kind: "update",
		title: "Change to purchase order",
		primary_label: "Update draft purchase order",
		done_label: "Draft purchase order updated",
		target: { doctype: "Purchase Order", name: "PUR-ORD-2026-00041", status: "Draft" },
		fields: [
			{
				label: "Draft",
				type: "doc",
				value: { doctype: "Purchase Order", name: "PUR-ORD-2026-00041", title: null },
			},
			{ label: "Required by", type: "date", value: "2026-12-14", previous: "2026-12-12" },
			{ label: "Deliver to", type: "text", value: "Consumables Store - TRS" },
		],
		items: {
			columns: [
				{ key: "item", label: "Item", type: "text", sub_key: "code" },
				{ key: "qty", label: "Qty", type: "number", unit_key: "unit" },
				{ key: "rate", label: "Rate", type: "currency" },
				{ key: "amount", label: "Amount", type: "currency" },
			],
			rows: [
				{
					item: "M20 x 60 bolt",
					code: "FAS-M20-60",
					unit: "ea",
					qty: 2500,
					rate: 3.12,
					amount: 7800,
					change: "changed",
					previous: { qty: 2000, amount: 6240 },
				},
				{
					item: "M16 nut",
					code: "FAS-M16-NUT",
					unit: "ea",
					qty: 100,
					rate: 0.4,
					amount: 40,
					change: "removed",
				},
				{
					item: "M20 washer",
					code: "FAS-M20-WSH",
					unit: "ea",
					qty: 2500,
					rate: 0.2,
					amount: 500,
					change: "added",
				},
			],
			unchanged: 2,
		},
		totals: [
			{ label: "Subtotal", type: "currency", value: 7800, previous: 6240 },
			{ label: "GST 15%", type: "currency", value: 1170, previous: 936 },
			{ label: "Total", type: "currency", value: 8970, previous: 7176, emphasis: true },
		],
		...fields,
	});
}

test("a change docket says in words which lines changed, were added or were removed", () => {
	const view = docket_view(change_order(), FORMATS);
	assert.deepEqual(
		view.marks.map((mark) => mark && [mark.kind, mark.word]),
		[
			["changed", "Changed"],
			["removed", "Removed"],
			["added", "Added"],
		]
	);
	// The changed figures carry what they were; the rate did not move, so it carries nothing.
	assert.equal(view.rows[0][1].text, "2500 ea");
	assert.equal(view.rows[0][1].was, "was 2000 ea");
	assert.equal(view.rows[0][2].was, undefined);
	assert.equal(view.rows[0][3].text, "$7800.00");
	assert.equal(view.rows[0][3].was, "was $6240.00");
	// Added and removed lines show their own figures, with no earlier ones.
	assert.equal(view.rows[1][1].text, "100 ea");
	assert.equal(view.rows[1][1].was, undefined);
	assert.equal(view.rows[2][3].text, "$500.00");
	assert.equal(view.unchanged, "2 other lines unchanged.");
});

test("a change docket shows totals before and after, and dates that moved", () => {
	const view = docket_view(change_order(), FORMATS);
	assert.equal(view.compare, true);
	assert.deepEqual(
		view.totals.map((t) => [t.label, t.before, t.text, t.emphasis]),
		[
			["Subtotal", "$6240.00", "$7800.00", false],
			["GST 15%", "$936.00", "$1170.00", false],
			["Total", "$7176.00", "$8970.00", true],
		]
	);
	assert.equal(view.fields[1].view.text, "14 Dec 2026");
	assert.equal(view.fields[1].was, "was 12 Dec 2026");
	assert.equal(view.fields[0].was, undefined);
	assert.equal(view.fields[2].was, undefined);
	const cleared = change_order();
	cleared.fields[1] = {
		label: "Required by",
		type: "date",
		value: "2026-12-14",
		previous: null,
	};
	assert.equal(docket_view(cleared, FORMATS).fields[1].was, "was none");
});

test("one unchanged line is counted in the singular, and none is not mentioned", () => {
	const one = change_order();
	one.items.unchanged = 1;
	assert.equal(docket_view(one, FORMATS).unchanged, "1 other line unchanged.");
	const none = change_order();
	none.items.unchanged = 0;
	assert.equal(docket_view(none, FORMATS).unchanged, null);
});

test("a new draft's docket has no change marks or before figures", () => {
	const view = docket_view(two_place_order(), FORMATS);
	assert.equal(view.compare, false);
	assert.deepEqual(view.marks, [null, null]);
	assert.equal(view.unchanged, null);
	assert.equal(view.totals[0].before, undefined);
});

test("a change is signed off with the verb it does, and says it stays a draft", () => {
	const order = change_order();
	const labels = docket_labels(order);
	assert.equal(labels.primary, "Update draft purchase order");
	assert.equal(labels.receipt, "Draft purchase order updated");
	assert.equal(labels.nothing, "Nothing was changed.");
	assert.equal(docket_labels({ ...order, done_label: null }).receipt, "Updated");
	assert.equal(docket_labels(proposal()).nothing, "Nothing was created.");
	assert.equal(docket_tag("failed", order), "Not updated");
	assert.equal(docket_tag("failed", proposal()), "Not created");
	const signed = change_order({
		...EXECUTED,
		doc: { doctype: "Purchase Order", name: "PUR-ORD-2026-00041", status: "Draft" },
		draft: true,
	});
	assert.equal(
		turns.action_outcome_text(signed),
		"Draft purchase order PUR-ORD-2026-00041 updated. It is still a draft."
	);
	assert.equal(
		turns.action_outcome_text(change_order({ status: "failed" })),
		"Nothing was changed."
	);
	assert.match(
		lost_answer_text("confirm", signed),
		/not certain the draft purchase order was updated/
	);
	assert.match(lost_answer_text("confirm", signed), /changes it only once/);
});
