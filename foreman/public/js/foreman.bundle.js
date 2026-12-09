// Loaded on every Desk page, so it stays small: it adds the launcher beside Notifications in the
// sidebar, binds Ctrl+J, and fetches the panel bundle the first time Foreman is opened.

import { GLYPH_SVG } from "./foreman/glyph";

const PANEL_BUNDLE = "foreman_panel.bundle.js";
const LAUNCHER_CLASS = "fm-launcher";

frappe.provide("foreman");

foreman.is_available = function () {
	// The server only sends boot data to users who may use Foreman.
	return Boolean(frappe.boot.foreman && frappe.boot.foreman.enabled);
};

let panel_loading = null;

function load_panel() {
	if (foreman.panel) return Promise.resolve(foreman.panel);
	if (!panel_loading) {
		panel_loading = frappe.require(PANEL_BUNDLE).then(() => {
			panel_loading = null;
			if (!foreman.panel) throw new Error("Foreman panel bundle did not load");
			return foreman.panel;
		});
	}
	return panel_loading;
}

foreman.toggle = function () {
	return load_panel().then((panel) => panel.toggle());
};

foreman.launchers = function () {
	return Array.from(document.querySelectorAll(`.${LAUNCHER_CLASS}`));
};

// The panel calls this whenever it opens or closes.
foreman.set_launcher_state = function (open) {
	for (const button of foreman.launchers()) {
		button.setAttribute("aria-expanded", String(open));
	}
};

// Where focus goes when the panel closes: the launcher if it is on screen, otherwise whatever had
// focus before the panel opened.
foreman.launcher_for_focus = function () {
	return foreman.launchers().find((button) => button.offsetParent !== null) || null;
};

function make_launcher() {
	const shortcut = frappe.ui.keys.get_shortcut_label("ctrl+j");
	const container = document.createElement("div");
	container.className = "sidebar-item-container fm-launcher-item";
	container.innerHTML = `
		<div class="standard-sidebar-item">
			<button type="button" class="btn-reset item-anchor ${LAUNCHER_CLASS}"
				aria-expanded="${foreman.panel ? foreman.panel.is_open() : false}"
				aria-controls="fm-drawer" aria-keyshortcuts="Control+J">
				<span class="sidebar-item-icon fm-launcher__mark" aria-hidden="true">${GLYPH_SVG}</span>
				<span class="sidebar-item-label"></span>
				<span class="sidebar-item-suffix"><span class="keyboard-shortcut"></span></span>
			</button>
		</div>`;
	const button = container.querySelector("button");
	button.title = __("Foreman ({0})", [shortcut]);
	container.querySelector(".sidebar-item-label").textContent = __("Foreman");
	container.querySelector(".keyboard-shortcut").textContent = shortcut;
	button.addEventListener("click", () => foreman.toggle());
	return container;
}

// The sidebar's band of standard rows (Search, Notification, Flow) is the closest Desk v16 has to
// a navbar. It is filled in once per sidebar, so add the launcher after it and only once.
function add_launcher() {
	const band = document.querySelector(".body-sidebar .standard-items-band");
	if (!band || band.querySelector(`.${LAUNCHER_CLASS}`)) return;
	band.append(make_launcher());
}

function is_toggle_key(event) {
	return (
		(event.ctrlKey || event.metaKey) &&
		!event.altKey &&
		!event.shiftKey &&
		event.key &&
		event.key.toLowerCase() === "j"
	);
}

// Capture phase, so Foreman owns Ctrl+J everywhere, including the form's "Jump to field", which
// stays in the form's menu, and the browser's downloads shortcut.
function bind_shortcut() {
	window.addEventListener(
		"keydown",
		(event) => {
			if (!is_toggle_key(event) || event.isComposing) return;
			event.preventDefault();
			event.stopPropagation();
			foreman.toggle();
		},
		true
	);
	frappe.ui.keys.standard_shortcuts.push({
		shortcut: "ctrl+j",
		description: __("Open or close Foreman"),
	});
}

$(document).on("app_ready", () => {
	if (!foreman.is_available()) return;
	bind_shortcut();
	add_launcher();
	// The sidebar fills its band after it announces itself.
	$(document).on("sidebar_setup", () => setTimeout(add_launcher, 0));
});
