// The few Frappe globals the panel uses, standing in for Desk, plus a player that answers the
// panel's API calls and replays a scenario's realtime events with their recorded timing.
// Loaded before the built panel bundle. No network: everything comes from scenarios.js.

(function () {
	"use strict";

	const params = new URLSearchParams(location.hash.slice(1));
	const H = (window.H = {
		calls: [],
		handlers: {},
		// 1 plays events at their recorded pace; 0.1 ten times faster.
		speed: Number(params.get("speed") || 1),
	});

	function format(text, args) {
		return String(text).replace(/\{(\d+)\}/g, (m, i) =>
			args && args[i] !== undefined ? String(args[i]) : m
		);
	}

	window.__ = format;
	window.format_number = (value, format, decimals) =>
		Number(value).toLocaleString("en-NZ", {
			minimumFractionDigits: decimals ?? 0,
			maximumFractionDigits: decimals ?? 3,
		});
	// Desk formats money and dates by the site's settings; the demo site uses NZD and dd-mm-yyyy.
	window.format_currency = (value) =>
		"$" +
		Number(value).toLocaleString("en-NZ", {
			minimumFractionDigits: 2,
			maximumFractionDigits: 2,
		});

	window.frappe = {
		boot: { foreman: { enabled: true, configured: true, user_name: "Hana Kereama" } },
		session: { user: "hana@tasmanridge.example" },
		provide(path) {
			let node = window;
			for (const part of path.split(".")) node = node[part] = node[part] || {};
			return node;
		},
		get_route: () => H.route || [],
		datetime: {
			str_to_user(value) {
				const [date, time] = String(value).split(" ");
				const [y, m, d] = date.split("-");
				return [d, m, y].join("-") + (time ? " " + time.slice(0, 5) : "");
			},
		},
		realtime: {
			socket: { connected: true, on() {} },
			on(name, handler) {
				(H.handlers[name] = H.handlers[name] || []).push(handler);
			},
		},
		call(options) {
			H.calls.push({ method: options.method, type: options.type, args: options.args });
			console.info("[harness] call", options.method, options.args);
			const reply = H.answer(options.method.replace("foreman.api.", ""), options.args || {});
			return new Promise((resolve, reject) => {
				setTimeout(
					() =>
						reply === undefined
							? reject(new Error("no answer"))
							: resolve({ message: reply }),
					H.delay(reply && reply.__delay !== undefined ? reply.__delay : 150)
				);
			});
		},
	};

	window.foreman = {
		set_launcher_state() {
			const button = document.getElementById("launcher");
			if (button && foreman.panel)
				button.setAttribute("aria-expanded", String(foreman.panel.is_open()));
		},
		launcher_for_focus: () => document.getElementById("launcher"),
	};

	H.delay = (ms) => Math.round(ms * H.speed);

	H.emit = function (event) {
		console.info("[harness] event", event.seq, event.type);
		(H.handlers.foreman_event || []).forEach((handler) => handler(event));
	};

	// Replay a list of [delay_ms, event] pairs; `until` stops early to freeze a state.
	H.play = function (steps, until) {
		let at = 0;
		const last = until === undefined ? steps.length : until;
		steps.slice(0, last).forEach(([wait, event]) => {
			at += H.delay(wait);
			setTimeout(() => H.emit(event), at);
		});
	};

	// Filled in by scenarios.js.
	H.answer = () => undefined;
})();
