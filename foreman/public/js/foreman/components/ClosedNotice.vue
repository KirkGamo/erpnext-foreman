<template>
	<div class="fm-composer fm-closed">
		<p>{{ message }}</p>
		<button ref="button" type="button" class="fm-btn fm-btn--solid" @click="$emit('new')">
			{{ __("Start a new conversation") }}
		</button>
	</div>
</template>

<script>
export default {
	name: "ClosedNotice",
	props: { message: { type: String, required: true } },
	emits: ["new"],
	methods: {
		focus() {
			this.$refs.button.focus();
		},
	},
};
</script>
