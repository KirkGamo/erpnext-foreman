// The drawer's width (PLAN 8a: 420px, resizable from 360 to 640px), without Vue or Frappe so it
// can be tested on its own. The handle on the drawer's inner edge is a vertical separator whose
// value is the drawer's width: moving it left makes the drawer wider.

export const MIN_WIDTH = 360;
export const MAX_WIDTH = 640;
// One arrow press, and one with Shift held.
export const STEP = 16;
export const BIG_STEP = 64;
// Below this the drawer is a full-screen sheet with nothing to resize (matches the stylesheet).
export const SHEET_MAX_WIDTH = 767;
// From this window width the default drawer is 420px; below it, 380px.
export const WIDE_WINDOW = 1200;

export function default_width(window_width) {
	return window_width >= WIDE_WINDOW ? 420 : 380;
}

// A width the user chose, kept within the range; null for anything that is not a number.
export function clamp_width(value) {
	if (value === null || value === undefined || value === "") return null;
	const number = Number(value);
	if (!Number.isFinite(number)) return null;
	return Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(number)));
}

// The width on screen: the user's, or the default for this window.
export function drawer_width(chosen, window_width) {
	return clamp_width(chosen) ?? default_width(window_width);
}

export function can_resize(window_width) {
	return window_width > SHEET_MAX_WIDTH;
}

// The width a key press on the handle asks for: a number, "reset" for the default, or null when
// the key is not the handle's.
export function width_for_key(key, current, { shift = false } = {}) {
	const step = shift ? BIG_STEP : STEP;
	switch (key) {
		case "ArrowLeft":
			return clamp_width(current + step);
		case "ArrowRight":
			return clamp_width(current - step);
		case "Home":
			return MIN_WIDTH;
		case "End":
			return MAX_WIDTH;
		case "Enter":
			return "reset";
		default:
			return null;
	}
}

// The width while dragging: the drawer runs from the pointer to the right edge of the layout
// viewport (document.documentElement.clientWidth, which leaves out a classic scroll bar).
export function width_from_pointer(window_width, client_x) {
	return clamp_width(window_width - client_x);
}

// The width remembered before the handle existed: the header's "Wider panel" toggle.
export function migrate_wide(stored_wide, stored_width) {
	if (clamp_width(stored_width) !== null) return clamp_width(stored_width);
	return stored_wide === "1" ? MAX_WIDTH : null;
}
