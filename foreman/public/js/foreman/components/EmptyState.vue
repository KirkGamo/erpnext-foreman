<template>
	<div class="fm-empty">
		<h3>{{ __("Ask about stock, jobs, orders or money.") }}</h3>
		<p>
			{{
				__(
					"Foreman reads ERPNext with your permissions and asks before it changes anything."
				)
			}}
		</p>
		<div v-if="!configured" class="fm-notice" data-tone="amber">
			<Icon name="info" />
			<p>
				{{
					__(
						"Foreman isn't set up yet. An administrator needs to set the model key in Foreman Settings."
					)
				}}
			</p>
		</div>
		<ul v-else-if="ordered.length" class="fm-prompts" :aria-label="__('Suggested questions')">
			<li
				v-for="(prompt, index) in ordered"
				:key="prompt.kind + prompt.text"
				:class="{ 'is-page': index > 0 && index === first_page }"
			>
				<button type="button" class="fm-prompt" @click="$emit('prompt', prompt.text)">
					{{ prompt.text }}
				</button>
			</li>
		</ul>
	</div>
</template>

<script>
import Icon from "./Icon.vue";

export default {
	name: "EmptyState",
	components: { Icon },
	props: {
		prompts: { type: Array, default: () => [] },
		configured: { type: Boolean, default: true },
	},
	emits: ["prompt"],
	computed: {
		// The prompts for the user's role first, then the ones about this page, set apart.
		ordered() {
			const valid = (this.prompts || []).filter((p) => p && typeof p.text === "string");
			return [
				...valid.filter((p) => p.kind !== "page"),
				...valid.filter((p) => p.kind === "page"),
			];
		},
		first_page() {
			return this.ordered.findIndex((p) => p.kind === "page");
		},
	},
};
</script>
