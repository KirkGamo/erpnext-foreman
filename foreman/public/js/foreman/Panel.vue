<template>
	<aside
		id="fm-drawer"
		ref="drawer"
		class="fm-root fm-drawer"
		:class="{ 'is-open': state.open }"
		aria-labelledby="fm-title"
		:inert="!state.open || null"
		@keydown.esc.stop.prevent="close"
	>
		<div class="fm-drawer__inner">
			<div class="fm-header">
				<span class="fm-avatar" aria-hidden="true" v-html="glyph"></span>
				<h2 id="fm-title">{{ __("Foreman") }}</h2>
				<div class="fm-header__tools">
					<button
						type="button"
						class="fm-icon-btn"
						:aria-label="__('Close Foreman')"
						:title="__('Close (Esc)')"
						@click="close"
					>
						<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
							<path
								d="M18 6 6 18M6 6l12 12"
								fill="none"
								stroke="currentColor"
								stroke-width="1.75"
								stroke-linecap="round"
							/>
						</svg>
					</button>
				</div>
			</div>

			<!-- Streaming text is not announced word by word; the status region below speaks each
			     finished answer, failure or rejection once. -->
			<div
				ref="log"
				class="fm-log"
				role="log"
				aria-live="off"
				:aria-label="__('Conversation')"
				tabindex="-1"
			>
				<div v-if="!state.turns.length" class="fm-empty">
					<h3>{{ __("Ask about stock, jobs, orders or money.") }}</h3>
				</div>
				<div
					v-for="turn in state.turns"
					:key="turn.client_ref || turn.turn"
					class="fm-turn"
				>
					<div class="fm-user">
						<span class="fm-user__who">{{ __("You") }}</span>{{ turn.user_text }}
					</div>
					<div v-if="turn.text" class="fm-reply">
						<p class="fm-reply__text">{{ turn.text }}</p>
					</div>
					<div v-if="turn.status === 'failed'" class="fm-notice" data-tone="amber">
						<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
							<g
								fill="none"
								stroke="currentColor"
								stroke-width="1.75"
								stroke-linecap="round"
								stroke-linejoin="round"
							>
								<path d="m3 3 18 18" />
								<path
									d="M6.2 8.3A5.5 5.5 0 0 0 7 19h10c.6 0 1.1-.1 1.6-.3M21.4 15.7A4 4 0 0 0 17.5 10h-.3A6 6 0 0 0 9.9 5.4"
								/>
							</g>
						</svg>
						<p>{{ turn.error }}</p>
					</div>
					<div v-else-if="turn.status === 'rejected'" class="fm-notice" data-tone="red">
						<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
							<g
								fill="none"
								stroke="currentColor"
								stroke-width="1.75"
								stroke-linecap="round"
							>
								<circle cx="12" cy="12" r="9" />
								<path d="M12 7.5v5.5M12 16.5v.01" />
							</g>
						</svg>
						<p>{{ turn.error }}</p>
					</div>
				</div>
			</div>
			<div class="sr-only" role="status">{{ state.announcement }}</div>

			<form class="fm-composer" @submit.prevent="send">
				<div class="fm-composer__box">
					<label class="sr-only" for="fm-input">{{ __("Message Foreman") }}</label>
					<textarea
						id="fm-input"
						ref="input"
						v-model="draft"
						rows="1"
						:placeholder="__('Ask about stock, jobs, orders…')"
						aria-describedby="fm-hint"
						@input="autosize"
						@keydown.enter="on_enter"
					></textarea>
					<button
						type="submit"
						class="fm-send"
						:aria-label="__('Send')"
						:aria-disabled="busy ? 'true' : 'false'"
					>
						<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
							<path
								d="M12 19V5M5 12l7-7 7 7"
								fill="none"
								stroke="currentColor"
								stroke-width="2"
								stroke-linecap="round"
								stroke-linejoin="round"
							/>
						</svg>
					</button>
				</div>
				<p id="fm-hint" class="sr-only">
					{{ __("Enter to send, Shift+Enter for a new line") }}
				</p>
			</form>
		</div>
	</aside>
</template>

<script>
import { nextTick } from "vue";
import { GLYPH_SVG } from "./glyph";
import {
	state,
	is_busy,
	add_local_turn,
	accept_response,
	fail_send,
	expire_stalled,
} from "./store";

// Six lines of the composer's 20px line height.
const COMPOSER_MAX_HEIGHT = 120;
// Below this the drawer is a full-screen sheet (matches the stylesheet).
const SHEET_MAX_WIDTH = 767;
// The page keeps at least this much room beside a docked drawer, as Frappe's Flow panel does;
// narrower windows get the drawer over the page instead.
const MIN_PAGE_WIDTH = 880;
const WATCHDOG_INTERVAL_MS = 1000;

export default {
	name: "ForemanPanel",
	data() {
		return { state, draft: "", glyph: GLYPH_SVG, return_focus: null };
	},
	computed: {
		busy() {
			return is_busy();
		},
	},
	watch: {
		"state.turns": {
			deep: true,
			handler() {
				this.stick_to_bottom();
			},
		},
	},
	mounted() {
		this.on_resize = () => this.place();
		window.addEventListener("resize", this.on_resize);
		this.watchdog = setInterval(expire_stalled, WATCHDOG_INTERVAL_MS);
	},
	beforeUnmount() {
		window.removeEventListener("resize", this.on_resize);
		clearInterval(this.watchdog);
	},
	methods: {
		open() {
			if (state.open) return;
			this.return_focus = document.activeElement;
			close_flow();
			state.open = true;
			this.after_toggle();
			nextTick(() => this.$refs.input.focus());
		},
		close() {
			if (!state.open) return;
			const had_focus = this.$refs.drawer.contains(document.activeElement);
			state.open = false;
			this.after_toggle();
			if (had_focus) {
				const target = foreman.launcher_for_focus() || this.return_focus;
				if (target && target.isConnected) target.focus();
			}
		},
		toggle() {
			state.open ? this.close() : this.open();
		},
		after_toggle() {
			this.place();
			foreman.set_launcher_state(state.open);
		},
		// Dock beside the page only when the page keeps its room; otherwise cover it.
		place() {
			const width = parseFloat(
				getComputedStyle(document.documentElement).getPropertyValue("--fm-drawer-w")
			);
			const docked =
				state.open &&
				window.innerWidth > SHEET_MAX_WIDTH &&
				window.innerWidth - width >= MIN_PAGE_WIDTH;
			document.documentElement.classList.toggle("fm-docked", docked);
		},
		on_enter(event) {
			if (event.shiftKey || event.isComposing) return;
			event.preventDefault();
			this.send();
		},
		autosize() {
			const input = this.$refs.input;
			input.style.height = "auto";
			input.style.height = Math.min(input.scrollHeight, COMPOSER_MAX_HEIGHT) + "px";
		},
		stick_to_bottom() {
			nextTick(() => {
				const log = this.$refs.log;
				if (log) log.scrollTop = log.scrollHeight;
			});
		},
		send() {
			// One turn at a time: the typed text stays until the running turn ends.
			if (this.busy) return;
			const text = this.draft.trim();
			if (!text) return;
			const turn = add_local_turn(text);
			this.draft = "";
			nextTick(() => this.autosize());
			const args = {
				text,
				client_ref: turn.client_ref,
				page: JSON.stringify(current_page()),
			};
			// Left out until there is one: form encoding would send null as an empty string.
			if (state.session) args.session = state.session;
			frappe.call({ method: "foreman.api.send_message", type: "POST", args }).then(
				(r) => accept_response(turn, r && r.message),
				() => fail_send(turn)
			);
		},
	},
};

// Flow and Foreman would both dock on the right. Flow exposes window.flow.toggle() for apps
// (frappe/public/js/flow_launcher.bundle.js), but not whether it is open; data-flow-docked on
// <html> says it is open and docked.
function close_flow() {
	const docked = document.documentElement.hasAttribute("data-flow-docked");
	if (docked && window.flow && typeof window.flow.toggle === "function") window.flow.toggle();
}

function current_page() {
	const route = frappe.get_route() || [];
	const views = { Form: "form", List: "list", Workspaces: "workspace" };
	const view = views[route[0]] || "other";
	return {
		view,
		doctype: view === "form" || view === "list" ? route[1] || null : null,
		docname: view === "form" ? route[2] || null : null,
		route: window.location.pathname,
	};
}
</script>
