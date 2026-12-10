<template>
	<aside
		id="fm-drawer"
		ref="drawer"
		class="fm-root fm-drawer"
		:class="{ 'is-open': state.open, 'is-resizing': dragging }"
		aria-labelledby="fm-title"
		:inert="!state.open || null"
		@keydown.esc.stop.prevent="close"
	>
		<!-- While the full page is on screen it shows the conversation, and the drawer stays closed
		     and empty: one composer, one copy of each element id. -->
		<div v-if="!ui.full_page" class="fm-drawer__inner">
			<ResizeHandle
				v-if="state.open"
				:width="width"
				@resize="resize"
				@reset="reset_width"
				@dragging="(on) => (dragging = on)"
			/>
			<PanelHeader
				:ruled="!show_chip"
				@new="start_new"
				@full-page="open_full_page"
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
				:drafts="drafts"
				:session="state.session"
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
import ResizeHandle from "./components/ResizeHandle.vue";
import { SHEET_MAX_WIDTH, drawer_width } from "./layout.js";

const { state, ui } = store;

// The page keeps at least this much room beside a docked drawer, as Frappe's Flow panel does;
// narrower windows get the drawer over the page instead.
const MIN_PAGE_WIDTH = 880;
// The status region is emptied first, so the same words are read out again when they repeat.
const ANNOUNCE_DELAY_MS = 50;

export default {
	name: "ForemanPanel",
	components: {
		PanelHeader,
		ContextChip,
		MessageList,
		MessageComposer,
		ClosedNotice,
		ResizeHandle,
	},
	provide: { fm_surface: "drawer" },
	data() {
		return {
			state,
			ui,
			drafts: store.drafts,
			spoken: "",
			return_focus: null,
			dragging: false,
			window_width: 0,
		};
	},
	computed: {
		busy() {
			return is_busy(state);
		},
		// The drawer's width on screen, which follows the window's breakpoints when not chosen.
		width() {
			return drawer_width(ui.width, this.window_width);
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
		"ui.width"() {
			this.place();
		},
		// The page follows the handle without easing, and text is not selected on the way.
		dragging(on) {
			document.documentElement.classList.toggle("fm-resizing", on);
		},
		// The full page and the drawer never both show the conversation: arriving on the page
		// closes the drawer, and "Open in side panel" opens it again on the page the user left.
		"ui.full_page"(on) {
			if (on && state.open) {
				state.open = false;
				this.after_toggle();
			} else if (!on && ui.reopen_drawer) {
				ui.reopen_drawer = false;
				this.open();
			}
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
		this.window_width = window.innerWidth;
		this.on_resize = () => {
			this.window_width = window.innerWidth;
			this.place();
		};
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
			// On the full page the launchers and Ctrl+J go to its composer instead.
			if (ui.full_page) {
				if (foreman.page_focus) foreman.page_focus();
				return;
			}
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
			// A width chosen with the handle; otherwise the stylesheet's default for the window.
			if (ui.width) root.style.setProperty("--fm-drawer-w", `${ui.width}px`);
			else root.style.removeProperty("--fm-drawer-w");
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
		// The header's expand control: this conversation on the full page. Desk's page change
		// closes the drawer (the ui.full_page watcher).
		open_full_page() {
			foreman.open_full_page(state.session);
		},
		resize(width, remember = true) {
			store.set_width(width, { remember });
		},
		reset_width() {
			store.set_width(null);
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
