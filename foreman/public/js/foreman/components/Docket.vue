<template>
	<p v-if="decided_away" class="fm-quiet">
		<Icon name="minus-circle" /><span>{{ outcome }}</span>
	</p>
	<section v-else class="fm-docket" :class="{ 'is-signed': signed }" :aria-labelledby="title_id">
		<header class="fm-docket__head">
			<h3 :id="title_id" ref="title" class="fm-docket__title" tabindex="-1">
				{{ action.title }}
			</h3>
			<span class="fm-tag fm-num" :class="{ 'is-swapping': swapping }">{{ tag }}</span>
		</header>
		<div class="fm-fold fm-fold--body">
			<div>
				<div class="fm-docket__body">
					<dl v-if="view.fields.length" class="fm-fields">
						<template v-for="(field, index) in view.fields" :key="index">
							<dt>{{ field.label }}</dt>
							<dd :class="{ 'fm-num': field.view.number }">
								<a v-if="field.view.route" :href="field.view.route">{{
									field.view.text
								}}</a>
								<template v-else>{{ field.view.text }}</template>
								<small v-if="field.was" class="fm-was">{{ field.was }}</small>
							</dd>
						</template>
					</dl>
					<table v-if="view.rows.length" class="fm-lines" :aria-label="__('Items')">
						<thead>
							<tr>
								<th v-for="column in view.columns" :key="column.key" scope="col">
									{{ column.label }}
								</th>
							</tr>
						</thead>
						<tbody>
							<tr
								v-for="(row, index) in view.rows"
								:key="index"
								:class="view.marks[index] && `is-${view.marks[index].kind}`"
							>
								<td
									v-for="(cell, at) in row"
									:key="at"
									:class="{ 'fm-num': cell.number }"
								>
									<small
										v-if="at === 0 && view.marks[index]"
										class="fm-lines__mark"
										>{{ view.marks[index].word }}</small><span
										class="fm-lines__value"
										>{{ cell.text }}</span
									><small v-if="cell.was" class="fm-was fm-num">{{
										cell.was
									}}</small
									><small v-if="cell.sub" class="fm-num">{{ cell.sub }}</small
									><small v-if="cell.place" class="fm-lines__place">{{
										cell.place
									}}</small>
								</td>
							</tr>
						</tbody>
					</table>
					<p v-if="view.unchanged" class="fm-docket__source">{{ view.unchanged }}</p>
					<table v-if="view.compare" class="fm-totals fm-totals--compare fm-num">
						<caption class="sr-only">
							{{
								__("Totals before and after")
							}}
						</caption>
						<thead>
							<tr>
								<th scope="col">
									<span class="sr-only">{{ __("Total") }}</span>
								</th>
								<th scope="col">{{ __("Before") }}</th>
								<th scope="col">{{ __("After") }}</th>
							</tr>
						</thead>
						<tbody>
							<tr
								v-for="(total, index) in view.totals"
								:key="index"
								:class="{ 'is-total': total.emphasis }"
							>
								<th scope="row">{{ total.label }}</th>
								<td>{{ total.before }}</td>
								<td>{{ total.text }}</td>
							</tr>
						</tbody>
					</table>
					<dl v-else-if="view.totals.length" class="fm-totals fm-num">
						<template v-for="(total, index) in view.totals" :key="index">
							<dt :class="{ 'is-total': total.emphasis }">{{ total.label }}</dt>
							<dd :class="{ 'is-total': total.emphasis }">{{ total.text }}</dd>
						</template>
					</dl>
					<p v-if="view.totals.length" class="fm-docket__source">
						{{ __("Totals calculated by ERPNext.") }}
					</p>
					<p v-else class="fm-docket__source">
						{{ __("Checked by ERPNext. Nothing is saved until you sign it off.") }}
					</p>
					<div v-if="view.assumptions.length" class="fm-assumed">
						<p :id="`${title_id}-assumed`" class="fm-assumed__label">
							{{ __("Assumed") }}
						</p>
						<ul :aria-labelledby="`${title_id}-assumed`">
							<li v-for="(line, index) in view.assumptions" :key="index">
								{{ line }}
							</li>
						</ul>
					</div>
				</div>
				<template v-if="status !== 'executed'">
					<div class="fm-tear" aria-hidden="true"></div>
					<div class="fm-docket__actions">
						<template v-if="status === 'pending'">
							<p v-if="action.notice" class="fm-docket__notice">
								<Icon name="info" /><span>{{ action.notice }}</span>
							</p>
							<p
								v-for="(note, index) in view.notes"
								:key="`n${index}`"
								class="fm-docket__notice"
							>
								<Icon name="info" /><span>{{ note }}</span>
							</p>
							<p
								v-for="(warning, index) in view.warnings"
								:key="`w${index}`"
								class="fm-docket__notice is-warning"
							>
								<Icon name="alert" /><span>{{ warning }}</span>
							</p>
							<div v-if="error" class="fm-notice" data-tone="red">
								<Icon name="alert" />
								<p>{{ error }}</p>
							</div>
							<div class="fm-docket__buttons">
								<button
									type="button"
									class="fm-btn fm-btn--solid"
									:aria-disabled="request ? 'true' : 'false'"
									@click="decide('confirm')"
								>
									{{ labels.primary }}
								</button>
								<button
									type="button"
									class="fm-btn fm-btn--outline"
									:aria-label="labels.change"
									@click="$emit('change')"
								>
									{{ __("Change") }}
								</button>
							</div>
							<div class="fm-docket__foot">
								<button
									type="button"
									class="fm-textlink"
									:aria-label="labels.discard"
									:aria-disabled="request ? 'true' : 'false'"
									@click="decide('discard')"
								>
									{{ __("Discard") }}
								</button>
								<span v-if="expires" class="fm-docket__expiry fm-num">{{
									__("Expires {0}", [expires])
								}}</span>
							</div>
						</template>
						<template v-else-if="status === 'failed'">
							<div class="fm-notice" data-tone="red">
								<Icon name="alert" />
								<p>{{ action.message || labels.nothing }}</p>
							</div>
							<div class="fm-docket__buttons">
								<button
									type="button"
									class="fm-btn fm-btn--outline"
									:aria-label="labels.change"
									@click="$emit('change')"
								>
									{{ __("Change") }}
								</button>
							</div>
						</template>
						<p v-else-if="status === 'expired'" class="fm-docket__notice">
							<Icon name="clock" /><span>{{
								__("This proposal expired. Ask again to get a fresh one.")
							}}</span>
						</p>
						<p v-else-if="status === 'superseded'" class="fm-docket__notice">
							<Icon name="info" /><span>{{
								__("Replaced by a newer proposal.")
							}}</span>
						</p>
					</div>
				</template>
			</div>
		</div>
		<div class="fm-fold fm-fold--receipt">
			<div>
				<div v-if="status === 'executed'" class="fm-receipt">
					<p ref="receipt" class="fm-receipt__title" tabindex="-1">
						<Icon name="check" />{{ labels.receipt }}
					</p>
					<div class="fm-receipt__row">
						<DocChip v-if="chip" :chip="chip" />
						<span v-else-if="action.doc_gone" class="fm-receipt__meta">{{
							__("This draft no longer exists.")
						}}</span>
						<span v-if="decided" class="fm-receipt__meta fm-num">{{ decided }}</span>
					</div>
					<div v-if="error" class="fm-notice" data-tone="red">
						<Icon name="alert" />
						<p>{{ error }}</p>
					</div>
					<div v-if="action.can_discard_draft && !action.doc_gone">
						<button
							type="button"
							class="fm-textlink"
							:aria-label="labels.undo_label"
							:aria-disabled="request ? 'true' : 'false'"
							@click="decide('discard_draft')"
						>
							{{ labels.undo }}
						</button>
					</div>
				</div>
			</div>
		</div>
	</section>
</template>

<script>
import { nextTick } from "vue";
import { action_outcome_text, action_view_status } from "../turns.js";
import {
	docket_labels,
	docket_tag,
	docket_view,
	expiry_time,
	local_datetime,
	readable_date,
	receipt_chip,
} from "../docket.js";
import { pill_colour } from "../routes.js";
import DocChip from "./DocChip.vue";
import Icon from "./Icon.vue";

// The sign-off fold (PLAN 8a, Motion): the tag fades out and back with the document number.
const SWAP_MS = 90;
const FOLD_MS = 200;

let docket_count = 0;

function reduced_motion() {
	return Boolean(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
}

function format_money(value, currency) {
	if (value === null || value === undefined || value === "") return "";
	if (typeof window.format_currency === "function")
		return window.format_currency(value, currency);
	try {
		return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(value);
	} catch {
		return String(value);
	}
}

function format_qty(value) {
	const number = Number(value);
	if (!Number.isFinite(number)) return "";
	const decimals = Number.isInteger(number) ? 0 : null;
	if (typeof window.format_number === "function")
		return window.format_number(number, null, decimals);
	return number.toLocaleString();
}

// The user's ERPNext time zone, which decision and expiry times are shown in.
function user_time_zone() {
	const zones = (window.frappe && frappe.boot && frappe.boot.time_zone) || {};
	return zones.user || zones.system || null;
}

export default {
	name: "ProposalDocket",
	components: { DocChip, Icon },
	props: {
		action: { type: Object, required: true },
		// The decision on its way to the server, and a refusal to show.
		request: { type: String, default: null },
		error: { type: String, default: null },
		clock_offset: { type: Number, default: 0 },
	},
	emits: ["decide", "change", "settled"],
	data() {
		docket_count += 1;
		return {
			title_id: `fm-docket-${docket_count}`,
			now: Date.now(),
			swapping: false,
			shown_tag: null,
		};
	},
	computed: {
		status() {
			return action_view_status({ clock_offset: this.clock_offset }, this.action, this.now);
		},
		signed() {
			return this.status === "executed";
		},
		decided_away() {
			return this.status === "discarded" || this.status === "draft_discarded";
		},
		outcome() {
			return action_outcome_text(this.action);
		},
		tag() {
			return this.shown_tag === null ? docket_tag(this.status, this.action) : this.shown_tag;
		},
		labels() {
			return docket_labels(this.action);
		},
		view() {
			return docket_view(this.action, {
				money: (value) => format_money(value, this.action.currency),
				number: format_qty,
				date: readable_date,
			});
		},
		chip() {
			return receipt_chip(this.action, pill_colour);
		},
		expires() {
			return expiry_time(this.action.expires_at, user_time_zone());
		},
		decided() {
			const local = local_datetime(this.action.decided_at, user_time_zone());
			if (!local) return "";
			const desk = window.frappe && frappe.datetime;
			return desk && typeof desk.str_to_user === "function"
				? desk.str_to_user(local)
				: local;
		},
	},
	watch: {
		"action.expires_at"() {
			this.schedule_expiry();
		},
		status(next, previous) {
			if (next === "executed" && previous === "pending") this.fold();
		},
		// A refused or failed decision can take away the button that had focus: keep focus on the
		// docket, at its title or its receipt.
		request(now, before) {
			if (!before || now || this.signed_here()) return;
			nextTick(() => {
				if (!this.$el || this.$el.contains(document.activeElement)) return;
				if (this.decided_away) return;
				const target = this.signed ? this.$refs.receipt : this.$refs.title;
				if (target) target.focus();
			});
		},
	},
	mounted() {
		this.schedule_expiry();
	},
	beforeUnmount() {
		clearTimeout(this.expiry_timer);
		clearTimeout(this.swap_timer);
		clearTimeout(this.fold_timer);
	},
	methods: {
		// Expiry is not pushed: the docket turns itself to expired when its time comes.
		schedule_expiry() {
			clearTimeout(this.expiry_timer);
			if (this.action.status !== "pending" || !this.action.expires_at) return;
			const left = Date.parse(this.action.expires_at) - (Date.now() + this.clock_offset);
			if (!Number.isFinite(left)) return;
			// Timers cap at about 24 days; a proposal lasts minutes.
			this.expiry_timer = setTimeout(
				() => {
					this.now = Date.now();
				},
				Math.max(0, Math.min(left + 50, 2 ** 30))
			);
		},
		// The sign-off fold moves focus itself.
		signed_here() {
			return this.signing && this.status === "executed";
		},
		decide(kind) {
			if (this.request) return;
			this.signing = kind === "confirm";
			this.$emit("decide", { id: this.action.id, kind });
		},
		// The tag swaps to the document number and the docket folds into its receipt; focus follows
		// to the receipt when this panel signed it off.
		fold() {
			const focus = this.signing;
			this.signing = false;
			const finish = () => {
				if (focus && this.$refs.receipt) this.$refs.receipt.focus();
				this.$emit("settled");
			};
			if (reduced_motion()) {
				nextTick(finish);
				return;
			}
			this.shown_tag = docket_tag("pending", this.action);
			this.swapping = true;
			this.swap_timer = setTimeout(() => {
				this.shown_tag = null;
				this.swapping = false;
			}, SWAP_MS);
			this.fold_timer = setTimeout(finish, FOLD_MS);
		},
	},
};
</script>
