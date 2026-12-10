// What the full page does with Desk's route (full_page.js), as store.update_page and the page's
// route watchers use it. Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
	is_missing,
	on_route_session,
	route_state,
	url_for,
} from "../../foreman/public/js/foreman/full_page.js";

const A = "ses_0123456789abcdef";
const B = "ses_fedcba9876543210";

test("the full page sends no page context, and its URL names the conversation", () => {
	assert.deepEqual(route_state(["foreman", A], `/desk/foreman/${A}`), {
		full_page: true,
		route_session: A,
		page: null,
	});
	assert.deepEqual(route_state(["foreman"], "/desk/foreman"), {
		full_page: true,
		route_session: null,
		page: null,
	});
});

test("any other Desk page is not the full page and keeps its page context", () => {
	const state = route_state(["Form", "Project", "PROJ-0003"], "/desk/project/PROJ-0003");
	assert.equal(state.full_page, false);
	assert.equal(state.route_session, null);
	assert.equal(state.page.view, "form");
	assert.equal(state.page.doctype, "Project");
	assert.equal(state.page.docname, "PROJ-0003");
});

test("another conversation in the URL is opened: a row, a link, Back or Forward", () => {
	assert.equal(on_route_session({ full_page: true, route_session: B, session: A }), "open");
	assert.equal(on_route_session({ full_page: true, route_session: A, session: null }), "open");
	// The one on screen already.
	assert.equal(on_route_session({ full_page: true, route_session: A, session: A }), null);
	// Off the full page the route says nothing about the conversation.
	assert.equal(on_route_session({ full_page: false, route_session: B, session: A }), null);
});

test("a URL without a conversation is brought back to the one on screen", () => {
	assert.equal(on_route_session({ full_page: true, route_session: null, session: A }), "sync");
	assert.equal(on_route_session({ full_page: true, route_session: null, session: null }), null);
});

test("the URL follows the conversation on screen, and only when it differs", () => {
	// A new conversation got its id.
	assert.deepEqual(url_for({ route_session: null, session: A }), ["foreman", A]);
	// "New conversation" on a conversation's URL.
	assert.deepEqual(url_for({ route_session: A, session: null }), ["foreman"]);
	// A link that was not the user's goes back to what is still on screen.
	assert.deepEqual(url_for({ route_session: B, session: A }), ["foreman", A]);
	assert.equal(url_for({ route_session: A, session: A }), null);
	assert.equal(url_for({ route_session: null, session: null }), null);
	assert.equal(url_for({ route_session: undefined, session: null }), null);
});

test("only a conversation that is gone or not the user's is shown as not available", () => {
	assert.equal(is_missing("not_found"), true);
	for (const result of ["loaded", "gap", undefined]) assert.equal(is_missing(result), false);
});
