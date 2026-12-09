// Desk links the panel may show (routes.js). Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import { doc_route, safe_desk_route } from "../../foreman/public/js/foreman/routes.js";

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
