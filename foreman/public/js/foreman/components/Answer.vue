<template>
	<div class="fm-reply" :class="{ 'is-streaming': streaming }">
		<!-- render_markdown escapes every piece of model text and writes only its own markup
		     (markdown.js); DOMPurify then holds it to the same allowlist (sanitise.js). Record
		     links come only from the refs the backend supplied. -->
		<div
			v-if="turn.text"
			ref="md"
			class="fm-md"
			v-html="html"
			@click="on_click"
			@scroll.capture="on_scroll"
		></div>

		<template v-if="finished">
			<ul v-if="chips.length" class="fm-docs" :aria-label="__('Documents')">
				<li v-for="chip in chips_shown" :key="chip.route">
					<DocChip :chip="chip" />
				</li>
			</ul>
			<button
				v-if="chips.length > chip_limit"
				type="button"
				class="fm-textbtn"
				:aria-expanded="all_chips ? 'true' : 'false'"
				@click="all_chips = !all_chips"
			>
				<Icon name="chevron-down" :class="{ 'is-flipped': all_chips }" />
				<span>{{
					all_chips ? __("Show fewer") : __("Show all {0}", [chips.length])
				}}</span>
			</button>
			<a v-if="list_route" class="fm-link" :href="list_route">
				<Icon name="list" />{{ __("Open in list view") }}
			</a>
		</template>
	</div>
</template>

<script>
import { render_markdown } from "../markdown.js";
import { sanitise } from "../sanitise.js";
import { ui, set_width, drawer_width } from "../store.js";
import { MAX_WIDTH, can_resize } from "../layout.js";
import { last_route } from "../activity.js";
import { doc_route, pill_colour, unique_refs } from "../routes.js";
import DocChip from "./DocChip.vue";
import Icon from "./Icon.vue";

const CHIP_LIMIT = 6;

export default {
	name: "AnswerText",
	components: { DocChip, Icon },
	// "drawer" or "page": only the drawer has a wider width to offer.
	inject: { surface: { from: "fm_surface", default: "drawer" } },
	props: {
		turn: { type: Object, required: true },
		streaming: { type: Boolean, default: false },
		id_prefix: { type: String, required: true },
	},
	data() {
		return { ui, all_chips: false, chip_limit: CHIP_LIMIT, shown_text: this.turn.text };
	},
	computed: {
		finished() {
			return this.turn.status === "completed";
		},
		refs() {
			return unique_refs([this.turn.refs, ...this.turn.activity.map((entry) => entry.refs)]);
		},
		html() {
			return sanitise(
				render_markdown(this.shown_text, {
					streaming: this.streaming,
					refs: this.refs,
					id_prefix: this.id_prefix,
					origin: window.location.origin,
				})
			);
		},
		chips() {
			return unique_refs([this.turn.refs]).map((ref) => ({
				route: doc_route(ref),
				doctype: ref.doctype,
				name: ref.name,
				title: ref.title || null,
				status: ref.status || null,
				colour: pill_colour(ref.indicator),
			}));
		},
		chips_shown() {
			return this.all_chips ? this.chips : this.chips.slice(0, CHIP_LIMIT);
		},
		list_route() {
			return last_route(this.turn.activity);
		},
	},
	watch: {
		// While the answer streams it is drawn at most once a frame, however fast deltas arrive.
		"turn.text"(text) {
			if (!this.streaming) {
				this.shown_text = text;
				return;
			}
			if (this.frame) return;
			this.frame = requestAnimationFrame(() => {
				this.frame = null;
				this.shown_text = this.turn.text;
			});
		},
		streaming(now) {
			if (!now) {
				cancelAnimationFrame(this.frame);
				this.frame = null;
				this.shown_text = this.turn.text;
			}
		},
		html() {
			this.$nextTick(() => this.measure_tables());
		},
		"ui.width"() {
			this.$nextTick(() => this.measure_tables());
		},
	},
	mounted() {
		this.resize = new ResizeObserver(() => this.measure_tables());
		this.resize.observe(this.$el);
		this.measure_tables();
	},
	beforeUnmount() {
		cancelAnimationFrame(this.frame);
		this.resize.disconnect();
	},
	methods: {
		// Each table box says which sides have more to scroll to (for its edge shadows), and a
		// table wider than the drawer offers the drawer's widest width.
		measure_tables() {
			if (!this.$refs.md) return;
			this.$refs.md.querySelectorAll(".fm-table-wrap").forEach((wrap) => {
				this.mark_edges(wrap);
				const actions = wrap.parentElement.nextElementSibling;
				const widen = actions && actions.querySelector('[data-action="widen"]');
				// The full page and the full-screen sheet below 768px have no wider width to offer.
				const can_widen =
					this.surface === "drawer" &&
					can_resize(window.innerWidth) &&
					drawer_width() < MAX_WIDTH;
				if (widen) widen.hidden = !can_widen || wrap.scrollWidth <= wrap.clientWidth + 1;
			});
		},
		mark_edges(wrap) {
			const frame = wrap.parentElement;
			const end = wrap.scrollWidth - wrap.clientWidth - wrap.scrollLeft;
			frame.classList.toggle("has-more-start", wrap.scrollLeft > 1);
			frame.classList.toggle("has-more-end", end > 1);
		},
		on_scroll(event) {
			if (event.target.classList && event.target.classList.contains("fm-table-wrap")) {
				this.mark_edges(event.target);
			}
		},
		// "Show all" and "Wider panel" under a table are part of the rendered answer.
		on_click(event) {
			const button = event.target.closest("[data-action]");
			if (!button || !this.$el.contains(button)) return;
			if (button.dataset.action === "widen") {
				set_width(MAX_WIDTH);
				return;
			}
			if (button.dataset.action !== "show-all") return;
			const table = this.$el.querySelector(
				`#${CSS.escape(button.getAttribute("aria-controls"))}`
			);
			if (!table) return;
			const open = button.getAttribute("aria-expanded") !== "true";
			table.querySelectorAll("tr[data-extra]").forEach((row) => (row.hidden = !open));
			button.setAttribute("aria-expanded", String(open));
			button.classList.toggle("is-open", open);
			button.querySelector("span:last-child").textContent = open
				? __("Show fewer")
				: __("Show all {0}", [button.dataset.count]);
		},
	},
};
</script>
