<template>
	<div class="fm-body">
		<!-- A log that does not announce: streamed text is never read out word by word. Finished
		     answers and failures are announced once through the panel's status region. -->
		<div
			ref="log"
			class="fm-log"
			role="log"
			aria-live="off"
			:aria-label="__('Conversation')"
			tabindex="-1"
			@scroll="on_scroll"
		>
			<div ref="thread" class="fm-thread">
				<EmptyState
					v-if="!turns.length"
					:prompts="prompts"
					:configured="configured"
					@prompt="(text) => $emit('prompt', text)"
				/>
				<ConversationTurn
					v-for="(turn, index) in turns"
					:key="turn.key"
					:turn="turn"
					:now="now"
					:busy="busy"
					:latest="index === turns.length - 1"
					:requests="requests"
					:errors="errors"
					:clock_offset="clock_offset"
					@retry="(t) => $emit('retry', t)"
					@resend="(t) => $emit('resend', t)"
					@decide="(decision) => $emit('decide', decision)"
					@change="$emit('change')"
				/>
			</div>
		</div>
		<div v-if="!pinned" class="fm-jump-row">
			<button type="button" class="fm-jump" @click="jump">
				<Icon name="arrow-down" />{{ __("Jump to latest") }}
			</button>
		</div>
	</div>
</template>

<script>
import ConversationTurn from "./Turn.vue";
import EmptyState from "./EmptyState.vue";
import Icon from "./Icon.vue";

// Closer to the bottom than this counts as being at the bottom.
const PIN_SLACK = 40;

export default {
	name: "MessageList",
	components: { ConversationTurn, EmptyState, Icon },
	props: {
		turns: { type: Array, required: true },
		prompts: { type: Array, default: () => [] },
		configured: { type: Boolean, default: true },
		now: { type: Number, required: true },
		busy: { type: Boolean, default: false },
		requests: { type: Object, default: () => ({}) },
		errors: { type: Object, default: () => ({}) },
		clock_offset: { type: Number, default: 0 },
	},
	emits: ["prompt", "retry", "resend", "jumped", "decide", "change"],
	data() {
		return { pinned: true };
	},
	mounted() {
		// Follow the conversation as it grows, unless the reader has scrolled up to read.
		this.observer = new ResizeObserver(() => {
			if (this.pinned) this.to_bottom();
			else this.pinned = this.measure();
		});
		this.observer.observe(this.$refs.thread);
		this.observer.observe(this.$refs.log);
	},
	beforeUnmount() {
		this.observer.disconnect();
	},
	methods: {
		measure() {
			const log = this.$refs.log;
			return log.scrollHeight - log.scrollTop - log.clientHeight < PIN_SLACK;
		},
		on_scroll() {
			this.pinned = this.measure();
		},
		to_bottom() {
			const log = this.$refs.log;
			log.scrollTop = log.scrollHeight;
			this.pinned = true;
		},
		jump() {
			this.to_bottom();
			this.$emit("jumped");
		},
	},
};
</script>
