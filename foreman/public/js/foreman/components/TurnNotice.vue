<template>
	<p v-if="view.tone === 'quiet'" class="fm-quiet">
		<Icon :name="view.icon" /><span>{{ view.message }}</span>
	</p>
	<div v-else class="fm-notice" :data-tone="view.tone">
		<Icon :name="view.icon" />
		<div>
			<p>{{ view.message }}</p>
			<button
				v-if="latest && (view.retry || view.resend)"
				type="button"
				class="fm-btn fm-btn--outline"
				:aria-disabled="busy ? 'true' : 'false'"
				@click="!busy && $emit(view.retry ? 'retry' : 'resend')"
			>
				<Icon name="retry" />{{ __("Try again") }}
			</button>
		</div>
	</div>
</template>

<script>
import { failure_view } from "../turns.js";
import Icon from "./Icon.vue";

export default {
	name: "TurnNotice",
	components: { Icon },
	props: {
		error: { type: Object, required: true },
		// Another turn is running; a retry would be refused.
		busy: { type: Boolean, default: false },
		// Only the newest turn of a conversation can be run again.
		latest: { type: Boolean, default: false },
	},
	emits: ["retry", "resend"],
	computed: {
		view() {
			return failure_view(this.error);
		},
	},
};
</script>
