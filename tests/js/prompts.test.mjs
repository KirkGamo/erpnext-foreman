// When the empty panel fetches its starter prompts (prompts.js). Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
	begin_prompts,
	forget_prompts,
	needs_prompts,
	prompts_key,
	settle_prompts,
} from "../../foreman/public/js/foreman/prompts.js";

const BATCH = { view: "form", doctype: "Batch", docname: "HR24117", route: "/desk/batch/HR24117" };
const PROMPTS = [{ text: "Where did this heat go?", kind: "page" }];

function fresh() {
	return { prompts: null, prompts_for: null, prompts_status: null };
}

test("an empty panel fetches the prompts for its page once", () => {
	const ui = fresh();
	const key = prompts_key(BATCH);
	assert.equal(needs_prompts(ui, key, false), true);
	begin_prompts(ui, key);
	assert.equal(needs_prompts(ui, key, false), false, "not again while the fetch is out");
	assert.equal(settle_prompts(ui, key, { ok: true, prompts: PROMPTS }), true);
	assert.deepEqual(ui.prompts, PROMPTS);
	assert.equal(needs_prompts(ui, key, false), false);
});

test("a panel showing a conversation fetches nothing", () => {
	assert.equal(needs_prompts(fresh(), prompts_key(BATCH), true), false);
});

test("a failed fetch is tried again the next time the panel is empty", () => {
	const ui = fresh();
	const key = prompts_key(BATCH);
	begin_prompts(ui, key);
	settle_prompts(ui, key, null);
	assert.deepEqual(ui.prompts, []);
	// Opening the panel again, or starting a new conversation, fetches again on the same page.
	assert.equal(needs_prompts(ui, key, false), true);
});

test("an answer that is not ok counts as a failure, not as no prompts", () => {
	for (const answer of [{ ok: false }, { ok: true }, { ok: true, prompts: "none" }, undefined]) {
		const ui = fresh();
		const key = prompts_key(BATCH);
		begin_prompts(ui, key);
		settle_prompts(ui, key, answer);
		assert.equal(ui.prompts_status, "failed", JSON.stringify(answer));
		assert.equal(needs_prompts(ui, key, false), true);
	}
});

test("an empty list from the server is an answer", () => {
	const ui = fresh();
	const key = prompts_key(null);
	begin_prompts(ui, key);
	settle_prompts(ui, key, { ok: true, prompts: [] });
	assert.equal(needs_prompts(ui, key, false), false);
});

test("the answer for a page the user has left is dropped", () => {
	const ui = fresh();
	const batch = prompts_key(BATCH);
	const list = prompts_key({ ...BATCH, view: "list", docname: null });
	begin_prompts(ui, batch);
	begin_prompts(ui, list);
	assert.equal(settle_prompts(ui, batch, { ok: true, prompts: PROMPTS }), false);
	assert.equal(ui.prompts, null);
	assert.equal(settle_prompts(ui, list, { ok: true, prompts: [] }), true);
	assert.deepEqual(ui.prompts, []);
});

test("a page changed while a conversation was on screen is fetched once the panel empties", () => {
	const ui = fresh();
	const before = prompts_key({
		view: "workspace",
		doctype: null,
		docname: null,
		route: "/desk",
	});
	begin_prompts(ui, before);
	settle_prompts(ui, before, { ok: true, prompts: PROMPTS });
	const now = prompts_key(BATCH);
	assert.equal(needs_prompts(ui, now, true), false);
	assert.equal(needs_prompts(ui, now, false), true);
});

test("no page and no chip share a key, and forgetting fetches again", () => {
	assert.equal(prompts_key(null), prompts_key(undefined));
	const ui = fresh();
	const key = prompts_key(null);
	begin_prompts(ui, key);
	settle_prompts(ui, key, { ok: true, prompts: PROMPTS });
	forget_prompts(ui);
	assert.equal(needs_prompts(ui, key, false), true);
});
