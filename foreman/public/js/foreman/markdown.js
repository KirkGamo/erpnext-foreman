// The answer's Markdown, turned into HTML for the panel.
//
// Safe by construction: every piece of model text is escaped, and the only markup in the output
// is what this module writes, from the tags and attributes in OUTPUT_TAGS. Raw HTML in the
// model's text is shown as text. Links survive only when they point inside Desk on this site;
// record links come only from the `refs` the backend supplied. Images show their alt text. In
// Desk the output then passes through DOMPurify with the same allowlist (sanitise.js).
//
// The subset is what section 8a allows: paragraphs, lists, bold, tables and links (plus emphasis,
// inline code, code blocks and quotes, which models use anyway). Headings become bold paragraphs.
//
// Every pass is linear in the length of the text: the answer is drawn again on each streamed
// delta, so no pattern here may backtrack over a long run of spaces, brackets or markers.
//
// While an answer streams, `streaming` holds back what would flash as raw syntax: a table whose
// separator row has not arrived, an unfinished table row, and a half-written `**` or link.

import { __, escape_html } from "./text.js";
import { doc_route, safe_desk_route } from "./routes.js";

// Rows shown before "Show all" (section 8a, Result table).
export const TABLE_PREVIEW_ROWS = 6;
// Longer answers are shown as plain text rather than parsed.
export const MARKDOWN_LIMIT = 40000;
// Quotes inside quotes, lists inside lists and emphasis inside emphasis stop nesting here.
const MAX_QUOTE_DEPTH = 4;
const MAX_LIST_DEPTH = 6;
const MAX_INLINE_DEPTH = 4;
// A table cell longer than this is never a figure.
const MAX_FIGURE_LENGTH = 40;

// Everything render_markdown can write. sanitise.js gives the same lists to DOMPurify.
export const OUTPUT_TAGS = {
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
	div: ["class", "role", "tabindex", "aria-labelledby"],
	table: ["class", "id"],
	caption: ["class", "id"],
	thead: [],
	tbody: [],
	tr: ["hidden", "data-extra"],
	th: ["scope", "class"],
	td: ["class"],
	button: [
		"type",
		"class",
		"data-action",
		"aria-controls",
		"aria-expanded",
		"data-count",
		"hidden",
	],
	span: ["class", "aria-hidden"],
};
// The only links the output may hold.
export const DESK_HREF = /^\/desk(?:[/?#]|$)/;

const FENCE = /^ {0,3}(```|~~~)/;
const HEADING = /^ {0,3}(#{1,6})[ \t]+(.*)$/;
const LIST_ITEM = /^([ \t]*)([-*+]|\d{1,9}[.)])[ \t]+(.*)$/;
const QUOTE = /^ {0,3}>[ \t]?(.*)$/;
const SEPARATOR_CELL = /^:?-+:?$/;
// A figure, with an optional sign, currency, thousands separators, percent or short unit.
// Only tried on short cells (MAX_FIGURE_LENGTH), so its optional spaces cannot run away.
const NUMERIC =
	/^[-+−(]?\s*(?:[A-Z]{3}\s?|[$€£¥])?\s*[-+−]?\d[\d,.\s' ]*\)?\s*(?:%|[A-Za-z²³]{1,4}\.?)?$/;

function heading_text(line) {
	const match = HEADING.exec(line);
	if (!match) return null;
	// Closing hashes ("## Stock ##") are dropped when a space sets them apart.
	let text = match[2].trimEnd();
	let end = text.length;
	while (end > 0 && text[end - 1] === "#") end -= 1;
	if (end === 0) text = "";
	else if (end < text.length && (text[end - 1] === " " || text[end - 1] === "\t")) {
		text = text.slice(0, end).trimEnd();
	}
	return text;
}

function is_rule(line) {
	const compact = line.replace(/[ \t]/g, "");
	if (compact.length < 3) return false;
	const mark = compact[0];
	if (mark !== "-" && mark !== "*" && mark !== "_") return false;
	for (const ch of compact) if (ch !== mark) return false;
	return true;
}

export function is_separator(line) {
	let row = line.trim();
	if (!row.includes("-")) return false;
	if (row.startsWith("|")) row = row.slice(1);
	if (row.endsWith("|")) row = row.slice(0, -1);
	return row.split("|").every((cell) => SEPARATOR_CELL.test(cell.trim()));
}

function is_table_start(lines, index) {
	const line = lines[index];
	const next = lines[index + 1];
	return (
		line !== undefined &&
		next !== undefined &&
		line.includes("|") &&
		is_separator(next) &&
		(next.includes("|") || line.trim().startsWith("|"))
	);
}

function starts_block(lines, index, depth) {
	const line = lines[index];
	return (
		FENCE.test(line) ||
		HEADING.test(line) ||
		LIST_ITEM.test(line) ||
		(depth < MAX_QUOTE_DEPTH && QUOTE.test(line)) ||
		is_table_start(lines, index)
	);
}

// ---------------------------------------------------------------------------------------------
// Streaming: what can be shown of an unfinished answer

function hold_back_table(lines) {
	// The run of table-looking lines at the end of the text.
	let start = lines.length;
	while (start > 0 && lines[start - 1].trim().startsWith("|")) start -= 1;
	if (start === lines.length) return lines;
	const run = lines.slice(start);
	// A table only becomes one when its separator row arrives; until then it is held back.
	if (run.length < 2 || !is_separator(run[1])) return lines.slice(0, start);
	return lines;
}

// A half-written link at the end of the last line shows its words until it is complete.
function hold_back_link(line) {
	const target = line.lastIndexOf("](");
	if (target !== -1 && !line.includes(")", target) && !line.includes("]", target + 1)) {
		const open = line.lastIndexOf("[", target);
		if (open !== -1) return line.slice(0, open) + line.slice(open + 1, target);
	}
	const open = line.lastIndexOf("[");
	if (open !== -1 && !line.includes("]", open)) {
		return line.slice(0, open) + line.slice(open + 1);
	}
	return line;
}

function hold_back_inline(text) {
	const block_start = text.lastIndexOf("\n\n") + 1;
	let tail = text.slice(block_start);
	const line_start = tail.lastIndexOf("\n") + 1;
	tail = tail.slice(0, line_start) + hold_back_link(tail.slice(line_start));
	// An unclosed ** or ` would show as a literal marker for a moment.
	if (tail.split("**").length % 2 === 0) {
		const at = tail.lastIndexOf("**");
		tail = tail.slice(0, at) + tail.slice(at + 2);
	}
	if (tail.split("`").length % 2 === 0) {
		const at = tail.lastIndexOf("`");
		tail = tail.slice(0, at) + tail.slice(at + 1);
	}
	return text.slice(0, block_start) + tail;
}

// The part of a streaming answer that can be drawn without flashing raw syntax.
export function stable_text(text) {
	const lines = String(text || "")
		.replace(/\r\n?/g, "\n")
		.split("\n");
	// The last line is unfinished unless the text ends with a newline.
	let last = lines.pop();
	if (last.trim().startsWith("|")) last = "";
	const kept = hold_back_table(lines);
	if (kept.length < lines.length) last = "";
	return hold_back_inline(kept.concat(last === undefined ? [] : [last]).join("\n"));
}

// ---------------------------------------------------------------------------------------------
// Inline

function ref_matcher(refs) {
	const names = [];
	const routes = new Map();
	for (const ref of refs || []) {
		const route = doc_route(ref);
		if (!route || routes.has(ref.name) || ref.name.length < 3) continue;
		routes.set(ref.name, { ref, route });
		names.push(ref.name);
	}
	if (!names.length) return null;
	names.sort((a, b) => b.length - a.length);
	const pattern = names.map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
	// A name inside a longer word or code is not the record: "310UB40" in "310UB40.4 universal beam"
	// is part of a section size, so a "." followed by a digit continues the word.
	return { regex: new RegExp(`(?<![\\w-])(?:${pattern})(?![\\w-]|\\.\\d)`, "g"), routes };
}

function ref_link(match, name) {
	const { ref, route } = match.routes.get(name);
	const label =
		ref.title && ref.title !== ref.name
			? `${ref.doctype} ${ref.name}: ${ref.title}`
			: `${ref.doctype} ${ref.name}`;
	return `<a class="fm-ref" href="${escape_html(route)}" title="${escape_html(label)}">${escape_html(name)}</a>`;
}

function text_run(text, ctx) {
	if (!text) return "";
	if (!ctx.refs || ctx.no_refs) return escape_html(text);
	let out = "";
	let last = 0;
	ctx.refs.regex.lastIndex = 0;
	for (const found of text.matchAll(ctx.refs.regex)) {
		out += escape_html(text.slice(last, found.index));
		out += ref_link(ctx.refs, found[0]);
		last = found.index + found[0].length;
	}
	return out + escape_html(text.slice(last));
}

// The first position at or after `from` where `test` holds, remembered per key. Within one line
// the questions for a key only move forward, so each key scans the line at most once.
function make_finder(s) {
	const cache = new Map();
	return (key, from, test) => {
		const hit = cache.get(key);
		if (hit && from >= hit.from && (hit.at === -1 || from <= hit.at)) return hit.at;
		let at = -1;
		for (let j = from; j < s.length; j++) {
			if (test(j)) {
				at = j;
				break;
			}
		}
		cache.set(key, { from, at });
		return at;
	};
}

const SPACE = /\s/;

// A link's destination from `start` (just after "]("): { url, end } or null.
function link_destination(s, start) {
	let j = start;
	while (s[j] === " " || s[j] === "\t") j += 1;
	const angle = s[j] === "<";
	if (angle) j += 1;
	const url_start = j;
	let depth = 0;
	for (; j < s.length; j++) {
		const ch = s[j];
		if (ch === "(") {
			if (depth === 1) return null;
			depth += 1;
		} else if (ch === ")") {
			if (depth === 0) break;
			depth -= 1;
		} else if (SPACE.test(ch) || ch === "<" || ch === ">") {
			break;
		}
	}
	const url = s.slice(url_start, j);
	if (angle && s[j] === ">") j += 1;
	const before_title = j;
	while (s[j] === " " || s[j] === "\t") j += 1;
	if (s[j] === '"' && j > before_title) {
		const close = s.indexOf('"', j + 1);
		if (close === -1) return null;
		j = close + 1;
		while (s[j] === " " || s[j] === "\t") j += 1;
	}
	return s[j] === ")" ? { url, end: j + 1 } : null;
}

// A link (or image) starting at the "[" at `open`: { label, url, end } or null.
function link_at(s, open, find, destinations) {
	const close = find("]", open + 1, (j) => s[j] === "]");
	if (close <= open + 1 || s[close + 1] !== "(") return null;
	// Several "[" can share one "]("; its destination is read once.
	if (!destinations.has(close)) destinations.set(close, link_destination(s, close + 2));
	const destination = destinations.get(close);
	if (!destination) return null;
	return { label: s.slice(open + 1, close), url: destination.url, end: destination.end };
}

const ESCAPABLE = /[\\`*_[\]()#+\-.!|~>{}]/;
const WORD = /[\p{L}\p{N}]/u;

function inline(source, ctx) {
	const s = String(source);
	const depth = ctx.depth || 0;
	if (depth > MAX_INLINE_DEPTH) return text_run(s, ctx);
	const inner = { ...ctx, depth: depth + 1 };
	const find = make_finder(s);
	const destinations = new Map();
	let out = "";
	let plain = "";
	const flush = () => {
		out += text_run(plain, ctx);
		plain = "";
	};
	let i = 0;
	while (i < s.length) {
		const ch = s[i];
		const next = s[i + 1];
		if (ch === "\\" && next && ESCAPABLE.test(next)) {
			plain += next;
			i += 2;
			continue;
		}
		if (ch === "`") {
			const end = find("`", i + 1, (j) => s[j] === "`");
			if (end > i + 1) {
				flush();
				out += `<code>${escape_html(s.slice(i + 1, end))}</code>`;
				i = end + 1;
				continue;
			}
		}
		if (ch === "!" && next === "[") {
			// An image shows its alt text; nothing is fetched.
			const image = link_at(s, i + 1, find, destinations);
			if (image) {
				plain += image.label;
				i = image.end;
				continue;
			}
		}
		if (ch === "[" && !ctx.in_link) {
			const link = link_at(s, i, find, destinations);
			if (link) {
				flush();
				const route = safe_desk_route(link.url, ctx.origin);
				const label = inline(link.label, { ...inner, in_link: true, no_refs: true });
				out += route ? `<a href="${escape_html(route)}">${label}</a>` : label;
				i = link.end;
				continue;
			}
		}
		if ((ch === "*" || ch === "_") && next === ch) {
			const close = find(ch + ch, i + 2, (j) => s[j] === ch && s[j + 1] === ch);
			if (close > i + 2 && s[i + 2] !== " ") {
				flush();
				out += `<strong>${inline(s.slice(i + 2, close), inner)}</strong>`;
				i = close + 2;
				continue;
			}
		}
		if ((ch === "*" || ch === "_") && next && next !== " " && next !== ch) {
			const before = s[i - 1];
			const opens = ch === "*" || !before || !WORD.test(before);
			const close = opens
				? find(
						"em" + ch,
						i + 1,
						(j) =>
							s[j] === ch &&
							s[j - 1] !== " " &&
							s[j + 1] !== ch &&
							s[j - 1] !== ch &&
							!(ch === "_" && s[j + 1] && WORD.test(s[j + 1]))
					)
				: -1;
			if (close > i + 1) {
				flush();
				out += `<em>${inline(s.slice(i + 1, close), inner)}</em>`;
				i = close + 1;
				continue;
			}
		}
		plain += ch;
		i += 1;
	}
	flush();
	return out;
}

function inline_lines(lines, ctx) {
	return lines.map((line) => inline(line.trim(), ctx)).join("<br>");
}

// ---------------------------------------------------------------------------------------------
// Tables

function split_row(line) {
	let row = line.trim();
	if (row.startsWith("|")) row = row.slice(1);
	if (row.endsWith("|") && !row.endsWith("\\|")) row = row.slice(0, -1);
	const cells = [];
	let cell = "";
	let in_code = false;
	for (let i = 0; i < row.length; i++) {
		const ch = row[i];
		if (ch === "\\" && row[i + 1] === "|") {
			cell += "|";
			i += 1;
		} else if (ch === "`") {
			in_code = !in_code;
			cell += ch;
		} else if (ch === "|" && !in_code) {
			cells.push(cell.trim());
			cell = "";
		} else {
			cell += ch;
		}
	}
	cells.push(cell.trim());
	return cells;
}

function plain_cell(cell) {
	return cell.replace(/[*_`]/g, "").trim();
}

function is_figure(value) {
	return value.length <= MAX_FIGURE_LENGTH && NUMERIC.test(value);
}

function column_kinds(header, separator, rows) {
	const aligns = split_row(separator).map((cell) => {
		const left = cell.startsWith(":");
		const right = cell.endsWith(":");
		if (right && !left) return "num";
		if (left && !right) return "text";
		return null;
	});
	return header.map((_, index) => {
		if (index === 0) return "first";
		if (aligns[index]) return aligns[index];
		const values = rows.map((row) => plain_cell(row[index] || "")).filter(Boolean);
		return values.length && values.every(is_figure) ? "num" : "text";
	});
}

function cell_class(kind) {
	if (kind === "num") return ' class="fm-num"';
	if (kind === "text") return ' class="is-text"';
	return "";
}

function render_table(block, ctx, label_id) {
	const header = split_row(block.lines[0]);
	const rows = block.lines.slice(2).map((line) => {
		const cells = split_row(line);
		return header.map((_, index) => cells[index] || "");
	});
	const kinds = column_kinds(header, block.lines[1], rows);
	const table_id = ctx.next_id("table");
	// The scrolling box is named once: by the line above the table, or else by a caption read
	// only by assistive technology, made of the column headings.
	let caption = "";
	let name_id = label_id;
	if (!name_id) {
		name_id = ctx.next_id("caption");
		const words = header.map(plain_cell).filter(Boolean).join(", ");
		caption = `<caption class="sr-only" id="${name_id}">${escape_html(words)}</caption>`;
	}
	const head = header
		.map(
			(cell, index) => `<th scope="col"${cell_class(kinds[index])}>${inline(cell, ctx)}</th>`
		)
		.join("");
	const body = rows
		.map((row, index) => {
			const hidden = index >= TABLE_PREVIEW_ROWS ? " hidden data-extra" : "";
			const cells = row
				.map((cell, column) => `<td${cell_class(kinds[column])}>${inline(cell, ctx)}</td>`)
				.join("");
			return `<tr${hidden}>${cells}</tr>`;
		})
		.join("");
	let actions = "";
	if (rows.length > TABLE_PREVIEW_ROWS) {
		actions +=
			`<button type="button" class="fm-textbtn" data-action="show-all" aria-controls="${table_id}" aria-expanded="false" data-count="${rows.length}">` +
			`<span class="fm-chevron" aria-hidden="true"></span><span>${escape_html(__("Show all {0}", [rows.length]))}</span></button>`;
	}
	// Shown by the panel when the table is wider than the drawer.
	actions += `<button type="button" class="fm-textbtn fm-widen" data-action="widen" hidden>${escape_html(__("Wider panel"))}</button>`;
	return (
		`<div class="fm-table-frame">` +
		`<div class="fm-table-wrap" role="region" tabindex="0" aria-labelledby="${name_id}">` +
		`<table class="fm-table" id="${table_id}">${caption}` +
		`<thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div></div>` +
		`<div class="fm-table-actions">${actions}</div>`
	);
}

// ---------------------------------------------------------------------------------------------
// Blocks

function list_block(lines, start, depth) {
	const taken = [];
	let i = start;
	while (i < lines.length) {
		const line = lines[i];
		if (!line.trim()) {
			// A blank line ends the list unless the list carries on after it.
			const next = lines[i + 1];
			if (next !== undefined && (LIST_ITEM.test(next) || /^[ \t]{2}/.test(next))) {
				i += 1;
				continue;
			}
			break;
		}
		if (
			taken.length &&
			!LIST_ITEM.test(line) &&
			starts_block(lines, i, depth) &&
			!/^[ \t]{2}/.test(line)
		) {
			break;
		}
		taken.push(line);
		i += 1;
	}
	return { block: { type: "list", lines: taken }, next: i };
}

function parse_blocks(text, depth = 0) {
	const lines = text.replace(/\r\n?/g, "\n").split("\n");
	const blocks = [];
	let i = 0;
	while (i < lines.length) {
		const line = lines[i];
		if (!line.trim()) {
			i += 1;
			continue;
		}
		const fence = FENCE.exec(line);
		if (fence) {
			const body = [];
			i += 1;
			while (i < lines.length && !lines[i].trim().startsWith(fence[1]))
				body.push(lines[i++]);
			i += 1;
			blocks.push({ type: "code", lines: body });
			continue;
		}
		if (is_table_start(lines, i)) {
			const taken = [lines[i], lines[i + 1]];
			i += 2;
			while (i < lines.length && lines[i].trim() && lines[i].includes("|"))
				taken.push(lines[i++]);
			blocks.push({ type: "table", lines: taken });
			continue;
		}
		const heading = heading_text(line);
		if (heading !== null) {
			blocks.push({ type: "heading", lines: [heading] });
			i += 1;
			continue;
		}
		if (is_rule(line)) {
			i += 1;
			continue;
		}
		if (LIST_ITEM.test(line)) {
			const { block, next } = list_block(lines, i, depth);
			blocks.push(block);
			i = next;
			continue;
		}
		if (depth < MAX_QUOTE_DEPTH && QUOTE.test(line)) {
			const taken = [];
			while (i < lines.length && QUOTE.test(lines[i])) taken.push(QUOTE.exec(lines[i++])[1]);
			blocks.push({ type: "quote", text: taken.join("\n"), depth: depth + 1 });
			continue;
		}
		const taken = [line];
		i += 1;
		while (
			i < lines.length &&
			lines[i].trim() &&
			!starts_block(lines, i, depth) &&
			!is_rule(lines[i])
		) {
			taken.push(lines[i++]);
		}
		blocks.push({ type: "paragraph", lines: taken });
	}
	return blocks;
}

function render_list(lines, ctx) {
	// Items with their indent; a deeper indent starts a list inside the previous item.
	const root = { indent: -1, children: [] };
	const stack = [root];
	let current = null;
	for (const line of lines) {
		const item = LIST_ITEM.exec(line);
		if (!item) {
			if (current) current.text.push(line);
			continue;
		}
		const indent = item[1].replace(/\t/g, "    ").length;
		while (stack.length > 1 && indent < stack[stack.length - 1].indent) stack.pop();
		const ordered = /\d/.test(item[2]);
		const fresh = () => ({ indent, ordered, start: parseInt(item[2], 10), children: [] });
		let list = stack[stack.length - 1];
		const parent = list.children[list.children.length - 1];
		if (
			list !== root &&
			parent &&
			indent >= list.indent + 2 &&
			stack.length <= MAX_LIST_DEPTH
		) {
			list = fresh();
			parent.lists.push(list);
			stack.push(list);
		} else if (list === root || (stack.length === 2 && list.ordered !== ordered)) {
			// A new list at the top, or a top-level switch between bullets and numbers.
			if (list !== root) stack.pop();
			list = fresh();
			root.children.push(list);
			stack.push(list);
		}
		current = { text: [item[3]], lists: [] };
		list.children.push(current);
	}
	const draw = (list) => {
		const tag = list.ordered ? "ol" : "ul";
		const start = list.ordered && list.start > 1 ? ` start="${list.start}"` : "";
		const items = list.children
			.map(
				(child) =>
					`<li>${inline_lines(child.text, ctx)}${child.lists.map(draw).join("")}</li>`
			)
			.join("");
		return `<${tag}${start}>${items}</${tag}>`;
	};
	return root.children.map(draw).join("");
}

function render_blocks(blocks, ctx) {
	let html = "";
	blocks.forEach((block, index) => {
		const next = blocks[index + 1];
		switch (block.type) {
			case "paragraph":
			case "heading": {
				// A line of text directly above a table names it for assistive technology.
				const label_id = next && next.type === "table" ? ctx.next_id("label") : null;
				block.label_id = label_id;
				const id = label_id ? ` id="${label_id}"` : "";
				const body = inline_lines(block.lines, ctx);
				html +=
					block.type === "heading"
						? `<p${id}><strong>${body}</strong></p>`
						: `<p${id}>${body}</p>`;
				break;
			}
			case "table": {
				const previous = blocks[index - 1];
				html += render_table(block, ctx, previous ? previous.label_id : null);
				break;
			}
			case "list":
				html += render_list(block.lines, ctx);
				break;
			case "code":
				html += `<pre><code>${escape_html(block.lines.join("\n"))}</code></pre>`;
				break;
			case "quote":
				html += `<blockquote>${render_blocks(parse_blocks(block.text, block.depth), ctx)}</blockquote>`;
				break;
		}
	});
	return html;
}

// Past MARKDOWN_LIMIT the answer is shown as escaped paragraphs.
function render_plain(text) {
	return text
		.split(/\n{2,}/)
		.filter((part) => part.trim())
		.map((part) => `<p>${escape_html(part).replace(/\n/g, "<br>")}</p>`)
		.join("");
}

// Options: `streaming` holds back unfinished syntax; `refs` are the records the backend named;
// `id_prefix` keeps element ids unique in the log; `origin` lets absolute links to this site
// through.
export function render_markdown(text, options = {}) {
	const raw = String(text || "").replace(/\r\n?/g, "\n");
	if (raw.length > MARKDOWN_LIMIT) return render_plain(raw);
	const source = options.streaming ? stable_text(raw) : raw;
	let counter = 0;
	const prefix = String(options.id_prefix || "fm-md").replace(/[^\w-]/g, "");
	const ctx = {
		refs: ref_matcher(options.refs),
		origin: options.origin || null,
		depth: 0,
		next_id: (kind) => `${prefix}-${kind}-${++counter}`,
	};
	return render_blocks(parse_blocks(source), ctx);
}

// A short plain-text version for the status region.
export function plain_text(text) {
	return String(text || "")
		.replace(/\r\n?/g, "\n")
		.split("\n")
		.filter((line) => !is_separator(line))
		.join("\n")
		.replace(/!?\[([^[\]\n]*)\]\([^()[\]\n]*\)/g, "$1")
		.replace(/[*_`#>|]+/g, " ")
		.replace(/\s+/g, " ")
		.trim();
}
