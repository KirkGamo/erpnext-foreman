<template>
	<div class="fm-turn">
		<div class="fm-user">
			<span class="fm-user__who">{{ __("You") }}</span>{{ turn.user_text }}
		</div>
		<ActivityLine
			v-if="turn.activity.length || waiting"
			:entries="turn.activity"
			:waiting="waiting"
			:quiet="quiet"
			:id_prefix="id_prefix"
		/>
		<AnswerText
			v-if="turn.text || turn.status === 'completed'"
			:turn="turn"
			:streaming="open"
			:id_prefix="id_prefix"
		/>
		<TurnNotice
			v-if="turn.error"
			:error="turn.error"
			:busy="busy"
			:latest="latest"
			@retry="$emit('retry', turn)"
			@resend="$emit('resend', turn)"
		/>
	</div>
</template>

<script>
import { is_open_turn, is_quiet } from "../turns.js";
import ActivityLine from "./ActivityLine.vue";
import AnswerText from "./Answer.vue";
import TurnNotice from "./TurnNotice.vue";

export default {
	name: "ConversationTurn",
	components: { ActivityLine, AnswerText, TurnNotice },
	props: {
		turn: { type: Object, required: true },
		now: { type: Number, required: true },
		busy: { type: Boolean, default: false },
		latest: { type: Boolean, default: false },
	},
	emits: ["retry", "resend"],
	computed: {
		open() {
			return is_open_turn(this.turn);
		},
		// Running with no answer yet: the activity line says what is happening.
		waiting() {
			return this.open && !this.turn.text;
		},
		quiet() {
			return is_quiet(this.turn, this.now);
		},
		id_prefix() {
			return `fm-${String(this.turn.key || "turn").replace(/[^\w-]/g, "")}`;
		},
	},
};
</script>
