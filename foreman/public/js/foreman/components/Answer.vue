<template>
	<div class="fm-reply" :class="{ 'is-streaming': streaming }">
		<!-- render_markdown escapes every piece of model text and writes only its own markup
		     (markdown.js); record links come only from the refs the backend supplied. -->
		<div v-if="turn.text" class="fm-md" v-html="html" @click="on_click"></div>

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
import { last_route } from "../activity.js";
import { doc_route, pill_colour, unique_refs } from "../routes.js";
import { icon_svg } from "../icons.js";
import DocChip from "./DocChip.vue";
import Icon from "./Icon.vue";

const CHIP_LIMIT = 6;

export default {
	name: "AnswerText",
	components: { DocChip, Icon },
	props: {
		turn: { type: Object, required: true },
		streaming: { type: Boolean, default: false },
		id_prefix: { type: String, required: true },
	},
	data() {
		return { all_chips: false, chip_limit: CHIP_LIMIT };
	},
	computed: {
		finished() {
			return this.turn.status === "completed";
		},
		refs() {
			return unique_refs([this.turn.refs, ...this.turn.activity.map((entry) => entry.refs)]);
		},
		html() {
			return render_markdown(this.turn.text, {
				streaming: this.streaming,
				refs: this.refs,
				id_prefix: this.id_prefix,
				origin: window.location.origin,
				chevron: icon_svg("chevron-down"),
			});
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
	methods: {
		// "Show all" under a long table is part of the rendered answer, so it is handled here.
		on_click(event) {
			const button = event.target.closest('[data-action="show-all"]');
			if (!button || !this.$el.contains(button)) return;
			const table = this.$el.querySelector(
				`#${CSS.escape(button.getAttribute("aria-controls"))}`
			);
			if (!table) return;
			const open = button.getAttribute("aria-expanded") !== "true";
			table.querySelectorAll("tr[data-extra]").forEach((row) => (row.hidden = !open));
			button.setAttribute("aria-expanded", String(open));
			button.classList.toggle("is-open", open);
			button.querySelector("span").textContent = open
				? __("Show fewer")
				: __("Show all {0}", [button.dataset.count]);
		},
	},
};
</script>
