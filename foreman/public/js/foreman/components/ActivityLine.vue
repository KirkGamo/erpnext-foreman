<template>
	<div v-if="working || line" class="fm-activity">
		<!-- While Foreman works: what it is doing now, in one line that updates in place. -->
		<span v-if="working" class="fm-activity__line">
			<Icon name="spin" class="fm-activity__spin" />
			<span>{{ working_label }}</span>
			<span v-if="quiet" class="fm-activity__wait">{{ __("Still working") }}</span>
		</span>

		<template v-else>
			<button
				v-if="line.expandable"
				type="button"
				class="fm-activity__line"
				:class="{ 'is-error': line.error }"
				:aria-expanded="expanded ? 'true' : 'false'"
				:aria-controls="trace_id"
				@click="toggle"
			>
				<Icon v-if="line.error" name="alert" />
				<Icon name="chevron" class="fm-activity__chevron" />
				<span>{{ line.label }}</span>
			</button>
			<span v-else class="fm-activity__line" :class="{ 'is-error': line.error }">
				<Icon v-if="line.error" name="alert" />
				<span>{{ line.label }}</span>
			</span>

			<div
				v-if="line.expandable"
				:id="trace_id"
				class="fm-trace"
				:class="{ 'is-open': unfolded }"
			>
				<div class="fm-trace__inner" :hidden="!shown">
					<ol :aria-label="__('What Foreman read')">
						<li v-for="entry in entries_shown" :key="entry.call_id">
							<!-- One entry: the line above already says what it did. -->
							<h3
								v-if="entries_shown.length > 1"
								:class="{ 'is-error': entry.error }"
							>
								<Icon v-if="entry.error" name="alert" />{{ entry.summary }}
							</h3>
							<dl v-if="entry.record_type || entry.filters.length || entry.rows">
								<template v-if="entry.record_type">
									<dt>{{ __("Record type") }}</dt>
									<dd>{{ __(entry.record_type) }}</dd>
								</template>
								<template v-if="entry.filters.length">
									<dt>{{ __("Filters") }}</dt>
									<dd>
										<ul>
											<li
												v-for="(filter, index) in entry.filters"
												:key="index"
											>
												{{ filter }}
											</li>
										</ul>
									</dd>
								</template>
								<template v-if="entry.rows">
									<dt>{{ __("Rows") }}</dt>
									<dd class="fm-num">{{ entry.rows }}</dd>
								</template>
							</dl>
							<a v-if="entry.route" class="fm-link" :href="entry.route">
								<Icon name="list" />{{ __("Open in list view") }}
							</a>
						</li>
					</ol>
				</div>
			</div>
		</template>
	</div>
</template>

<script>
import { collapsed_line, trace_entries } from "../activity.js";
import Icon from "./Icon.vue";

// Matches the trace's open and close transition in the stylesheet.
const TRACE_MS = 170;

function format_count(value) {
	return typeof format_number === "function" ? format_number(value, null, 0) : String(value);
}

export default {
	name: "ActivityLine",
	components: { Icon },
	props: {
		entries: { type: Array, required: true },
		// The turn is still running and has not started its answer.
		waiting: { type: Boolean, default: false },
		quiet: { type: Boolean, default: false },
		id_prefix: { type: String, required: true },
	},
	data() {
		return { expanded: false, shown: false, unfolded: false };
	},
	computed: {
		line() {
			return collapsed_line(this.entries);
		},
		working() {
			return this.waiting || Boolean(this.line && this.line.running);
		},
		working_label() {
			if (this.line) return this.line.label;
			return __("Working on your question");
		},
		entries_shown() {
			return trace_entries(this.entries, format_count);
		},
		trace_id() {
			return `${this.id_prefix}-trace`;
		},
	},
	methods: {
		toggle() {
			this.expanded = !this.expanded;
			clearTimeout(this.hide_timer);
			if (this.expanded) {
				this.shown = true;
				// Unfold once the trace is laid out, so its height has something to grow from.
				this.$nextTick(() => {
					void this.$el.offsetHeight;
					this.unfolded = this.expanded;
				});
				return;
			}
			this.unfolded = false;
			// Keep the trace in the page until it has folded away, then take it out of reach.
			const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
			const hide = () => {
				if (!this.expanded) this.shown = false;
			};
			if (reduced) hide();
			else this.hide_timer = setTimeout(hide, TRACE_MS);
		},
	},
};
</script>
