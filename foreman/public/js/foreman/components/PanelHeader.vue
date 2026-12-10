<template>
	<div class="fm-header" :class="{ 'has-rule': ruled }">
		<span class="fm-avatar" aria-hidden="true" v-html="glyph"></span>
		<h2 id="fm-title">{{ __("Foreman") }}</h2>
		<div class="fm-header__tools">
			<button
				type="button"
				class="fm-icon-btn"
				:aria-label="__('New conversation')"
				:title="__('New conversation')"
				@click="$emit('new')"
			>
				<Icon name="new" />
			</button>
			<button
				type="button"
				class="fm-icon-btn fm-expand"
				:aria-label="__('Open full page')"
				:title="__('Open full page, with all your conversations')"
				@click="$emit('full-page')"
			>
				<Icon name="expand" />
			</button>
			<button
				type="button"
				class="fm-icon-btn"
				:aria-label="__('Close Foreman')"
				:title="__('Close (Esc)')"
				@click="$emit('close')"
			>
				<Icon name="x" />
			</button>
		</div>
	</div>
</template>

<script>
import { GLYPH_SVG } from "../glyph";
import Icon from "./Icon.vue";

export default {
	name: "PanelHeader",
	components: { Icon },
	props: {
		// Drawn when there is no context chip below the header to carry the rule.
		ruled: { type: Boolean, default: false },
	},
	emits: ["new", "full-page", "close"],
	data() {
		return { glyph: GLYPH_SVG };
	},
};
</script>
