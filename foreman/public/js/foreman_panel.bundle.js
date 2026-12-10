// The Foreman panel, loaded by foreman.bundle.js the first time Foreman is opened.

import { createApp } from "vue";
import Panel from "./foreman/Panel.vue";

frappe.provide("foreman");

function mount() {
	const host = document.createElement("div");
	host.className = "fm-host";
	document.body.append(host);

	const app = createApp(Panel);
	app.config.globalProperties.__ = window.__;
	const vm = app.mount(host);

	return {
		open: () => vm.open(),
		close: () => vm.close(),
		toggle: () => vm.toggle(),
		ask: (text) => vm.ask(text),
		is_open: () => vm.state.open,
	};
}

if (!foreman.panel) {
	foreman.panel = mount();
	// The drawer exists now, so the launchers can point at it.
	foreman.set_launcher_state();
}
