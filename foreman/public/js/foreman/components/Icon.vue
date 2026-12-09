<template>
	<!-- The markup comes from icons.js, a fixed set of strings in this app. -->
	<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" v-html="markup"></svg>
</template>

<script>
import { ICONS } from "../icons.js";

export default {
	name: "FmIcon",
	props: { name: { type: String, required: true } },
	computed: {
		markup() {
			return ICONS[this.name] || "";
		},
	},
};
</script>
