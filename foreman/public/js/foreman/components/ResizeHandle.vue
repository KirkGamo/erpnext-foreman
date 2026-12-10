<template>
	<!-- A window splitter (WAI-ARIA): its value is the drawer's width. Arrow keys move it (Shift
	     for bigger steps), Home and End go to the narrowest and widest, Enter or a double-click
	     goes back to the default. -->
	<div
		ref="handle"
		class="fm-resize"
		:class="{ 'is-dragging': dragging }"
		role="separator"
		aria-orientation="vertical"
		aria-controls="fm-drawer"
		:aria-label="__('Resize Foreman')"
		:aria-valuemin="min"
		:aria-valuemax="max"
		:aria-valuenow="width"
		:aria-valuetext="__('{0} pixels wide', [width])"
		:title="__('Drag to resize. Double-click for the default width.')"
		tabindex="0"
		@keydown="on_key"
		@pointerdown="start"
		@dblclick="$emit('reset')"
	></div>
</template>

<script>
import { MAX_WIDTH, MIN_WIDTH, width_for_key, width_from_pointer } from "../layout.js";

export default {
	name: "ResizeHandle",
	props: {
		width: { type: Number, required: true },
	},
	emits: ["resize", "reset", "dragging"],
	data() {
		return { min: MIN_WIDTH, max: MAX_WIDTH, dragging: false };
	},
	beforeUnmount() {
		this.stop();
	},
	methods: {
		on_key(event) {
			const next = width_for_key(event.key, this.width, { shift: event.shiftKey });
			if (next === null) return;
			event.preventDefault();
			if (next === "reset") this.$emit("reset");
			else this.$emit("resize", next);
		},
		start(event) {
			if (event.button !== 0) return;
			event.preventDefault();
			this.$refs.handle.focus();
			this.$refs.handle.setPointerCapture(event.pointerId);
			this.pointer = event.pointerId;
			this.dragging = true;
			this.$emit("dragging", true);
			this.on_move = (move) => {
				if (move.pointerId !== this.pointer) return;
				this.latest = width_from_pointer(window.innerWidth, move.clientX);
				this.$emit("resize", this.latest, false);
			};
			this.on_up = (up) => {
				if (up.pointerId !== this.pointer) return;
				// Remembered once, when the drag ends.
				if (this.latest) this.$emit("resize", this.latest, true);
				this.stop();
			};
			this.$refs.handle.addEventListener("pointermove", this.on_move);
			this.$refs.handle.addEventListener("pointerup", this.on_up);
			this.$refs.handle.addEventListener("pointercancel", this.on_up);
		},
		stop() {
			if (!this.dragging) return;
			this.$refs.handle.removeEventListener("pointermove", this.on_move);
			this.$refs.handle.removeEventListener("pointerup", this.on_up);
			this.$refs.handle.removeEventListener("pointercancel", this.on_up);
			this.dragging = false;
			this.latest = null;
			this.$emit("dragging", false);
		},
	},
};
</script>
