// The panel's conversation with the server (client.js), against a stubbed `call`, storage and
// clock. Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import * as turns from "../../foreman/public/js/foreman/turns.js";
import { make_client, MAX_RESYNC_ATTEMPTS } from "../../foreman/public/js/foreman/client.js";

const S = "ses_aaaaaaaaaaaaaaaa";
const T = "turn_bbbbbbbbbbbbbbbb";

function event(type, seq, fields = {}, turn = T, session = S) {
	return { v: 1, session, turn, seq, type, ...fields };
}

const session_payload = (last_seq = 2, status = "running") => ({
	ok: true,
	session: { session: S, title: "x", status: "open", closed_reason: null },
	turns: [
		{
			turn: T,
			status,
			user_text: "Hi",
			activity: [],
			text: "",
			refs: [],
			error: null,
			last_seq,
		},
	],
	actions: [],
});

// A client whose server calls wait until the test answers them.
function setup({ remembered = null } = {}) {
	const state = turns.make_state();
	const calls = [];
	const stored = new Map(remembered ? [["session", remembered]] : []);
	let clock = 1000;
	let refs = 0;
	const client = make_client({
		state,
		storage: {
			get: (name) => stored.get(name) ?? null,
			set: (name, value) => (value === null ? stored.delete(name) : stored.set(name, value)),
		},
		now: () => clock,
		new_ref: () => `fm-${++refs}`,
		messages: {
			send_failed: () => "Couldn't send",
			stalled: () => "No reply yet",
			new_conversation: () => "New conversation started.",
		},
		call(method, args, type) {
			return new Promise((resolve, reject) => {
				calls.push({ method, args, type, resolve, reject });
			});
		},
	});
	const settle = () => new Promise((done) => setImmediate(done));
	return {
		state,
		client,
		calls,
		stored,
		settle,
		advance: (ms) => (clock += ms),
		methods: () => calls.map((c) => c.method),
		last: (method) => calls.filter((c) => c.method === method).pop(),
	};
}

test("a send posts the message and remembers the conversation", async () => {
	const t = setup();
	t.client.send("Hi", { view: "list", doctype: "Item", docname: null, route: "/desk/item" });
	const post = t.last("send_message");
	assert.equal(post.args.text, "Hi");
	assert.equal(post.args.client_ref, "fm-1");
	assert.equal(post.args.session, undefined);
	assert.match(post.args.page, /"doctype":"Item"/);
	post.resolve({ ok: true, session: S, turn: T });
	await t.settle();
	assert.equal(t.state.session, S);
	assert.equal(t.stored.get("session"), S);
	assert.equal(t.state.turns[0].status, "running");
});

test("Stop pressed while sending reaches the server once the turn has an id", async () => {
	const t = setup();
	t.client.send("Hi");
	t.client.stop();
	assert.deepEqual(t.methods(), ["send_message"]);
	t.last("send_message").resolve({ ok: true, session: S, turn: T });
	await t.settle();
	assert.deepEqual(t.last("stop_turn").args, { turn: T });
	t.client.stop();
	assert.equal(t.calls.filter((c) => c.method === "stop_turn").length, 1);
});

test("New conversation while a send is in flight stops it and does not bring it back", async () => {
	const t = setup();
	t.client.send("Old question");
	t.client.new_conversation();
	assert.equal(t.state.turns.length, 0);
	assert.equal(t.state.announcement, "New conversation started.");
	t.last("send_message").resolve({ ok: true, session: S, turn: T });
	await t.settle();
	// The old turn is stopped on the server and stays out of the new conversation.
	assert.deepEqual(t.last("stop_turn").args, { turn: T });
	assert.equal(t.state.session, null);
	assert.equal(t.stored.has("session"), false);
	t.client.on_event(event("turn_started", 1, { client_ref: "fm-1" }));
	t.client.on_event(event("text_delta", 2, { text: "Old answer" }));
	assert.equal(t.state.turns.length, 0);
});

test("New conversation with a named running turn stops it straight away", async () => {
	const t = setup();
	t.client.send("Hi");
	t.last("send_message").resolve({ ok: true, session: S, turn: T });
	await t.settle();
	t.client.new_conversation();
	assert.deepEqual(t.last("stop_turn").args, { turn: T });
	assert.equal(t.state.session, null);
});

test("a failed POST whose turn the server started comes back with its events", async () => {
	const t = setup();
	t.client.send("Hi");
	t.last("send_message").reject(new Error("network"));
	await t.settle();
	assert.equal(t.state.turns[0].status, "rejected");
	assert.equal(t.state.restore_draft, "Hi");
	t.client.on_event(event("turn_started", 1, { client_ref: "fm-1" }));
	assert.equal(t.state.turns[0].status, "running");
	assert.equal(t.stored.get("session"), S);
});

test("resend keeps the client_ref, or asks the server when the turn is already named", async () => {
	const t = setup();
	t.client.send("Hi");
	t.last("send_message").reject(new Error("network"));
	await t.settle();
	t.client.resend(t.state.turns[0]);
	assert.equal(t.last("send_message").args.client_ref, "fm-1");
	assert.equal(t.calls.filter((c) => c.method === "send_message").length, 2);

	const u = setup();
	u.client.send("Hi");
	u.client.on_event(event("turn_started", 1, { client_ref: "fm-1" }));
	u.last("send_message").reject(new Error("network"));
	await u.settle();
	u.client.resend(u.state.turns[0]);
	assert.equal(u.calls.filter((c) => c.method === "send_message").length, 1);
	assert.deepEqual(u.last("get_session").args, { session: S });
});

test("a gap reloads the conversation, and repeated gaps stop after a few attempts", async () => {
	const t = setup();
	t.state.session = S;
	t.client.on_event(event("text_delta", 5, { text: "x" }));
	let rounds = 0;
	while (t.last("get_session") && rounds < 10) {
		const pending = t.calls.filter((c) => c.method === "get_session" && !c.done);
		if (!pending.length) break;
		const request = pending[0];
		request.done = true;
		// Each reload comes back with a newer event already missing again.
		t.client.on_event(event("text_delta", 20 + rounds, { text: "y" }));
		request.resolve(session_payload(2));
		await t.settle();
		rounds += 1;
	}
	assert.equal(
		t.calls.filter((c) => c.method === "get_session").length,
		MAX_RESYNC_ATTEMPTS + 1
	);
});

test("the watchdog asks the server about a silent turn and marks it stalled if that fails", async () => {
	const t = setup();
	t.client.send("Hi");
	t.last("send_message").resolve({ ok: true, session: S, turn: T });
	await t.settle();
	t.advance(turns.RESYNC_AFTER_MS - 1);
	assert.equal(t.client.tick(), null);
	t.advance(1);
	t.client.tick();
	const request = t.last("get_session");
	assert.ok(request);
	request.reject(new Error("offline"));
	await t.settle();
	const turn = t.state.turns[0];
	assert.equal(turn.status, "failed");
	assert.equal(turn.error.code, "stalled");
	assert.equal(t.state.announcement, "No reply yet");
	// A late event brings it back.
	t.client.on_event(event("turn_started", 1));
	assert.equal(turn.status, "running");
});

test("the watchdog's reload settles a silent turn that has in fact finished", async () => {
	const t = setup();
	t.client.send("Hi");
	t.last("send_message").resolve({ ok: true, session: S, turn: T });
	await t.settle();
	t.advance(turns.RESYNC_AFTER_MS);
	t.client.tick();
	const payload = session_payload(5, "completed");
	payload.turns[0].text = "Done";
	t.last("get_session").resolve(payload);
	await t.settle();
	assert.equal(t.state.turns[0].status, "completed");
	assert.equal(t.state.turns[0].text, "Done");
});

test("opening the panel or a reconnect recovers the remembered conversation", async () => {
	const t = setup({ remembered: S });
	t.client.recover();
	assert.deepEqual(t.last("get_session").args, { session: S });
	t.last("get_session").resolve(session_payload(2));
	await t.settle();
	assert.equal(t.state.turns.length, 1);
	// A reconnect while nothing is loading asks again.
	t.client.recover();
	assert.equal(t.calls.filter((c) => c.method === "get_session").length, 2);
});

test("a remembered conversation that is gone is forgotten", async () => {
	let reset = 0;
	const t = setup({ remembered: S });
	const client = make_client({
		state: t.state,
		storage: {
			get: (n) => t.stored.get(n) ?? null,
			set: (n, v) => (v === null ? t.stored.delete(n) : t.stored.set(n, v)),
		},
		now: () => 1,
		new_ref: () => "fm-x",
		messages: { send_failed: () => "", stalled: () => "", new_conversation: () => "" },
		on_reset: () => (reset += 1),
		call: () => Promise.resolve({ ok: false, error: { code: "not_found", message: "Gone" } }),
	});
	await client.recover();
	assert.equal(t.state.session, null);
	assert.equal(t.stored.has("session"), false);
	assert.equal(reset, 1);
});

test("a prompt from outside the panel waits for the remembered conversation, then follows it", async () => {
	const t = setup({ remembered: S });
	// Opening the panel starts the reload; the workspace's prompt arrives before it answers.
	t.client.recover();
	const asked = t.client.ask("How much 310UB40 do we have and where?");
	await t.settle();
	assert.deepEqual(t.methods(), ["get_session"]);
	t.last("get_session").resolve(session_payload(4, "completed"));
	assert.equal(await asked, "sent");
	assert.deepEqual(
		t.state.turns.map((turn) => turn.user_text),
		["Hi", "How much 310UB40 do we have and where?"]
	);
	assert.equal(t.last("send_message").args.session, S);
});

test("a prompt from outside the panel is not sent while a turn is running", async () => {
	const t = setup({ remembered: S });
	const asked = t.client.ask("Which projects are over budget?");
	t.last("get_session").resolve(session_payload(2, "running"));
	assert.equal(await asked, "busy");
	assert.equal(t.state.turns.length, 1);
	assert.equal(t.last("send_message"), undefined);
});

test("a prompt from outside the panel starts a new conversation when the old one is finished", async () => {
	const t = setup({ remembered: S });
	const asked = t.client.ask("Which projects are over budget?");
	const payload = session_payload(4, "completed");
	payload.session.status = "closed";
	payload.session.closed_reason = "session_full";
	t.last("get_session").resolve(payload);
	assert.equal(await asked, "sent");
	assert.deepEqual(
		t.state.turns.map((turn) => turn.user_text),
		["Which projects are over budget?"]
	);
	assert.equal(t.last("send_message").args.session, undefined);
});

test("a tab opened before another tab's first message joins that conversation", async () => {
	const t = setup();
	assert.equal(t.client.has_other_tab_conversation(), false);
	// The other tab sends first and remembers its conversation in the shared storage.
	t.stored.set("session", S);
	assert.equal(t.client.has_other_tab_conversation(), true);
	const asked = t.client.ask("Which projects are over budget?");
	t.last("get_session").resolve(session_payload(4, "completed"));
	assert.equal(await asked, "sent");
	assert.equal(t.last("send_message").args.session, S);
	assert.equal(t.client.has_other_tab_conversation(), false);
});

test("after New conversation, another tab's conversation is not joined", async () => {
	const t = setup({ remembered: S });
	t.client.recover();
	t.last("get_session").resolve(session_payload(4, "completed"));
	await t.settle();
	t.client.new_conversation();
	assert.equal(t.stored.has("session"), false);
	// Another tab opens conversation S2 (a row Ctrl-clicked on the full page) and remembers it.
	t.stored.set("session", "ses_cccccccccccccccc");
	assert.equal(t.client.has_other_tab_conversation(), false);
	// The question typed here starts this tab's own conversation, through ask and recover alike.
	t.client.recover();
	assert.equal(t.state.session, null);
	const asked = t.client.ask("Which projects are over budget?");
	await t.settle();
	assert.equal(await asked, "sent");
	assert.equal(t.state.session, null);
	assert.equal(t.last("send_message").args.session, undefined);
	assert.deepEqual(
		t.state.turns.map((turn) => turn.user_text),
		["Which projects are over budget?"]
	);
	assert.equal(t.calls.filter((c) => c.method === "get_session").length, 1);
});

test("the full page never joins another tab's conversation", async () => {
	const t = setup({ remembered: S });
	// Nothing loaded, as on a fresh /desk/foreman or after expanding an empty drawer.
	assert.equal(t.client.has_other_tab_conversation({ join: false }), false);
	await t.client.recover({ join: false });
	assert.equal(t.state.session, null);
	assert.equal(t.last("get_session"), undefined);
	const asked = t.client.ask("Which projects are over budget?", null, { join: false });
	assert.equal(await asked, "sent");
	assert.equal(t.last("send_message").args.session, undefined);
	// The drawer, opening with nothing loaded, still does.
	assert.equal(setup({ remembered: S }).client.has_other_tab_conversation(), true);
});

// The full page's list: switching between the user's conversations.

const S2 = "ses_cccccccccccccccc";
const T2 = "turn_dddddddddddddddd";

function other_payload(text = "Other question") {
	return {
		ok: true,
		session: { session: S2, title: text, status: "open", closed_reason: null },
		turns: [
			{
				turn: T2,
				status: "completed",
				user_text: text,
				activity: [],
				text: "Other answer",
				refs: [],
				error: null,
				last_seq: 3,
			},
		],
		actions: [],
	};
}

test("opening another conversation shows it and remembers it for the drawer", async () => {
	const t = setup();
	t.client.send("Hi");
	t.last("send_message").resolve({ ok: true, session: S, turn: T });
	await t.settle();
	const opened = t.client.open_session(S2);
	// The old conversation is cleared at once, so nothing of it shows under the new one.
	assert.equal(t.state.session, S2);
	assert.equal(t.state.turns.length, 0);
	assert.deepEqual(t.last("get_session").args, { session: S2 });
	t.last("get_session").resolve(other_payload());
	assert.equal(await opened, "loaded");
	assert.deepEqual(
		t.state.turns.map((turn) => turn.text),
		["Other answer"]
	);
	assert.equal(t.stored.get("session"), S2);
	// The turn left running in the first conversation is not stopped.
	assert.equal(t.last("stop_turn"), undefined);
	// Its events no longer reach the screen.
	t.client.on_event(event("text_delta", 1, { text: "late" }));
	assert.deepEqual(
		t.state.turns.map((turn) => turn.text),
		["Other answer"]
	);
});

test("an answer for the conversation left behind changes nothing", async () => {
	const t = setup({ remembered: S });
	t.client.recover();
	const stale = t.last("get_session");
	const opened = t.client.open_session(S2);
	const fresh = t.last("get_session");
	assert.notEqual(stale, fresh);
	fresh.resolve(other_payload());
	await opened;
	stale.resolve(session_payload(2, "running"));
	await t.settle();
	assert.equal(t.state.session, S2);
	assert.deepEqual(
		t.state.turns.map((turn) => turn.turn),
		[T2]
	);
	assert.equal(t.state.syncing, false);
});

test("a link to a conversation that is not the user's says so and keeps the one shown", async () => {
	const t = setup({ remembered: S });
	t.client.recover();
	t.last("get_session").resolve(session_payload(2, "completed"));
	await t.settle();
	const opened = t.client.open_session(S2);
	t.last("get_session").resolve({ ok: false, error: { code: "not_found", message: "gone" } });
	await t.settle();
	// The conversation shown before comes back.
	assert.equal(t.state.session, S);
	assert.deepEqual(t.last("get_session").args, { session: S });
	t.last("get_session").resolve(session_payload(2, "completed"));
	assert.equal(await opened, "not_found");
	assert.equal(t.state.turns.length, 1);
	assert.equal(t.stored.get("session"), S);
});

test("opening the conversation already shown only brings it up to date", async () => {
	const t = setup({ remembered: S });
	t.client.recover();
	t.last("get_session").resolve(session_payload(2, "completed"));
	await t.settle();
	const before = t.calls.length;
	t.client.open_session(S);
	assert.equal(t.calls.length, before + 1);
	assert.equal(t.state.turns.length, 1);
	t.client.open_session(null);
	assert.equal(t.calls.length, before + 1);
});
