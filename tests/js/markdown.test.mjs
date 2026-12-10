// The answer's Markdown pipeline: rendering, the streaming hold-back and sanitising.
// Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
	render_markdown,
	stable_text,
	plain_text,
	DESK_HREF,
	MARKDOWN_LIMIT,
	OUTPUT_TAGS,
	TABLE_PREVIEW_ROWS,
} from "../../foreman/public/js/foreman/markdown.js";

const render = (text, options = {}) => render_markdown(text, { id_prefix: "t", ...options });

// The renderer escapes every `<` of the model's text, so each `<…>` left in the output is a real
// tag. Every one of them must be on the renderer's allowlist (which DOMPurify also enforces in
// Desk), with only its attributes, and every link must stay inside Desk.
const ALLOWED = OUTPUT_TAGS;

test("the allowlist holds nothing that can run script, load a resource or style the page", () => {
	const tags = Object.keys(ALLOWED);
	for (const bad of [
		"script",
		"img",
		"iframe",
		"svg",
		"math",
		"style",
		"form",
		"input",
		"link",
	]) {
		assert.ok(!tags.includes(bad), bad);
	}
	for (const attrs of Object.values(ALLOWED)) {
		for (const name of attrs) {
			assert.ok(!/^on|^src|^style$|^srcset$|^action$|^formaction$|^xlink/.test(name), name);
		}
	}
	assert.ok(DESK_HREF.test("/desk/item") && !DESK_HREF.test("/deskx"));
});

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
	assert.match(html, /<table class="fm-table" id="t-table-2">/);
	assert.match(html, /<th scope="col" class="is-text">Unit<\/th>/);
	assert.match(html, /<th scope="col" class="fm-num">Need<\/th>/);
	assert.match(html, /<td class="fm-num"><strong>168<\/strong><\/td>/);
	assert.match(html, /<td class="fm-num">\$40\.50<\/td>/);
	assert.match(html, /<td>310UB40<\/td><td class="is-text">m<\/td>/);
	// The scrolling box is reachable by keyboard and named once, by the line above.
	assert.match(
		html,
		/<div class="fm-table-wrap" role="region" tabindex="0" aria-labelledby="t-label-1">/
	);
	assert.equal((html.match(/aria-labelledby/g) || []).length, 1);
	assert.doesNotMatch(html, /<caption/);
	// The panel shows "Wider panel" when the table overflows the drawer.
	assert.match(
		html,
		/<button type="button" class="fm-textbtn fm-widen" data-action="widen" hidden>/
	);
	assert_inert(html);
});

test("a table with no line above is named by a hidden caption of its headings, never 'Table'", () => {
	const html = render("| Item | Need |\n|---|---|\n| A | 1 |");
	assert.match(html, /aria-labelledby="t-caption-2"/);
	assert.match(html, /<caption class="sr-only" id="t-caption-2">Item, Need<\/caption>/);
	assert.doesNotMatch(html, /Table/);
	assert_inert(html);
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
		/<a class="fm-ref" href="\/desk\/purchase-order\/PUR-ORD-2026-00038" title="Purchase Order PUR-ORD-2026-00038: Steel Supplies">PUR-ORD-2026-00038<\/a>/
	);
	assert.doesNotMatch(html, /PUR-ORD-2026-00039<\/a>/);
	// A longer identifier that merely contains a ref is left alone.
	assert.doesNotMatch(render("PUR-ORD-2026-000381", { refs }), /<a /);
});

test("a code followed by a decimal is a longer name, not the ref", () => {
	const refs = [{ doctype: "Item", name: "310UB40", title: "310UB40.4 universal beam" }];
	assert.doesNotMatch(render("We have 56.4 m of 310UB40.4 universal beam.", { refs }), /<a /);
	assert.match(
		render("We have 56.4 m of 310UB40.", { refs }),
		/<a class="fm-ref"[^>]*>310UB40<\/a>\./
	);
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

test("an image shows its alt text only, and fetches nothing", () => {
	assert.equal(
		render("See ![the drawing](https://evil.example.com/x.png) here"),
		"<p>See the drawing here</p>"
	);
	assert.equal(render("![](/desk/x)"), "<p>![](/desk/x)</p>");
	assert.equal(
		plain_text("See ![the drawing](https://e.example.com/x.png)."),
		"See the drawing."
	);
});

test("headings drop closing hashes and stay bold paragraphs", () => {
	assert.equal(render("## Stock ##"), "<p><strong>Stock</strong></p>");
	assert.equal(render("# C# and F#"), "<p><strong>C# and F#</strong></p>");
});

test("quotes nest four deep at most, and deeper markers show as text", () => {
	const html = render(">".repeat(20000) + " deep");
	assert.equal((html.match(/<blockquote>/g) || []).length, 4);
	assert_inert(html);
});

test("an answer past the Markdown limit is shown as plain paragraphs", () => {
	const text = "**a** ".repeat(Math.ceil(MARKDOWN_LIMIT / 6) + 10) + "\n\n<b>x</b>";
	const html = render(text);
	assert.doesNotMatch(html, /<strong>/);
	assert.match(html, /^<p>\*\*a\*\* /);
	assert.match(html, /<p>&lt;b&gt;x&lt;\/b&gt;<\/p>$/);
});

// The answer is drawn again on every streamed delta, so rendering must stay linear however the
// text is shaped. Each case is timed on its own; 50 ms is generous for 32 KB.
const BIG = 32 * 1024;
const fill = (unit) => unit.repeat(Math.ceil(BIG / unit.length)).slice(0, BIG);
const SLOW_CASES = {
	spaces: " ".repeat(10000),
	"heading of spaces": "# a" + " ".repeat(4096) + "b",
	"heading of spaces, long": "# a" + " ".repeat(BIG) + "b",
	"open brackets": fill("["),
	"brackets and parens": fill("[a]("),
	"image openers": fill("!["),
	stars: fill("*a "),
	underscores: fill("_a "),
	"double stars": fill("**a "),
	backticks: fill("`a "),
	"numeric cell padded with spaces": "| A | B |\n|---|---|\n| x | 1" + " ".repeat(BIG) + "x |",
	"separator of spaces": "| A |\n|" + " ".repeat(BIG) + "-",
	"list marker after spaces": " ".repeat(BIG) + "x",
	"rule of spaces": "-" + " ".repeat(BIG) + "x",
	"quote run": fill(">"),
	pipes: fill("|"),
	"nested emphasis": fill("*_"),
	links: fill("[a](/desk/x) "),
	refs: fill("PUR-ORD-1 "),
};

for (const [name, text] of Object.entries(SLOW_CASES)) {
	test(`rendering stays fast: ${name}`, () => {
		const refs = [{ doctype: "Purchase Order", name: "PUR-ORD-1" }];
		for (const streaming of [false, true]) {
			render(text, { refs, streaming }); // warm up the JIT
			const started = performance.now();
			const html = render(text, { refs, streaming });
			const took = performance.now() - started;
			assert.ok(took < 50, `${name} (streaming ${streaming}) took ${took.toFixed(1)} ms`);
			assert_inert(html);
		}
		const started = performance.now();
		plain_text(text);
		stable_text(text);
		assert.ok(performance.now() - started < 50, `${name}: plain_text and stable_text`);
	});
}

// Random and hostile input: whatever comes in, the output holds only allowlisted tags and
// attributes, and every link points into Desk.
test("fuzz: random and hostile text renders only allowlisted markup", () => {
	let seed = 20261210;
	const random = () => {
		seed = (seed * 1103515245 + 12345) % 2147483648;
		return seed / 2147483648;
	};
	const pieces = [
		"<",
		">",
		"&",
		'"',
		"'",
		"`",
		"*",
		"_",
		"**",
		"[",
		"]",
		"(",
		")",
		"![",
		"](",
		"|",
		"\n",
		"\n\n",
		"- ",
		"1. ",
		"> ",
		"# ",
		"```",
		"---",
		"|---|",
		" ",
		"\\",
		"a",
		"PUR-ORD-1",
		"/desk/item",
		"javascript:alert(1)",
		"//evil.example.com",
		"/desk/../api",
		"<script>",
		'<img src=x onerror="alert(1)">',
		"on",
		"click=",
		"style=",
		"%2e%2e",
		"\u0000",
		"\t",
		"https://evil.example.com/x",
		"/desk/%0aitem",
		"data:text/html,x",
	];
	const refs = [
		{ doctype: "Purchase Order", name: "PUR-ORD-1", title: '"><img src=x onerror=alert(1)>' },
	];
	for (let round = 0; round < 3000; round++) {
		let text = "";
		const length = 1 + Math.floor(random() * 40);
		for (let i = 0; i < length; i++) text += pieces[Math.floor(random() * pieces.length)];
		for (const streaming of [false, true]) {
			const html = render(text, { refs, streaming, origin: "https://erp.example.com" });
			assert_inert(html);
		}
	}
});
