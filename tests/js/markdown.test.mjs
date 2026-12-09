// The answer's Markdown pipeline: rendering, the streaming hold-back and sanitising.
// Run with `node --test tests/js/`.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
	render_markdown,
	stable_text,
	plain_text,
	TABLE_PREVIEW_ROWS,
} from "../../foreman/public/js/foreman/markdown.js";

const render = (text, options = {}) => render_markdown(text, { id_prefix: "t", ...options });

// The renderer escapes every `<` of the model's text, so each `<…>` left in the output is a real
// tag. Every one of them must be on this list, with only these attributes, and every link must
// stay inside Desk.
const ALLOWED = {
	p: ["id"],
	br: [],
	strong: [],
	em: [],
	code: [],
	pre: [],
	ul: [],
	ol: ["start"],
	li: [],
	blockquote: [],
	a: ["href", "class", "title"],
	div: ["class", "role", "tabindex", "aria-labelledby", "aria-label"],
	table: ["class", "id", "aria-labelledby", "aria-label"],
	thead: [],
	tbody: [],
	tr: ["hidden", "data-extra"],
	th: ["scope", "class"],
	td: ["class"],
	button: ["type", "class", "data-action", "aria-controls", "aria-expanded", "data-count"],
	span: [],
};

function tags(html) {
	return [...html.matchAll(/<\/?([a-z0-9]+)((?:\s[^>]*)?)>/gi)].map((match) => ({
		name: match[1].toLowerCase(),
		attrs: [...match[2].matchAll(/([^\s=]+)(?:="([^"]*)")?/g)].map((a) => [a[1], a[2]]),
	}));
}

function assert_inert(html) {
	// Nothing that looks like a tag may hide inside an attribute value or text.
	assert.equal((html.match(/</g) || []).length, tags(html).length, html);
	for (const tag of tags(html)) {
		assert.ok(tag.name in ALLOWED, `tag <${tag.name}> in ${html}`);
		for (const [name, value] of tag.attrs) {
			assert.ok(ALLOWED[tag.name].includes(name), `attribute ${name} on <${tag.name}>`);
			if (name === "href") assert.match(value, /^\/desk(?:[/?#]|$)/);
		}
	}
}

test("paragraphs, bold, emphasis, inline code and line breaks", () => {
	const html = render("Not this week.\n\nYou're **short** of *7* items: `310UB40`\nsee below");
	assert.equal(
		html,
		"<p>Not this week.</p><p>You&#39;re <strong>short</strong> of <em>7</em> items: <code>310UB40</code><br>see below</p>"
	);
});

test("lists, ordered and nested", () => {
	const html = render("- one\n- two\n  - inner\n- three\n\n3. c\n4. d");
	assert.equal(
		html,
		'<ul><li>one</li><li>two<ul><li>inner</li></ul></li><li>three</li></ul><ol start="3"><li>c</li><li>d</li></ol>'
	);
});

test("headings become bold paragraphs", () => {
	assert.equal(render("## Shortages"), "<p><strong>Shortages</strong></p>");
});

test("a table is named by the line above it and numbers are right-aligned", () => {
	const html = render(
		"Short for 20 PF-18 frames:\n\n| Item | Unit | Need | Short |\n|---|---|---|---|\n| 310UB40 | m | 480 | **168** |\n| Base plate | ea | 1,200 | $40.50 |"
	);
	assert.match(html, /<p id="t-label-1">Short for 20 PF-18 frames:<\/p>/);
	assert.match(html, /<table class="fm-table" id="t-table-2" aria-labelledby="t-label-1">/);
	assert.match(html, /<th scope="col" class="is-text">Unit<\/th>/);
	assert.match(html, /<th scope="col" class="fm-num">Need<\/th>/);
	assert.match(html, /<td class="fm-num"><strong>168<\/strong><\/td>/);
	assert.match(html, /<td class="fm-num">\$40\.50<\/td>/);
	assert.match(html, /<td>310UB40<\/td><td class="is-text">m<\/td>/);
	// The scrolling box is reachable by keyboard and named like the table.
	assert.match(
		html,
		/<div class="fm-table-wrap" role="region" tabindex="0" aria-labelledby="t-label-1">/
	);
});

test("a real answer: units in headings, decimals, thousands and a code in backticks", () => {
	const html = render(
		"You have 90 m of 310UB40 on hand.\n\nItem code `STL-310UB40`.\n\n" +
			"| Warehouse | Actual Quantity (Metre) | Valuation Rate (NZD) | Stock Value (NZD) |\n" +
			"|---|---|---|---|\n" +
			"| Raw Steel Yard - TRS | 78.0 | 147.46 | 11,501.88 |\n"
	);
	assert.match(html, /<code>STL-310UB40<\/code>/);
	assert.match(html, /<th scope="col" class="fm-num">Actual Quantity \(Metre\)<\/th>/);
	assert.match(html, /<th scope="col" class="fm-num">Stock Value \(NZD\)<\/th>/);
	assert.match(
		html,
		/<td>Raw Steel Yard - TRS<\/td><td class="fm-num">78\.0<\/td><td class="fm-num">147\.46<\/td><td class="fm-num">11,501\.88<\/td>/
	);
});

test("explicit column alignment wins over detection", () => {
	const html = render("| Code | Qty |\n|:--|:--|\n| A | 12 |");
	assert.match(html, /<td class="is-text">12<\/td>/);
});

test("a long table shows its first rows and a Show all button", () => {
	const rows = Array.from({ length: 9 }, (_, i) => `| Item ${i} | ${i} |`).join("\n");
	const html = render(`| Item | Qty |\n|---|---|\n${rows}`);
	assert.equal((html.match(/<tr hidden data-extra>/g) || []).length, 9 - TABLE_PREVIEW_ROWS);
	assert.match(
		html,
		/data-action="show-all" aria-controls="t-table-1" aria-expanded="false" data-count="9"/
	);
	assert.match(html, /<span>Show all 9<\/span>/);
});

test("the first paragraph keeps no special markup: the stylesheet makes it the headline", () => {
	assert.match(render("Short of 7 items.\n\nDetails follow."), /^<p>Short of 7 items\.<\/p><p>/);
});

test("Desk links are kept, other links become their words", () => {
	assert.equal(
		render("[Open](/desk/purchase-order?status=Draft)"),
		'<p><a href="/desk/purchase-order?status=Draft">Open</a></p>'
	);
	assert.equal(
		render("[Open](https://erp.example.com/desk/item)", { origin: "https://erp.example.com" }),
		'<p><a href="/desk/item">Open</a></p>'
	);
	for (const url of [
		"https://evil.example.com/desk/item",
		"//evil.example.com/desk",
		"/api/method/frappe.auth.get_logged_user",
		"/desk/../api/method/x",
		"/desk/%2e%2e/api/method/x",
		"javascript:alert(1)",
		"JaVaScRiPt:alert(1)",
		"data:text/html,<script>alert(1)</script>",
		"/deskx",
	]) {
		const html = render(`[click](${url})`);
		assert.doesNotMatch(html, /<a /, url);
		assert.match(html, /click/);
		assert_inert(html);
	}
});

test("raw HTML from the model is shown as text", () => {
	const nasty = [
		"<script>alert(1)</script>",
		'<img src=x onerror="alert(1)">',
		'<a href="javascript:alert(1)">x</a>',
		"<iframe src=//evil></iframe>",
		'<svg onload="alert(1)"></svg>',
		"<style>body{display:none}</style>",
		'<div onclick="alert(1)">x</div>',
		"![x](https://evil.example.com/pixel.png)",
		"[x](javascript:alert(1))",
		"**<b onmouseover=alert(1)>bold</b>**",
		"| a | <img src=x onerror=alert(1)> |\n|---|---|\n| <script>x</script> | 1 |",
		"- <script>alert(1)</script>",
		"```\n<script>alert(1)</script>\n```",
		"`<script>`",
	];
	for (const text of nasty) {
		const html = render(text);
		assert_inert(html);
		// Every angle bracket from the model arrives escaped.
		assert.ok(!/<(script|img|iframe|svg|style|b )/i.test(html), text);
		assert.doesNotMatch(html, /<div onclick/);
	}
	assert.match(render("<script>alert(1)</script>"), /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
	assert.match(
		render('<img src=x onerror="alert(1)">'),
		/&lt;img src=x onerror=&quot;alert\(1\)&quot;&gt;/
	);
});

test("record names from refs become links; nothing else does", () => {
	const refs = [
		{
			doctype: "Purchase Order",
			name: "PUR-ORD-2026-00038",
			title: "Steel Supplies",
			status: "To Receive and Bill",
			indicator: "orange",
		},
	];
	const html = render("Due on PUR-ORD-2026-00038 Friday. PUR-ORD-2026-00039 is not a ref.", {
		refs,
	});
	assert.match(
		html,
		/<a class="fm-ref fm-num" href="\/desk\/purchase-order\/PUR-ORD-2026-00038" title="Purchase Order PUR-ORD-2026-00038: Steel Supplies">PUR-ORD-2026-00038<\/a>/
	);
	assert.doesNotMatch(html, /PUR-ORD-2026-00039<\/a>/);
	// A longer identifier that merely contains a ref is left alone.
	assert.doesNotMatch(render("PUR-ORD-2026-000381", { refs }), /<a /);
});

test("raw HTML in record titles and names is neutralised", () => {
	const refs = [
		{
			doctype: "Customer",
			name: "CUST-<b>1",
			title: '"><img src=x onerror=alert(1)>',
			status: null,
			indicator: null,
		},
		{
			doctype: '"><script>alert(1)</script>',
			name: "SINV-0001",
			title: "<script>alert(2)</script>",
		},
	];
	const html = render("See CUST-<b>1 and SINV-0001.", { refs });
	assert_inert(html);
	assert.match(
		html,
		/title="Customer CUST-&lt;b&gt;1: &quot;&gt;&lt;img src=x onerror=alert\(1\)&gt;"/
	);
	assert.match(html, /href="\/desk\/%22%3E%3Cscript%3Ealert\(1\)%3C%2Fscript%3E\/SINV-0001"/);
});

test("streaming: a table is held back until its separator row arrives", () => {
	assert.equal(stable_text("Short for 20 frames:\n| Item | Need |\n"), "Short for 20 frames:\n");
	assert.equal(stable_text("Short for 20 frames:\n| Item | Ne"), "Short for 20 frames:\n");
	assert.equal(stable_text("Short:\n| Item | Need |\n|---|--"), "Short:\n");
	const html = render("Short:\n| Item | Need |\n|---|---|\n| 310UB40 | 480 |\n| Base pl", {
		streaming: true,
	});
	assert.match(html, /<td>310UB40<\/td>/);
	assert.doesNotMatch(html, /Base pl/);
	assert.doesNotMatch(html, /\|/);
});

test("streaming: half-written bold, code and links do not flash their markers", () => {
	assert.equal(render("You're **short of", { streaming: true }), "<p>You&#39;re short of</p>");
	assert.equal(render("Item `310UB", { streaming: true }), "<p>Item 310UB</p>");
	assert.equal(render("See [the list](/desk/it", { streaming: true }), "<p>See the list</p>");
	assert.equal(render("See [the li", { streaming: true }), "<p>See the li</p>");
	// Once complete, everything shows.
	assert.equal(
		render("See [the list](/desk/item) **now**", { streaming: true }),
		'<p>See <a href="/desk/item">the list</a> <strong>now</strong></p>'
	);
});

test("streaming text renders the same once the reply is complete", () => {
	const text = "Short of 7 items.\n\n| Item | Need |\n|---|---|\n| A | 1 |\n";
	assert.equal(render(text, { streaming: true }), render(text));
});

test("plain_text strips Markdown for the status region", () => {
	assert.equal(
		plain_text(
			"**Not this week.** See [the list](/desk/x).\n\n| A | B |\n|---|---|\n| 1 | 2 |"
		),
		"Not this week. See the list. A B 1 2"
	);
});
