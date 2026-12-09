// The panel's icons: the inner markup of a 24 x 24 SVG, drawn in `currentColor`. Static strings
// written here; nothing from the server or the model goes into them.

const stroke = (paths, width = 1.75) =>
	`<g fill="none" stroke="currentColor" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round">${paths}</g>`;

export const ICONS = {
	x: stroke('<path d="M18 6 6 18M6 6l12 12"/>'),
	new: stroke(
		'<path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.4 2.6a2 2 0 0 1 2.8 2.8L12 14.6 8 16l1.4-4z"/>',
		1.6
	),
	expand: stroke('<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>', 1.6),
	collapse: stroke('<path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/>', 1.6),
	chevron: stroke('<path d="m9 18 6-6-6-6"/>'),
	"chevron-down": stroke('<path d="m6 9 6 6 6-6"/>'),
	"arrow-up": stroke('<path d="M12 19V5M5 12l7-7 7 7"/>', 2),
	"arrow-down": stroke('<path d="M12 5v14M5 12l7 7 7-7"/>', 2),
	stop: '<rect x="4" y="4" width="16" height="16" rx="3" fill="currentColor"/>',
	file: stroke(
		'<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
		1.6
	),
	alert: stroke('<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5M12 16.5v.01"/>'),
	info: stroke('<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.5v.01"/>'),
	"cloud-off": stroke(
		'<path d="m3 3 18 18"/><path d="M6.2 8.3A5.5 5.5 0 0 0 7 19h10c.6 0 1.1-.1 1.6-.3M21.4 15.7A4 4 0 0 0 17.5 10h-.3A6 6 0 0 0 9.9 5.4"/>'
	),
	retry: stroke('<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>'),
	list: stroke('<path d="M9 6h12M9 12h12M9 18h12M4 6h.01M4 12h.01M4 18h.01"/>', 1.9),
	check: stroke('<path d="M20 6 9 17l-5-5"/>', 2),
	clock: stroke('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
	"minus-circle": stroke('<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>'),
	spin:
		'<g fill="none" stroke-width="2.5"><circle cx="12" cy="12" r="9" stroke="currentColor" opacity=".25"/>' +
		'<path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" stroke-linecap="round"/></g>',
};

export function icon_svg(name, class_name = "") {
	const cls = class_name ? ` class="${class_name}"` : "";
	return `<svg${cls} viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICONS[name] || ""}</svg>`;
}
