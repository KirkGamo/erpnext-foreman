// Unsent text per conversation (drafts.js), shared by the drawer and the full page.
// Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import { carry_draft, get_draft, set_draft } from "../../foreman/public/js/foreman/drafts.js";

const A = "ses_0123456789abcdef";
const B = "ses_fedcba9876543210";

test("a draft survives the switch between the drawer and the full page", () => {
	const drafts = {};
	// Typed in the drawer, whose composer then goes; the page's composer reads the same table.
	set_draft(drafts, A, "Can we build 20 PF-18");
	assert.equal(get_draft(drafts, A), "Can we build 20 PF-18");
	// And for a conversation not started yet.
	set_draft(drafts, null, "Which projects");
	assert.equal(get_draft(drafts, undefined), "Which projects");
});

test("an emptied box leaves no draft behind", () => {
	const drafts = {};
	set_draft(drafts, A, "x");
	set_draft(drafts, A, "");
	assert.deepEqual(drafts, {});
	assert.equal(get_draft(drafts, A), "");
});

test("each conversation keeps its own draft", () => {
	const drafts = {};
	set_draft(drafts, A, "half a question");
	set_draft(drafts, B, "another");
	carry_draft(drafts, A, B, true);
	assert.deepEqual(drafts, { [A]: "half a question", [B]: "another" });
});

test("a new conversation that gets its id keeps what is being typed", () => {
	const drafts = {};
	// The first message is sent; the next is typed before the server names the conversation.
	set_draft(drafts, null, "and the bolts?");
	carry_draft(drafts, null, A, true);
	assert.deepEqual(drafts, { [A]: "and the bolts?" });
	assert.equal(get_draft(drafts, A), "and the bolts?");
});

test("opening a conversation from the list leaves the new conversation's draft alone", () => {
	const drafts = {};
	set_draft(drafts, null, "fresh");
	set_draft(drafts, A, "for A");
	carry_draft(drafts, null, A, false);
	assert.equal(get_draft(drafts, null), "fresh");
	assert.equal(get_draft(drafts, A), "for A");
	// A conversation without a draft of its own does not take the new one's either.
	carry_draft(drafts, null, B, false);
	assert.equal(get_draft(drafts, B), "");
	assert.equal(get_draft(drafts, null), "fresh");
});
