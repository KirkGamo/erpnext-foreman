// The Foreman panel, loaded by foreman.bundle.js the first time Foreman is opened.

import { createApp } from "vue";
import Panel from "./foreman/Panel.vue";
import { EVENT_NAME, apply_event } from "./foreman/store";

frappe.provide("foreman");

function mount() {
	const host = document.createElement("div");
	host.className = "fm-host";
	document.body.append(host);

	const app = createApp(Panel);
	app.config.globalProperties.__ = window.__;
	const vm = app.mount(host);

	frappe.realtime.on(EVENT_NAME, apply_event);

	return {
		open: () => vm.open(),
		close: () => vm.close(),
		toggle: () => vm.toggle(),
		is_open: () => vm.state.open,
	};
}

if (!foreman.panel) {
	foreman.panel = mount();
	// The drawer exists now, so the launchers can point at it.
	foreman.set_launcher_state();
}
