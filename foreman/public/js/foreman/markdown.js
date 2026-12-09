// The answer's Markdown, turned into HTML for the panel.
//
// Safe by construction rather than by cleaning afterwards: every piece of model text is escaped,
// and the only markup in the output is what this module writes. Raw HTML in the model's text is
// shown as text. Links survive only when they point inside Desk on this site; record links come
// only from the `refs` the backend supplied. There are no images.
//
// The subset is what section 8a allows: paragraphs, lists, bold, tables and links (plus emphasis,
// inline code, code blocks and quotes, which models use anyway). Headings become bold paragraphs.
//
// While an answer streams, `streaming` holds back what would flash as raw syntax: a table whose
// separator row has not arrived, an unfinished table row, and a half-written `**` or link.

import { __, escape_html } from "./text.js";
import { doc_route, safe_desk_route } from "./routes.js";

// Rows shown before "Show all" (section 8a, Result table).
export const TABLE_PREVIEW_ROWS = 6;

const FENCE = /^\s{0,3}(```|~~~)/;
const HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
const LIST_ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const QUOTE = /^\s{0,3}>\s?(.*)$/;
const TABLE_SEPARATOR = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
// A figure, with an optional sign, currency, thousands separators, percent or short unit.
const NUMERIC =
	/^[-+−(]?\s*(?:[A-Z]{3}\s?|[$€£¥])?\s*[-+−]?\d[\d,.\s' ]*\)?\s*(?:%|[A-Za-z²³]{1,4}\.?)?$/;

function is_table_start(lines, index) {
	const line = lines[index];
	const next = lines[index + 1];
	return (
		line !== undefined &&
		next !== undefined &&
		line.includes("|") &&
		next.includes("-") &&
		TABLE_SEPARATOR.test(next) &&
		(next.includes("|") || line.trim().startsWith("|"))
	);
}

function starts_block(lines, index) {
	const line = lines[index];
	return (
		FENCE.test(line) ||
		HEADING.test(line) ||
		LIST_ITEM.test(line) ||
		QUOTE.test(line) ||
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
	if (run.length < 2 || !TABLE_SEPARATOR.test(run[1])) return lines.slice(0, start);
	return lines;
}

function hold_back_inline(text) {
	const block_start = text.lastIndexOf("\n\n") + 1;
	let tail = text.slice(block_start);
	// A half-written link shows its words until the link is complete.
	tail = tail.replace(/\[([^\]\n]*)(\]\([^)\n]*)?$/, "$1");
	// An unclosed ** or ` would show as a literal marker for a moment.
	if ((tail.match(/\*\*/g) || []).length % 2) {
		const at = tail.lastIndexOf("**");
		tail = tail.slice(0, at) + tail.slice(at + 2);
	}
	if ((tail.match(/`/g) || []).length % 2) {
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
	return { regex: new RegExp(`(?<![\\w-])(?:${pattern})(?![\\w-])`, "g"), routes };
}

function ref_link(match, name) {
	const { ref, route } = match.routes.get(name);
	const label =
		ref.title && ref.title !== ref.name
			? `${ref.doctype} ${ref.name}: ${ref.title}`
			: `${ref.doctype} ${ref.name}`;
	return `<a class="fm-ref fm-num" href="${escape_html(route)}" title="${escape_html(label)}">${escape_html(name)}</a>`;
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

const LINK =
	/^\[([^\]\n]+)\]\(\s*<?([^()\s<>]*(?:\([^()\s]*\)[^()\s<>]*)*)>?(?:\s+"[^"\n]*")?\s*\)/;

function inline(source, ctx) {
	const s = String(source);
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
		if (ch === "\\" && next && /[\\`*_[\]()#+\-.!|~>{}]/.test(next)) {
			plain += next;
			i += 2;
			continue;
		}
		if (ch === "`") {
			const end = s.indexOf("`", i + 1);
			if (end > i + 1) {
				flush();
				out += `<code>${escape_html(s.slice(i + 1, end))}</code>`;
				i = end + 1;
				continue;
			}
		}
		if (ch === "[" && !ctx.in_link) {
			const match = LINK.exec(s.slice(i));
			if (match) {
				flush();
				const route = safe_desk_route(match[2], ctx.origin);
				const label = inline(match[1], { ...ctx, in_link: true, no_refs: true });
				out += route ? `<a href="${escape_html(route)}">${label}</a>` : label;
				i += match[0].length;
				continue;
			}
		}
		if ((ch === "*" || ch === "_") && next === ch) {
			const close = s.indexOf(ch + ch, i + 2);
			if (close > i + 2 && s[i + 2] !== " ") {
				flush();
				out += `<strong>${inline(s.slice(i + 2, close), ctx)}</strong>`;
				i = close + 2;
				continue;
			}
		}
		if ((ch === "*" || ch === "_") && next && next !== " " && next !== ch) {
			const before = s[i - 1];
			const opens = ch === "*" || !before || !/[\p{L}\p{N}]/u.test(before);
			let close = -1;
			for (let j = i + 1; opens && j < s.length; j++) {
				if (s[j] === ch && s[j - 1] !== " " && s[j + 1] !== ch && s[j - 1] !== ch) {
					if (ch === "_" && s[j + 1] && /[\p{L}\p{N}]/u.test(s[j + 1])) continue;
					close = j;
					break;
				}
			}
			if (close > i + 1) {
				flush();
				out += `<em>${inline(s.slice(i + 1, close), ctx)}</em>`;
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
		return values.length && values.every((value) => NUMERIC.test(value)) ? "num" : "text";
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
	const named = label_id
		? `aria-labelledby="${label_id}"`
		: `aria-label="${escape_html(__("Table"))}"`;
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
	let html =
		`<div class="fm-table-wrap" role="region" tabindex="0" ${named}>` +
		`<table class="fm-table" id="${table_id}" ${named}>` +
		`<thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
	if (rows.length > TABLE_PREVIEW_ROWS) {
		html +=
			`<button type="button" class="fm-textbtn" data-action="show-all" aria-controls="${table_id}" aria-expanded="false" data-count="${rows.length}">` +
			`${ctx.chevron}<span>${escape_html(__("Show all {0}", [rows.length]))}</span></button>`;
	}
	return html;
}

// ---------------------------------------------------------------------------------------------
// Blocks

function list_block(lines, start) {
	const taken = [];
	let i = start;
	while (i < lines.length) {
		const line = lines[i];
		if (!line.trim()) {
			// A blank line ends the list unless the list carries on after it.
			const next = lines[i + 1];
			if (next !== undefined && (LIST_ITEM.test(next) || /^\s{2,}\S/.test(next))) {
				i += 1;
				continue;
			}
			break;
		}
		if (
			taken.length &&
			!LIST_ITEM.test(line) &&
			starts_block(lines, i) &&
			!/^\s{2,}/.test(line)
		) {
			break;
		}
		taken.push(line);
		i += 1;
	}
	return { block: { type: "list", lines: taken }, next: i };
}

function parse_blocks(text) {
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
		const heading = HEADING.exec(line);
		if (heading) {
			blocks.push({ type: "heading", lines: [heading[2]] });
			i += 1;
			continue;
		}
		if (RULE.test(line)) {
			i += 1;
			continue;
		}
		if (LIST_ITEM.test(line)) {
			const { block, next } = list_block(lines, i);
			blocks.push(block);
			i = next;
			continue;
		}
		if (QUOTE.test(line)) {
			const taken = [];
			while (i < lines.length && QUOTE.test(lines[i])) taken.push(QUOTE.exec(lines[i++])[1]);
			blocks.push({ type: "quote", text: taken.join("\n") });
			continue;
		}
		const taken = [line];
		i += 1;
		while (
			i < lines.length &&
			lines[i].trim() &&
			!starts_block(lines, i) &&
			!RULE.test(lines[i])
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
		if (list !== root && parent && indent >= list.indent + 2) {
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
				html += `<blockquote>${render_blocks(parse_blocks(block.text), ctx)}</blockquote>`;
				break;
		}
	});
	return html;
}

// Options: `streaming` holds back unfinished syntax; `refs` are the records the backend named;
// `id_prefix` keeps element ids unique in the log; `origin` lets absolute links to this site
// through; `chevron` is the icon markup for "Show all".
export function render_markdown(text, options = {}) {
	const source = options.streaming ? stable_text(text) : String(text || "");
	let counter = 0;
	const prefix = String(options.id_prefix || "fm-md").replace(/[^\w-]/g, "");
	const ctx = {
		refs: ref_matcher(options.refs),
		origin: options.origin || null,
		chevron: options.chevron || "",
		next_id: (kind) => `${prefix}-${kind}-${++counter}`,
	};
	return render_blocks(parse_blocks(source), ctx);
}

// A short plain-text version for the status region.
export function plain_text(text) {
	return String(text || "")
		.replace(/\r\n?/g, "\n")
		.split("\n")
		.filter((line) => !TABLE_SEPARATOR.test(line) || !line.includes("-"))
		.join("\n")
		.replace(/\[([^\]\n]*)\]\([^)\n]*\)/g, "$1")
		.replace(/[*_`#>|]+/g, " ")
		.replace(/\s+/g, " ")
		.trim();
}
