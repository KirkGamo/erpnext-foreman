<template>
	<a class="fm-doc fm-num" :href="chip.route" :aria-label="label" :title="chip.title || null">
		{{ chip.name }}
		<span v-if="chip.status" class="fm-pill" :data-color="chip.colour">{{ chip.status }}</span>
	</a>
</template>

<script>
export default {
	name: "DocChip",
	props: { chip: { type: Object, required: true } },
	computed: {
		label() {
			const name = `${__(this.chip.doctype)} ${this.chip.name}`;
			return this.chip.status ? `${name}, ${this.chip.status}` : name;
		},
	},
};
</script>
