// Desk routes and record references, without Frappe, so they can be tested on their own.

// As frappe.router.slug: "Purchase Order" becomes "purchase-order".
export function doctype_slug(doctype) {
	return String(doctype).toLowerCase().replace(/ /g, "-");
}

// The Desk form of a record the backend named in `refs`. Links are only ever built from refs,
// never guessed from text.
export function doc_route(ref) {
	if (!ref || typeof ref.doctype !== "string" || typeof ref.name !== "string") return null;
	if (!ref.doctype || !ref.name) return null;
	return `/desk/${encodeURIComponent(doctype_slug(ref.doctype))}/${encodeURIComponent(ref.name)}`;
}

// A link Foreman may show: a path inside Desk on this site. Anything else (another site, another
// part of this site, a script URL, a path that climbs out of /desk) is refused. `origin`, when
// given, lets an absolute link to this site through as its path.
export function safe_desk_route(url, origin) {
	if (typeof url !== "string") return null;
	let path = url.trim();
	if (origin && path.toLowerCase().startsWith(String(origin).toLowerCase() + "/")) {
		path = path.slice(String(origin).length);
	}
	if (!/^\/desk(?:[/?#]|$)/.test(path)) return null;
	if (/[\s\\<>"'`]/.test(path) || path.includes("//")) return null;
	let decoded;
	try {
		decoded = decodeURIComponent(path);
	} catch {
		return null;
	}
	// No "." or ".." segment and no control character, written plainly or percent-encoded.
	if (/(^|\/)\.\.?(\/|[?#]|$)/.test(decoded) || decoded.includes("//")) return null;
	if (/[\u0000-\u001f\u007f-\u009f\\]/.test(decoded)) return null;
	return path;
}

// ERPNext indicator colours to the pill colours the panel draws. Anything unknown is gray, and
// the status word always goes with it.
const PILL_COLOURS = {
	green: "green",
	darkgreen: "green",
	orange: "amber",
	yellow: "amber",
	amber: "amber",
	red: "red",
	blue: "blue",
	cyan: "blue",
	"light-blue": "blue",
};

export function pill_colour(indicator) {
	return PILL_COLOURS[String(indicator || "").toLowerCase()] || "gray";
}

// One entry per record, in the order the backend gave them.
export function unique_refs(lists) {
	const seen = new Set();
	const out = [];
	for (const list of lists) {
		for (const ref of list || []) {
			if (!doc_route(ref)) continue;
			const key = `${ref.doctype}\u0000${ref.name}`;
			if (seen.has(key)) continue;
			seen.add(key);
			out.push(ref);
		}
	}
	return out;
}

// The page context sent with a message (docs/contracts.md 1.1, PageContext), from Desk's route
// array (frappe.get_route()) and the path on screen.
export function page_context(route, pathname) {
	const parts = Array.isArray(route) ? route : [];
	const views = { Form: "form", List: "list", Workspaces: "workspace" };
	const view = views[parts[0]] || "other";
	return {
		view,
		doctype: view === "form" || view === "list" ? parts[1] || null : null,
		docname: view === "form" ? (parts[2] === undefined ? null : String(parts[2])) : null,
		route: pathname || "",
	};
}
