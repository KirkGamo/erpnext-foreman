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
			<PanelHeader
				:wide="ui.wide"
				:ruled="!show_chip"
				@new="start_new"
				@toggle-wide="toggle_wide"
				@close="close"
			/>
			<ContextChip
				v-if="show_chip"
				:page="ui.page"
				:title="ui.page_label"
				@remove="remove_chip"
			/>
			<MessageList
				ref="list"
				:turns="state.turns"
				:prompts="ui.prompts || []"
				:configured="configured"
				:now="ui.now"
				:busy="busy"
				:requests="state.action_requests"
				:errors="state.action_errors"
				:clock_offset="state.clock_offset"
				@prompt="send_prompt"
				@retry="retry_turn"
				@resend="resend_turn"
				@jumped="focus_input"
				@decide="decide"
				@change="focus_input"
			/>
			<div class="sr-only" role="status">{{ spoken }}</div>
			<ClosedNotice
				v-if="state.closed"
				ref="closed"
				:message="state.closed.message"
				@new="start_new"
			/>
			<MessageComposer
				v-else
				ref="composer"
				:busy="busy"
				:error="state.composer_error"
				:disabled="!configured"
				:last_prompt="ui.last_prompt"
				:restore="state.restore_draft"
				@restored="state.restore_draft = null"
				@send="send_text"
				@stop="stop_turn"
			/>
		</div>
	</aside>
</template>

<script>
import { nextTick } from "vue";
import * as store from "./store.js";
import { is_busy } from "./turns.js";
import PanelHeader from "./components/PanelHeader.vue";
import ContextChip from "./components/ContextChip.vue";
import MessageList from "./components/MessageList.vue";
import MessageComposer from "./components/Composer.vue";
import ClosedNotice from "./components/ClosedNotice.vue";

const { state, ui } = store;

// Below this the drawer is a full-screen sheet (matches the stylesheet).
const SHEET_MAX_WIDTH = 767;
// The page keeps at least this much room beside a docked drawer, as Frappe's Flow panel does;
// narrower windows get the drawer over the page instead.
const MIN_PAGE_WIDTH = 880;
// The status region is emptied first, so the same words are read out again when they repeat.
const ANNOUNCE_DELAY_MS = 50;

export default {
	name: "ForemanPanel",
	components: { PanelHeader, ContextChip, MessageList, MessageComposer, ClosedNotice },
	data() {
		return { state, ui, spoken: "", return_focus: null };
	},
	computed: {
		busy() {
			return is_busy(state);
		},
		show_chip() {
			return Boolean(ui.page && ui.page_label && !ui.page_removed);
		},
		configured() {
			const boot = (window.frappe && frappe.boot && frappe.boot.foreman) || {};
			return boot.configured !== false;
		},
	},
	watch: {
		"ui.wide"() {
			this.place();
		},
		"state.announcements"() {
			this.spoken = "";
			clearTimeout(this.announce_timer);
			this.announce_timer = setTimeout(() => {
				this.spoken = state.announcement;
			}, ANNOUNCE_DELAY_MS);
		},
	},
	mounted() {
		this.on_resize = () => this.place();
		window.addEventListener("resize", this.on_resize);
		store.start();
	},
	beforeUnmount() {
		window.removeEventListener("resize", this.on_resize);
		store.stop_watchdog();
		this.set_page_inert(false);
	},
	methods: {
		open() {
			if (state.open) return;
			this.return_focus = document.activeElement;
			close_flow();
			state.open = true;
			store.on_open();
			this.after_toggle();
			nextTick(() => this.focus_input());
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
		// Open and send a prompt from outside the panel (the workspace's "Ask Foreman" block), as a
		// starter prompt in the empty state does, once the remembered conversation has loaded.
		ask(text) {
			this.open();
			// As with the composer: nothing is sent while Foreman is not set up; the panel says why.
			if (!this.configured) return Promise.resolve("not_configured");
			return store.ask(text).then((outcome) => {
				nextTick(() => {
					if (outcome === "sent" && this.$refs.list) this.$refs.list.to_bottom();
					this.focus_input();
				});
				return outcome;
			});
		},
		after_toggle() {
			this.place();
			foreman.set_launcher_state(state.open);
		},
		// Dock beside the page only when the page keeps its room; otherwise cover it.
		place() {
			const root = document.documentElement;
			root.classList.toggle("fm-wide", state.open && ui.wide);
			const width = parseFloat(getComputedStyle(root).getPropertyValue("--fm-drawer-w"));
			const docked =
				state.open &&
				window.innerWidth > SHEET_MAX_WIDTH &&
				window.innerWidth - width >= MIN_PAGE_WIDTH;
			root.classList.toggle("fm-docked", docked);
			// The full-screen sheet is modal: Tab stays inside it rather than reaching the page
			// it covers.
			this.set_page_inert(state.open && window.innerWidth <= SHEET_MAX_WIDTH);
		},
		set_page_inert(on) {
			const host = this.$el.parentElement;
			if (on) {
				this.made_inert = this.made_inert || [];
				for (const element of document.body.children) {
					if (element === host || element.inert || element.tagName === "SCRIPT")
						continue;
					element.inert = true;
					this.made_inert.push(element);
				}
			} else if (this.made_inert) {
				for (const element of this.made_inert) element.inert = false;
				this.made_inert = null;
			}
		},
		// The composer, or "Start a new conversation" when the conversation can take no more.
		focus_input() {
			nextTick(() => {
				const target = state.closed ? this.$refs.closed : this.$refs.composer;
				if (target) target.focus();
			});
		},
		send_text(text) {
			if (store.send(text)) this.$refs.list.to_bottom();
		},
		send_prompt(text) {
			this.send_text(text);
			this.focus_input();
		},
		stop_turn() {
			store.stop();
			this.focus_input();
		},
		retry_turn(turn) {
			store.retry(turn);
			this.$refs.list.to_bottom();
			this.focus_input();
		},
		resend_turn(turn) {
			store.resend(turn);
			this.$refs.list.to_bottom();
			this.focus_input();
		},
		// Sign-off moves focus to the receipt (Docket.vue); a discarded docket becomes a line, so
		// focus goes back to the composer.
		decide({ id, kind }) {
			const calls = {
				confirm: store.confirm_action,
				discard: store.discard_action,
				discard_draft: store.discard_draft,
			};
			const pending = calls[kind] && calls[kind](id);
			if (pending && kind !== "confirm") {
				pending.then((done) => {
					if (done) this.focus_input();
				});
			}
		},
		start_new() {
			store.new_conversation();
			this.focus_input();
		},
		remove_chip() {
			store.remove_page();
			this.focus_input();
		},
		toggle_wide() {
			store.set_wide(!ui.wide);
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
</script>
