// The second layer behind markdown.js: the rendered answer passes through DOMPurify with the
// renderer's own allowlist before it reaches the page. markdown.js already escapes all model
// text and writes only these tags; this catches a mistake in it rather than doing the work.

import DOMPurify from "dompurify";
import { DESK_HREF, OUTPUT_TAGS } from "./markdown.js";

const attributes = [...new Set(Object.values(OUTPUT_TAGS).flat())];

const CONFIG = {
	ALLOWED_TAGS: Object.keys(OUTPUT_TAGS),
	ALLOWED_ATTR: attributes,
	ALLOW_DATA_ATTR: false,
	ALLOW_ARIA_ATTR: false,
	ALLOW_UNKNOWN_PROTOCOLS: false,
	// Links must stay inside Desk. DOMPurify checks every attribute not listed as URI-safe
	// against this pattern, so the renderer's other attributes are listed as URI-safe below.
	ALLOWED_URI_REGEXP: DESK_HREF,
	ADD_URI_SAFE_ATTR: attributes.filter((name) => name !== "href"),
};

export function sanitise(html) {
	return DOMPurify.sanitize(html, CONFIG);
}
