// The full page's conversation list (sessions.js), against a stubbed `call`. Run with
// `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
	MAX_PAGE_LENGTH,
	PAGE_LENGTH,
	group_rows,
	last_active,
	make_list_state,
	make_session_list,
	merge_rows,
	row_markers,
	row_title,
} from "../../foreman/public/js/foreman/sessions.js";

const ZONE = "Pacific/Auckland";
// 10 Dec 2026, 3:00 pm in Auckland (UTC+13).
const NOW = Date.parse("2026-12-10T02:00:00Z");

const row = (session, fields = {}) => ({
	session,
	title: `About ${session}`,
	last_message_at: "2026-12-10T01:00:00Z",
	closed_reason: null,
	pending_actions: 0,
	...fields,
});

function setup() {
	const state = make_list_state();
	const calls = [];
	const list = make_session_list({
		state,
		call(method, args, type) {
			return new Promise((resolve, reject) =>
				calls.push({ method, args, type, resolve, reject })
			);
		},
	});
	const settle = () => new Promise((done) => setImmediate(done));
	return { state, calls, list, settle, last: () => calls[calls.length - 1] };
}

test("the list loads a page at a time while the server says there is more", async () => {
	const t = setup();
	t.list.load_more();
	assert.deepEqual(t.last().args, { start: 0, page_length: PAGE_LENGTH });
	assert.equal(t.last().method, "list_sessions");
	assert.equal(t.last().type, "GET");
	// A second request waits for the first.
	t.list.load_more();
	assert.equal(t.calls.length, 1);
	t.last().resolve({ ok: true, sessions: [row("ses_a"), row("ses_b")], more: true });
	await t.settle();
	assert.deepEqual(
		t.state.rows.map((r) => r.session),
		["ses_a", "ses_b"]
	);
	assert.equal(t.state.more, true);
	t.list.load_more();
	assert.deepEqual(t.last().args, { start: 2, page_length: PAGE_LENGTH });
	t.last().resolve({ ok: true, sessions: [row("ses_c")], more: false });
	await t.settle();
	assert.deepEqual(
		t.state.rows.map((r) => r.session),
		["ses_a", "ses_b", "ses_c"]
	);
	// Nothing more to ask for.
	t.list.load_more();
	assert.equal(t.calls.length, 2);
});

test("a failed load says so and can be tried again", async () => {
	const t = setup();
	t.list.load_more();
	t.last().reject(new Error("network"));
	await t.settle();
	assert.equal(t.state.failed, true);
	assert.equal(t.state.loading, false);
	t.list.load_more();
	t.last().resolve({ ok: true, sessions: [], more: false });
	await t.settle();
	assert.equal(t.state.failed, false);
	assert.equal(t.state.loaded, true);
});

test("a refresh brings the top up to date and keeps rows loaded further down", async () => {
	const t = setup();
	t.state.rows = Array.from({ length: 60 }, (_, i) => row(`ses_${i}`));
	t.state.more = true;
	t.state.loaded = true;
	t.list.refresh();
	assert.deepEqual(t.last().args, { start: 0, page_length: MAX_PAGE_LENGTH });
	// ses_55 has a new message, so it moves to the top.
	const top = [row("ses_55"), ...Array.from({ length: 49 }, (_, i) => row(`ses_${i}`))];
	t.last().resolve({ ok: true, sessions: top, more: true });
	await t.settle();
	assert.equal(t.state.rows[0].session, "ses_55");
	assert.equal(t.state.rows.filter((r) => r.session === "ses_55").length, 1);
	assert.equal(t.state.rows.length, 60);
	assert.equal(t.state.more, true);
});

test("a refresh makes a page still on its way out of date", async () => {
	const t = setup();
	t.list.load_more();
	const slow = t.last();
	t.list.refresh();
	t.last().resolve({ ok: true, sessions: [row("ses_new"), row("ses_a")], more: false });
	await t.settle();
	slow.resolve({ ok: true, sessions: [row("ses_a")], more: true });
	await t.settle();
	assert.deepEqual(
		t.state.rows.map((r) => r.session),
		["ses_new", "ses_a"]
	);
	assert.equal(t.state.more, false);
});

test("a next page overtaken by a refresh is asked for again without a click", async () => {
	const t = setup();
	t.list.load_more();
	t.last().resolve({ ok: true, sessions: [row("ses_a"), row("ses_b")], more: true });
	await t.settle();
	// "Show more" scrolled into view, then an answer arrived and the list refreshed.
	t.list.load_more();
	const overtaken = t.last();
	t.list.refresh();
	// A second refresh before the first answers still remembers the page.
	t.list.refresh();
	t.last().resolve({ ok: true, sessions: [row("ses_a"), row("ses_b")], more: true });
	await t.settle();
	overtaken.resolve({ ok: true, sessions: [row("ses_c")], more: false });
	await t.settle();
	assert.deepEqual(t.last().args, { start: 2, page_length: PAGE_LENGTH });
	t.last().resolve({ ok: true, sessions: [row("ses_c")], more: false });
	await t.settle();
	assert.deepEqual(
		t.state.rows.map((r) => r.session),
		["ses_a", "ses_b", "ses_c"]
	);
	assert.equal(t.state.more, false);
	assert.equal(t.state.loading, false);
	// Only once: a later refresh does not page again.
	const count = t.calls.length;
	t.list.refresh();
	t.last().resolve({
		ok: true,
		sessions: [row("ses_a"), row("ses_b"), row("ses_c")],
		more: false,
	});
	await t.settle();
	assert.equal(t.calls.length, count + 1);
});

test("merging a page keeps one row per conversation, where the server put it", () => {
	const merged = merge_rows(
		[row("a"), row("b"), row("c")],
		[row("c"), row("d"), { title: "x" }],
		2
	);
	assert.deepEqual(
		merged.map((r) => r.session),
		["a", "b", "c", "d"]
	);
	const moved = merge_rows([row("a"), row("b"), row("c")], [row("c"), row("a")], 0);
	assert.deepEqual(
		moved.map((r) => r.session),
		["c", "a", "b"]
	);
});

test("rows are grouped Today, Yesterday and Earlier in the user's time zone", () => {
	const rows = [
		row("today", { last_message_at: "2026-12-09T11:30:00Z" }), // 10 Dec 12:30 am
		row("yesterday", { last_message_at: "2026-12-09T10:30:00Z" }), // 9 Dec 11:30 pm
		row("earlier", { last_message_at: "2026-12-01T01:00:00Z" }),
		row("never", { last_message_at: null }),
	];
	const groups = group_rows(rows, NOW, ZONE);
	assert.deepEqual(
		groups.map((g) => [g.key, g.label, g.rows.map((r) => r.session)]),
		[
			["today", "Today", ["today"]],
			["yesterday", "Yesterday", ["yesterday"]],
			["earlier", "Earlier", ["earlier", "never"]],
		]
	);
});

test("last active reads as plain words", () => {
	assert.equal(last_active("2026-12-10T01:59:40Z", NOW, ZONE), "Just now");
	assert.equal(last_active("2026-12-10T01:55:00Z", NOW, ZONE), "5 min ago");
	assert.equal(last_active("2026-12-10T00:14:00Z", NOW, ZONE), "1:14 pm");
	assert.equal(last_active("2026-12-09T03:05:00Z", NOW, ZONE), "4:05 pm");
	assert.equal(last_active("2026-12-07T01:00:00Z", NOW, ZONE), "7 Dec");
	assert.equal(last_active("2025-12-07T01:00:00Z", NOW, ZONE), "7 Dec 2025");
	assert.equal(last_active(null, NOW, ZONE), "");
	assert.equal(last_active("not a time", NOW, ZONE), "");
});

test("a row's title falls back when the conversation has none", () => {
	assert.equal(row_title({ title: "  What are we\n short of? " }), "What are we short of?");
	assert.equal(row_title({ title: "" }), "Untitled conversation");
	assert.equal(row_title({}), "Untitled conversation");
});

test("closed conversations and waiting proposals get a quiet marker with a word", () => {
	assert.deepEqual(row_markers(row("a")), []);
	assert.deepEqual(
		row_markers(row("a", { pending_actions: 1, closed_reason: "session_full" })).map((m) => [
			m.key,
			m.colour,
			m.text,
		]),
		[
			["pending", "amber", "Waiting for sign-off"],
			["closed", "gray", "Closed"],
		]
	);
});
