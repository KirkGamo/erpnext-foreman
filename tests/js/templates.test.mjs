// The panel's templates insert HTML in three places only: the answer, which render_markdown builds
// from escaped text, and two fixed icon strings. Everything else from the server or the model
// (activity labels and summaries, filters, record titles, notices, prompts) goes through Vue's
// text interpolation, which escapes it. This test fails if a new `v-html` or `innerHTML` appears.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = new URL("../../foreman/public/js/", import.meta.url);

function files(dir) {
	return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
		const path = join(dir, entry.name);
		return entry.isDirectory() ? files(path) : [path];
	});
}

const ALLOWED = [
	// Answer.vue: the output of render_markdown.
	'v-html="html"',
	// Icon.vue: a string from icons.js, chosen by name.
	'v-html="markup"',
	// PanelHeader.vue: the Foreman glyph from glyph.js.
	'v-html="glyph"',
];

test("HTML is inserted only from the Markdown renderer and fixed icon strings", () => {
	const found = [];
	for (const path of files(fileURLToPath(ROOT))) {
		if (!/\.(vue|js)$/.test(path)) continue;
		const source = readFileSync(path, "utf8");
		for (const match of source.matchAll(/v-html="[^"]*"|\.innerHTML\s*=/g)) {
			found.push([path, match[0]]);
		}
	}
	for (const [path, use] of found) {
		const launcher = path.endsWith("foreman.bundle.js") && use.startsWith(".innerHTML");
		assert.ok(ALLOWED.includes(use) || launcher, `${use} in ${path}`);
	}
	assert.ok(found.some(([, use]) => use === 'v-html="html"'));
});
