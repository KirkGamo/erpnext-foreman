<template>
	<form class="fm-composer" @submit.prevent="submit">
		<div class="fm-composer__box">
			<label class="sr-only" for="fm-input">{{ __("Message Foreman") }}</label>
			<textarea
				id="fm-input"
				ref="input"
				v-model="draft"
				rows="1"
				:placeholder="__('Ask about stock, jobs, orders…')"
				:aria-describedby="error ? 'fm-hint fm-composer-error' : 'fm-hint'"
				:aria-invalid="error ? 'true' : null"
				:disabled="disabled"
				@input="autosize"
				@keydown="on_key"
			></textarea>
			<!-- One button that becomes Stop while a reply runs, so focus stays on it. -->
			<button
				:type="busy ? 'button' : 'submit'"
				class="fm-send"
				:class="{ 'fm-stop': busy }"
				:aria-label="busy ? null : __('Send')"
				:disabled="disabled && !busy"
				@click="busy && $emit('stop')"
			>
				<template v-if="busy"><Icon name="stop" />{{ __("Stop") }}</template>
				<Icon v-else name="arrow-up" />
			</button>
		</div>
		<p v-if="error" id="fm-composer-error" class="fm-composer__error">
			<Icon name="alert" /><span>{{ error }}</span>
		</p>
		<p id="fm-hint" class="sr-only">
			{{ __("Enter to send, Shift+Enter for a new line, Up to recall the last message") }}
		</p>
	</form>
</template>

<script>
import { nextTick } from "vue";
import Icon from "./Icon.vue";
import { get_draft, set_draft } from "../drafts.js";

// Six lines of the composer's 20px line height.
const MAX_HEIGHT = 120;

export default {
	name: "MessageComposer",
	components: { Icon },
	props: {
		busy: { type: Boolean, default: false },
		error: { type: String, default: null },
		last_prompt: { type: String, default: "" },
		// Text handed back by the store, for example a message that was too long.
		restore: { type: String, default: null },
		// Foreman is not set up: nothing can be sent.
		disabled: { type: Boolean, default: false },
		// The store's unsent text per conversation (drafts.js), shared by the drawer and the full
		// page, and the conversation this composer writes to.
		drafts: { type: Object, default: null },
		session: { type: String, default: null },
	},
	emits: ["send", "stop", "restored"],
	data() {
		return { draft: this.drafts ? get_draft(this.drafts, this.session) : "" };
	},
	watch: {
		draft(text) {
			if (this.drafts) set_draft(this.drafts, this.session, text);
		},
		// Each conversation shows its own draft (the store carries a new conversation's to its id).
		session(to) {
			if (!this.drafts) return;
			this.draft = get_draft(this.drafts, to);
			nextTick(() => this.autosize());
		},
		restore: {
			immediate: true,
			handler(text) {
				if (text === null) return;
				// Something typed since is not overwritten.
				if (!this.draft.trim()) this.draft = text;
				this.$emit("restored");
				nextTick(() => this.autosize());
			},
		},
	},
	mounted() {
		// A draft carried over from the other surface.
		if (this.draft) this.autosize();
	},
	methods: {
		focus() {
			this.$refs.input.focus();
		},
		autosize() {
			const input = this.$refs.input;
			if (!input) return;
			input.style.height = "auto";
			input.style.height = Math.min(input.scrollHeight, MAX_HEIGHT) + "px";
		},
		on_key(event) {
			if (event.isComposing) return;
			if (event.key === "Enter" && !event.shiftKey) {
				event.preventDefault();
				this.submit();
			} else if (event.key === "ArrowUp" && !this.draft && this.last_prompt) {
				event.preventDefault();
				this.draft = this.last_prompt;
				nextTick(() => this.autosize());
			}
		},
		submit() {
			// One turn at a time: the typed text stays until the running turn ends.
			if (this.busy || this.disabled || !this.draft.trim()) return;
			this.$emit("send", this.draft);
			this.draft = "";
			nextTick(() => this.autosize());
		},
	},
};
</script>
