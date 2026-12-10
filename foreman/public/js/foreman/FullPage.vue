<template>
	<div
		v-if="ui.full_page"
		ref="root"
		class="fm-root fm-page"
		:class="{ 'shows-list': list_open }"
		:style="{ '--fm-page-top': `${top}px`, '--fm-page-bottom': `${bottom}px` }"
	>
		<nav
			ref="nav"
			class="fm-sessions"
			aria-labelledby="fm-sessions-title"
			@keydown="on_list_key"
		>
			<div class="fm-sessions__head">
				<h2 id="fm-sessions-title">{{ __("Conversations") }}</h2>
				<!-- The label is hidden, not removed, where the column is narrow: it stays the
				     button's name. -->
				<button
					type="button"
					class="fm-btn fm-btn--outline fm-sessions__new"
					:title="__('New conversation')"
					@click="start_new"
				>
					<Icon name="new" /><span class="fm-sessions__new-label">{{
						__("New conversation")
					}}</span>
				</button>
			</div>
			<div class="fm-sessions__scroll">
				<p v-if="list.loaded && !list.rows.length" class="fm-sessions__empty">
					{{ __("No conversations yet. Your questions to Foreman are kept here.") }}
				</p>
				<section
					v-for="group in groups"
					:key="group.key"
					class="fm-sessions__group"
					:aria-labelledby="`fm-day-${group.key}`"
				>
					<h3 :id="`fm-day-${group.key}`" class="fm-sessions__day">{{ group.label }}</h3>
					<ul class="fm-sessions__list">
						<li v-for="row in group.rows" :key="row.session">
							<a
								class="fm-session"
								:href="href(row)"
								:data-session="row.session"
								:aria-current="row.session === state.session ? 'page' : null"
								:tabindex="row.session === roving ? 0 : -1"
								@click="picked($event, row)"
								@focus="roving = row.session"
							>
								<span class="fm-session__title">{{ title(row) }}</span>
								<span class="fm-session__meta">
									<span class="fm-num">{{ when(row) }}</span>
									<span
										v-for="marker in markers(row)"
										:key="marker.key"
										class="fm-pill"
										:data-color="marker.colour"
										>{{ marker.text }}</span
									>
								</span>
							</a>
						</li>
					</ul>
				</section>
				<p v-if="list.failed" class="fm-sessions__status">
					{{ __("Couldn't load your conversations.") }}
					<button type="button" class="fm-textlink" @click="retry_list">
						{{ __("Try again") }}
					</button>
				</p>
				<button
					v-else-if="list.more"
					ref="more"
					type="button"
					class="fm-textbtn fm-sessions__more"
					:aria-disabled="list.loading ? 'true' : null"
					@click="load_more"
				>
					{{ list.loading ? __("Loading…") : __("Show more conversations") }}
				</button>
			</div>
		</nav>

		<section class="fm-page__main" aria-labelledby="fm-page-title">
			<div class="fm-page__bar">
				<button
					type="button"
					class="fm-textbtn fm-page__to-list"
					:aria-expanded="list_open ? 'true' : 'false'"
					@click="show_list"
				>
					<Icon name="list" />{{ __("Conversations") }}
				</button>
				<h2 id="fm-page-title" class="fm-page__title">{{ current_title }}</h2>
			</div>
			<div v-if="missing" class="fm-page__missing">
				<div class="fm-notice" data-tone="amber">
					<Icon name="info" />
					<p>
						{{
							__(
								"That conversation isn't available. It may belong to someone else or no longer exist."
							)
						}}
					</p>
				</div>
			</div>
			<MessageList
				ref="messages"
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
		</section>
	</div>
</template>

<script>
import { nextTick, reactive } from "vue";
import * as store from "./store.js";
import { is_busy } from "./turns.js";
import { full_page_route } from "./routes.js";
import { is_missing, on_route_session, url_for } from "./full_page.js";
import {
	group_rows,
	last_active,
	make_list_state,
	make_session_list,
	row_markers,
	row_title,
} from "./sessions.js";
import MessageList from "./components/MessageList.vue";
import MessageComposer from "./components/Composer.vue";
import ClosedNotice from "./components/ClosedNotice.vue";
import Icon from "./components/Icon.vue";

const { state, ui } = store;
const ANNOUNCE_DELAY_MS = 50;
// The list follows the conversation (a new one, an answer, a sign-off) after this pause.
const REFRESH_DELAY_MS = 400;
// A minute is the finest the list's times show.
const CLOCK_MS = 60000;

function call(method, args, type) {
	return new Promise((resolve, reject) => {
		frappe
			.call({ method: `foreman.api.${method}`, type, args })
			.then((r) => resolve(r && r.message), reject);
	});
}

function user_time_zone() {
	const zones = (window.frappe && frappe.boot && frappe.boot.time_zone) || {};
	return zones.user || zones.system || null;
}

export default {
	name: "ForemanPage",
	components: { MessageList, MessageComposer, ClosedNotice, Icon },
	provide: { fm_surface: "page" },
	data() {
		const list = reactive(make_list_state());
		return {
			state,
			ui,
			drafts: store.drafts,
			list,
			sessions: make_session_list({ state: list, call }),
			spoken: "",
			list_open: false,
			missing: false,
			roving: null,
			top: 0,
			bottom: 0,
			clock: Date.now(),
		};
	},
	computed: {
		busy() {
			return is_busy(state);
		},
		configured() {
			const boot = (window.frappe && frappe.boot && frappe.boot.foreman) || {};
			return boot.configured !== false;
		},
		groups() {
			return group_rows(this.list.rows, this.clock, user_time_zone());
		},
		current_title() {
			const row = this.list.rows.find((r) => r.session === state.session);
			if (row) return row_title(row);
			const first = state.turns.find((turn) => turn.user_text);
			return first ? row_title({ title: first.user_text }) : __("New conversation");
		},
		// What changes the list: another conversation, a message, an answer, a decision.
		list_signature() {
			const last = state.turns[state.turns.length - 1];
			let pending = 0;
			for (const turn of state.turns) {
				pending += (turn.actions || []).filter((a) => a.status === "pending").length;
			}
			return [state.session, state.turns.length, last && last.status, pending].join("|");
		},
	},
	watch: {
		"ui.full_page"(on) {
			if (on && !this.visible) this.show();
			if (!on) this.hide();
		},
		// Another conversation in the URL: a row picked, a link followed, Back or Forward.
		"ui.route_session"(route_session) {
			const step = on_route_session({
				full_page: ui.full_page,
				route_session,
				session: state.session,
			});
			if (step === "open") this.open(route_session);
			else if (step === "sync") this.sync_url();
		},
		// The URL names the conversation on screen, so it can be bookmarked, reloaded or shared
		// with oneself in another tab.
		"state.session"(session) {
			if (ui.full_page) this.sync_url();
			// Tab into the list lands on the conversation on screen, unless the reader is in it.
			const in_list = this.$refs.nav && this.$refs.nav.contains(document.activeElement);
			if (!in_list && this.list.rows.some((row) => row.session === session)) {
				this.roving = session;
			}
		},
		// Only while the page is on screen: the drawer's messages change the same conversation, and
		// the page refreshes its list each time it is shown again.
		list_signature() {
			if (!ui.full_page || !state.session) return;
			clearTimeout(this.refresh_timer);
			this.refresh_timer = setTimeout(() => this.sessions.refresh(), REFRESH_DELAY_MS);
		},
		"state.announcements"() {
			this.spoken = "";
			clearTimeout(this.announce_timer);
			this.announce_timer = setTimeout(() => {
				this.spoken = state.announcement;
			}, ANNOUNCE_DELAY_MS);
		},
		"list.rows"() {
			this.keep_roving();
		},
	},
	mounted() {
		this.on_resize = () => this.measure();
		window.addEventListener("resize", this.on_resize);
		store.update_page();
		if (ui.full_page) this.show();
	},
	beforeUnmount() {
		window.removeEventListener("resize", this.on_resize);
		clearInterval(this.clock_timer);
		clearTimeout(this.refresh_timer);
		if (this.observer) this.observer.disconnect();
	},
	methods: {
		// Each time Desk shows the page: the conversation its URL names, a fresh list, the
		// composer focused.
		show() {
			this.visible = true;
			this.missing = false;
			this.list_open = false;
			this.clock = Date.now();
			clearInterval(this.clock_timer);
			this.clock_timer = setInterval(() => (this.clock = Date.now()), CLOCK_MS);
			const shown = store.on_page_show();
			this.after_open(shown);
			if (this.list.loaded) this.sessions.refresh();
			else this.sessions.load_more();
			nextTick(() => {
				this.measure();
				this.watch_more();
				this.focus_input();
			});
		},
		// Desk keeps the page's element when another page is shown: nothing here runs until the page
		// is shown again.
		hide() {
			this.visible = false;
			clearInterval(this.clock_timer);
			this.clock_timer = null;
			clearTimeout(this.refresh_timer);
		},
		open(session) {
			this.missing = false;
			this.after_open(store.open_session(session));
		},
		after_open(pending) {
			Promise.resolve(pending).then((result) => {
				if (!is_missing(result)) return;
				this.missing = true;
				this.sync_url();
			});
		},
		sync_url() {
			const route = url_for({ route_session: ui.route_session, session: state.session });
			if (!route) return;
			frappe.route_flags.replace_route = true;
			frappe.set_route(route);
		},
		// The page fills the window below Desk's page head; the list and the conversation each
		// scroll on their own.
		measure() {
			if (!this.$refs.root) return;
			this.top = Math.max(
				0,
				Math.round(this.$refs.root.getBoundingClientRect().top + window.scrollY)
			);
			// On a phone Desk fixes its own navigation bar to the bottom of the window, over the
			// composer unless the page stops above it.
			const bar = document.querySelector("frappe-mobile-nav, .desk-mobile-nav");
			const rect = bar && bar.getBoundingClientRect();
			this.bottom =
				rect && rect.height && getComputedStyle(bar).position === "fixed"
					? Math.max(0, Math.round(window.innerHeight - rect.top))
					: 0;
		},
		// "Show more conversations" loads the next page by itself when it scrolls into view.
		watch_more() {
			if (this.observer || !window.IntersectionObserver) return;
			this.observer = new IntersectionObserver((entries) => {
				if (entries.some((entry) => entry.isIntersecting)) this.load_more();
			});
			this.$watch(
				() => this.$refs.more,
				(element, before) => {
					if (before) this.observer.unobserve(before);
					if (element) this.observer.observe(element);
				},
				{ immediate: true, flush: "post" }
			);
		},
		load_more() {
			this.sessions.load_more();
		},
		retry_list() {
			if (this.list.loaded) this.sessions.refresh();
			else this.sessions.load_more();
		},
		href(row) {
			return `/desk/${full_page_route(row.session).map(encodeURIComponent).join("/")}`;
		},
		title(row) {
			return row_title(row);
		},
		when(row) {
			return last_active(row.last_message_at, this.clock, user_time_zone());
		},
		markers(row) {
			return row_markers(row);
		},
		// Desk's own link handling routes to the row (and a new tab with Ctrl or Cmd); the page
		// then opens it from the URL. Focus goes to the composer once it is open.
		picked(event, row) {
			if (event.ctrlKey || event.metaKey || event.shiftKey) return;
			this.list_open = false;
			if (row.session === state.session) {
				event.preventDefault();
				this.focus_input();
				return;
			}
			const unwatch = this.$watch(
				() => state.session === row.session && !state.syncing,
				(ready) => {
					if (!ready) return;
					unwatch();
					this.say(__("Conversation opened: {0}", [row_title(row)]));
					this.focus_input();
				}
			);
			setTimeout(unwatch, 5000);
		},
		say(text) {
			this.spoken = "";
			clearTimeout(this.announce_timer);
			this.announce_timer = setTimeout(() => (this.spoken = text), ANNOUNCE_DELAY_MS);
		},
		// The rows are one stop for Tab; the arrow keys, Home and End move between them.
		rows_in_order() {
			return Array.from(
				this.$refs.nav ? this.$refs.nav.querySelectorAll(".fm-session") : []
			);
		},
		keep_roving() {
			const ids = this.list.rows.map((row) => row.session);
			const in_list = this.$refs.nav && this.$refs.nav.contains(document.activeElement);
			if (in_list && ids.includes(this.roving)) return;
			if (ids.includes(state.session)) this.roving = state.session;
			else if (!ids.includes(this.roving)) this.roving = ids[0] || null;
		},
		on_list_key(event) {
			if (event.key === "Escape" && this.list_open) {
				event.preventDefault();
				this.list_open = false;
				this.focus_input();
				return;
			}
			const rows = this.rows_in_order();
			const at = rows.indexOf(document.activeElement);
			if (at === -1) return;
			const moves = {
				ArrowDown: Math.min(rows.length - 1, at + 1),
				ArrowUp: Math.max(0, at - 1),
				Home: 0,
				End: rows.length - 1,
			};
			if (!(event.key in moves)) return;
			event.preventDefault();
			const next = rows[moves[event.key]];
			this.roving = next.dataset.session;
			next.focus();
			if (
				event.key === "ArrowDown" &&
				moves.ArrowDown === rows.length - 1 &&
				this.list.more
			) {
				this.load_more();
			}
		},
		// Narrow windows show the list or the conversation, not both.
		show_list() {
			this.list_open = true;
			this.keep_roving();
			nextTick(() => {
				const rows = this.rows_in_order();
				const target = rows.find((row) => row.dataset.session === this.roving) || rows[0];
				if (target) target.focus();
				else this.$refs.nav.querySelector("button").focus();
			});
		},
		focus_input() {
			nextTick(() => {
				const target = state.closed ? this.$refs.closed : this.$refs.composer;
				if (target) target.focus();
			});
		},
		send_text(text) {
			this.missing = false;
			if (store.send(text)) this.$refs.messages.to_bottom();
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
			this.$refs.messages.to_bottom();
			this.focus_input();
		},
		resend_turn(turn) {
			store.resend(turn);
			this.$refs.messages.to_bottom();
			this.focus_input();
		},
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
			this.missing = false;
			this.list_open = false;
			store.new_conversation();
			this.focus_input();
		},
	},
};
</script>
