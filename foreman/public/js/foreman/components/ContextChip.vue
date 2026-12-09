<template>
	<div class="fm-context">
		<span class="fm-chip">
			<Icon name="file" />
			<span class="fm-chip__text"
				>{{ __("Looking at: {0}", [label]) }} <span>({{ kind }})</span></span
			>
			<button
				type="button"
				class="fm-icon-btn"
				:aria-label="__('Stop sharing {0} with Foreman', [label])"
				:title="__('Leave this page out of the next message')"
				@click="$emit('remove')"
			>
				<Icon name="x" />
			</button>
		</span>
	</div>
</template>

<script>
import Icon from "./Icon.vue";

export default {
	name: "ContextChip",
	components: { Icon },
	props: {
		page: { type: Object, required: true },
		title: { type: String, required: true },
	},
	emits: ["remove"],
	computed: {
		label() {
			return this.page.view === "form" ? this.title : __(this.title);
		},
		kind() {
			if (this.page.view === "list") return __("List");
			if (this.page.view === "workspace") return __("Workspace");
			return __(this.page.doctype || "");
		},
	},
};
</script>
