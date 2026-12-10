// Desk links the panel may show (routes.js). Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
	doc_route,
	full_page_route,
	full_page_session,
	is_full_page,
	page_context,
	return_key,
	return_path,
	safe_desk_route,
} from "../../foreman/public/js/foreman/routes.js";

test("the full page is /desk/foreman, with a link per conversation", () => {
	assert.deepEqual(full_page_route("ses_0123456789abcdef"), ["foreman", "ses_0123456789abcdef"]);
	assert.deepEqual(full_page_route(null), ["foreman"]);
	// Only a session id goes into the route.
	assert.deepEqual(full_page_route("../item"), ["foreman"]);
	assert.equal(is_full_page(["foreman"]), true);
	assert.equal(is_full_page(["foreman", "ses_x1"]), true);
	assert.equal(is_full_page(["Form", "Item", "foreman"]), false);
	assert.equal(is_full_page(null), false);
	assert.equal(full_page_session(["foreman", "ses_0123456789abcdef"]), "ses_0123456789abcdef");
	assert.equal(full_page_session(["foreman"]), null);
	assert.equal(full_page_session(["foreman", "turn_x"]), null);
	assert.equal(full_page_session(["foreman", "ses_<x>"]), null);
	assert.equal(full_page_session(["List", "Item", "ses_x"]), null);
});

test("going back from the full page returns to the last Desk page, never to itself", () => {
	assert.equal(return_path("/desk/purchase-order/PO-1"), "/desk/purchase-order/PO-1");
	assert.equal(
		return_path("/desk/stock/item?item_group=Steel"),
		"/desk/stock/item?item_group=Steel"
	);
	assert.equal(return_path("/desk/foreman"), null);
	assert.equal(return_path("/desk/foreman/ses_x1"), null);
	assert.equal(return_path("/desk/tasman-ridge/foreman/ses_x1"), null);
	assert.equal(return_path("https://elsewhere.example.com/desk"), null);
	assert.equal(return_path("/login"), null);
	assert.equal(return_path(null), null);
	assert.equal(return_key("kiri@example.com"), "foreman:return:kiri@example.com");
});

test("the full page itself is not a page context for Foreman", () => {
	// The store sends no page from the full page; page_context still reads it as "other".
	assert.equal(page_context(["foreman", "ses_x1"], "/desk/foreman/ses_x1").view, "other");
});

test("paths inside Desk are kept", () => {
	for (const path of ["/desk", "/desk/item", "/desk/item?item_group=Steel", "/desk/bin#x"]) {
		assert.equal(safe_desk_route(path), path);
	}
	assert.equal(
		safe_desk_route("https://erp.example.com/desk/item", "https://erp.example.com"),
		"/desk/item"
	);
});

test("dot segments, control characters and other places are refused", () => {
	for (const path of [
		"/desk/./item",
		"/desk/.",
		"/desk/..",
		"/desk/../api/method/x",
		"/desk/%2e/item",
		"/desk/%2E%2E/api",
		"/desk/item%00",
		"/desk/item%0a",
		"/desk/item%0d%0aSet-Cookie:x",
		"/desk/item%7f",
		"/desk/item%c2%85",
		"/desk/item\u0007",
		"/desk/%5c%5cevil.example.com",
		"/desk//evil.example.com",
		"/deskx",
		"/api/method/x",
		"//evil.example.com/desk",
		"https://evil.example.com/desk/item",
		"javascript:alert(1)",
		"/desk/%zz",
		null,
		42,
	]) {
		assert.equal(safe_desk_route(path, "https://erp.example.com"), null, String(path));
	}
});

test("record routes are built from refs and encoded", () => {
	assert.equal(
		doc_route({ doctype: "Purchase Order", name: "PUR-ORD-2026-00038" }),
		"/desk/purchase-order/PUR-ORD-2026-00038"
	);
	assert.equal(doc_route({ doctype: "Item", name: "../x" }), "/desk/item/..%2Fx");
	assert.equal(doc_route({ doctype: "Item" }), null);
});
