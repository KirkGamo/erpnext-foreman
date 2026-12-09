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

			<div
				ref="log"
				class="fm-log"
				role="log"
				aria-live="polite"
				aria-relevant="additions"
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
					<div
						v-if="turn.text"
						class="fm-reply"
						:aria-busy="turn.status === 'streaming' ? 'true' : 'false'"
					>
						<p class="fm-reply__text">{{ turn.text }}</p>
					</div>
					<div v-if="turn.error" class="fm-notice" data-tone="red">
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
					<button type="submit" class="fm-send" :aria-label="__('Send')">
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
import { state, add_local_turn, accept_response, fail_turn } from "./store";

// Six lines of the composer's 20px line height.
const COMPOSER_MAX_HEIGHT = 120;

export default {
	name: "ForemanPanel",
	data() {
		return { state, draft: "", glyph: GLYPH_SVG, return_focus: null };
	},
	watch: {
		"state.turns": {
			deep: true,
			handler() {
				this.stick_to_bottom();
			},
		},
	},
	methods: {
		open() {
			if (state.open) return;
			this.return_focus = document.activeElement;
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
			document.documentElement.classList.toggle("fm-docked", state.open);
			foreman.set_launcher_state(state.open);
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
				() => fail_turn(turn)
			);
		},
	},
};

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
