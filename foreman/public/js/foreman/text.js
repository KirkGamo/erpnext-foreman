// Translation and escaping shared by the plain modules. In Desk `__` is Frappe's translator; under
// Node's test runner there is none, so placeholders are filled in without translating. Calls are
// written as `__("…")` so Frappe's string extractor finds them.

export function format(text, args) {
	const values = args || [];
	return String(text).replace(/\{(\d+)\}/g, (match, index) =>
		values[index] === undefined ? match : String(values[index])
	);
}

export function __(text, args) {
	return typeof globalThis.__ === "function" && globalThis.__ !== __
		? globalThis.__(text, args)
		: format(text, args);
}

const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

export function escape_html(text) {
	return String(text === null || text === undefined ? "" : text).replace(
		/[&<>"']/g,
		(char) => ESCAPES[char]
	);
}
