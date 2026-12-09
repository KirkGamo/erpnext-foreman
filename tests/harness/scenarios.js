// Recorded conversations for the harness, one per state of the prototype that the chat panel
// covers, with the timing a slow free-tier model shows (first words 5 to 25 seconds after
// sending). Events follow docs/contracts.md section 4; get_session payloads follow section 5.2.

(function () {
	"use strict";

	const params = new URLSearchParams(location.hash.slice(1));
	const SESSION = "ses_0123456789abcdef";
	const USER = "hana@tasmanridge.example";
	const PAGE = {
		view: "form",
		doctype: "Project",
		docname: "PROJ-0003",
		route: "/desk/project/PROJ-0003",
	};

	// -----------------------------------------------------------------------------------------
	// Event scripts: [delay before it, event]. `client_ref` is the one the panel generated.

	function script(turn, client_ref, steps, first_seq = 1) {
		let seq = first_seq - 1;
		const out = [];
		const env = (type, fields) => ({
			v: 1,
			session: SESSION,
			turn,
			seq: ++seq,
			type,
			...fields,
		});
		for (const step of steps) {
			const [kind, wait] = step;
			switch (kind) {
				case "started":
					out.push([
						wait,
						env("turn_started", {
							client_ref,
							user_text: step[2] || "",
							page: PAGE,
							started_at: new Date().toISOString(),
							server_now: new Date().toISOString(),
						}),
					]);
					break;
				case "run":
					out.push([
						wait,
						env("activity", { call_id: step[2], state: "running", label: step[3] }),
					]);
					break;
				case "done":
				case "error":
					out.push([
						wait,
						env("activity", {
							call_id: step[2],
							state: kind,
							label: step[3],
							summary: step[4],
							trace: step[5] || null,
							refs: step[6] || [],
						}),
					]);
					break;
				case "text": {
					// The worker coalesces tokens into a few deltas.
					const text = step[2];
					const pieces = step[3] || 1;
					const size = Math.ceil(text.length / pieces);
					for (let i = 0; i < text.length; i += size) {
						out.push([
							i ? step[4] || 250 : wait,
							env("text_delta", { text: text.slice(i, i + size) }),
						]);
					}
					break;
				}
				case "reset":
					out.push([wait, env("text_reset", { text: step[2] })]);
					break;
				case "action":
					out.push([
						wait,
						env("action_proposed", { action: { id: "act_7f3a", status: "pending" } }),
					]);
					break;
				case "completed":
					out.push([
						wait,
						env("turn_completed", {
							text: step[2],
							refs: step[3] || [],
							usage: {
								input_tokens: 5200,
								output_tokens: 310,
								cache_read_tokens: 0,
								cache_write_tokens: 0,
							},
							ended_at: new Date().toISOString(),
						}),
					]);
					break;
				case "failed":
					out.push([
						wait,
						env("turn_failed", {
							code: step[2],
							message: step[3],
							retryable: step[4],
							text: step[5] || "",
							ended_at: new Date().toISOString(),
						}),
					]);
					break;
			}
		}
		return out;
	}

	// -----------------------------------------------------------------------------------------
	// Content, from the approved prototype

	const PO_38 = {
		doctype: "Purchase Order",
		name: "PUR-ORD-2026-00038",
		title: "Steel & Tube NZ",
		status: "To Receive and Bill",
		indicator: "orange",
	};
	const WO_17 = {
		doctype: "Work Order",
		name: "MFG-WO-2026-00017",
		title: "PF-18 portal frame",
		status: "Not Started",
		indicator: "red",
	};
	const BOM = {
		doctype: "BOM",
		name: "BOM-PF-18-001",
		title: "PF-18 portal frame",
		status: "Default",
		indicator: "green",
	};

	const Q_BUILD = "Can we build 20 PF-18 portal frames this week? What are we short of?";
	const BUILD_TEXT =
		"Not this week. You're short of 7 of the 14 materials.\n\n" +
		"The 310UB40 on PUR-ORD-2026-00038 arrives Friday but only covers part of the gap. Nothing else on this list is on order.\n\n" +
		"Short for 20 PF-18 portal frames:\n\n" +
		"| Item | Unit | Need | Have | Short |\n" +
		"|---|---|---|---|---|\n" +
		"| 310UB40 universal beam | m | 480 | 312 | **168** |\n" +
		"| 250PFC channel | m | 216 | 90 | **126** |\n" +
		"| Z200 purlin, 1.5 mm | m | 1,200 | 840 | **360** |\n" +
		"| Base plate, 20 mm | ea | 40 | 12 | **28** |\n" +
		"| Haunch plate, 16 mm | ea | 80 | 36 | **44** |\n" +
		"| M20 × 60 bolt, gr 8.8 | ea | 960 | 410 | **550** |\n" +
		"| Zinc-rich primer | L | 60 | 25 | **35** |\n";

	// The shape of a real answer from the free Gemini tier on the demo site.
	const STOCK_TEXT =
		"You have 90 m of 310UB40 on hand, across two warehouses.\n\n" +
		"Most of it is in the Raw Steel Yard; item code `STL-310UB40`.\n\n" +
		"| Warehouse | Actual Quantity (Metre) | Projected Quantity (Metre) | Valuation Rate (NZD) | Stock Value (NZD) |\n" +
		"|---|---|---|---|---|\n" +
		"| Raw Steel Yard - TRS | 78.0 | 78.0 | 147.46 | 11,501.88 |\n" +
		"| Workshop Floor - TRS | 12.0 | 12.0 | 147.46 | 1,769.52 |\n";

	const BOM_DONE = [
		"done",
		1800,
		"c1",
		"Reading the bill of materials for PF-18",
		"Read the bill of materials for PF-18",
		{
			doctype: "BOM",
			report: null,
			filters: ["Item is PF-18", "Is default"],
			row_count: 1,
			total_count: null,
			list_route: "/desk/bom?item=PF-18",
		},
		[BOM],
	];
	const STOCK_DONE = [
		"done",
		2600,
		"c2",
		"Checking stock for 14 items",
		"Checked stock for 14 items",
		{
			doctype: "Bin",
			report: null,
			filters: [
				"Item is one of 14 BOM items",
				"Warehouse is Raw Steel Yard or Consumables Store",
			],
			row_count: 26,
			total_count: 26,
			list_route: "/desk/bin?warehouse=Raw%20Steel%20Yard",
		},
		[],
	];
	const INCOMING_DONE = [
		"done",
		2100,
		"c3",
		"Looking for orders arriving this week",
		"Looked for orders arriving this week",
		{
			doctype: "Purchase Order",
			report: null,
			filters: [
				"Item is one of 7 short items",
				"Required by 07-12-2026 to 13-12-2026",
				"Not fully received",
			],
			row_count: 1,
			total_count: 1,
			list_route: "/desk/purchase-order?per_received=%5B%22%3C%22%2C100%5D",
		},
		[PO_38, WO_17],
	];

	function build_steps(text_pieces = 6, gap = 400) {
		return [
			["started", 300, Q_BUILD],
			["run", 4200, "c1", "Reading the bill of materials for PF-18"],
			BOM_DONE,
			["run", 300, "c2", "Checking stock for 14 items"],
			STOCK_DONE,
			["run", 300, "c3", "Looking for orders arriving this week"],
			INCOMING_DONE,
			["text", 7000, BUILD_TEXT, text_pieces, gap],
			["completed", 400, BUILD_TEXT, [PO_38, WO_17, BOM]],
		];
	}

	const PROMPTS = [
		{ text: "How is this project tracking against its budget?", kind: "page" },
		{ text: "Which tasks on this project are overdue?", kind: "page" },
		{ text: "Which items are below their reorder level?", kind: "role" },
		{ text: "Which purchase orders are still waiting to be received?", kind: "role" },
		{ text: "Who supplies M20 bolts and at what price?", kind: "role" },
	];

	function session_payload(turns, closed_reason = null) {
		return {
			ok: true,
			server_now: new Date().toISOString(),
			session: { session: SESSION, title: "Stock", status: "open", closed_reason },
			turns,
			actions: [],
		};
	}

	const STOCK_TURN = {
		turn: "turn_1111111111111111",
		status: "completed",
		started_at: "2026-12-10T01:10:00.000Z",
		ended_at: "2026-12-10T01:10:20.000Z",
		user_text: "How much 310UB40 do we have and where?",
		page: PAGE,
		activity: [
			{
				call_id: "s1",
				state: "done",
				label: "Checking stock for 310UB40",
				summary: "Checked stock for 310UB40",
				trace: {
					doctype: "Bin",
					report: null,
					filters: ["Item is 310UB40"],
					row_count: 2,
					total_count: 2,
					list_route: "/desk/bin?item_code=310UB40",
				},
				refs: [PO_38],
			},
		],
		text: "312 m of 310UB40 on hand, all in the Raw Steel Yard.\n\nAnother 120 m is due on Friday on PUR-ORD-2026-00038.",
		refs: [PO_38],
		error: null,
		last_seq: 7,
	};

	const BUILD_TURN = {
		turn: "turn_2222222222222222",
		status: "completed",
		started_at: "2026-12-10T01:12:00.000Z",
		ended_at: "2026-12-10T01:12:40.000Z",
		user_text: Q_BUILD,
		page: PAGE,
		activity: [BOM_DONE, STOCK_DONE, INCOMING_DONE].map((s) => ({
			call_id: s[2],
			state: "done",
			label: s[3],
			summary: s[4],
			trace: s[5],
			refs: s[6],
		})),
		text: BUILD_TEXT,
		refs: [PO_38, WO_17, BOM],
		error: null,
		last_seq: 15,
	};

	const RUNNING_TURN = {
		...BUILD_TURN,
		turn: "turn_3333333333333333",
		status: "running",
		ended_at: null,
		activity: BUILD_TURN.activity.slice(0, 1),
		text: "",
		refs: [],
		last_seq: 3,
	};

	// -----------------------------------------------------------------------------------------
	// Scenarios. `ask` is typed and sent on load; `send` answers send_message; `retry` answers
	// send_message with retry_of; `until` freezes the replay; `stored` remembers a session.

	const T = "turn_9999999999999999";
	const OK = { ok: true, session: SESSION, turn: T };
	const reject = (code, message) => ({ ok: false, error: { code, message } });

	const SCENARIOS = {
		empty: { label: "Empty, with starter prompts" },
		"drawer-closed": { label: "Drawer closed", closed: true },
		"not-configured": { label: "Not configured", configured: false },
		waiting: {
			label: "Waiting for the model (still working)",
			ask: Q_BUILD,
			send: { response: OK, steps: [["started", 300, Q_BUILD]] },
		},
		working: {
			label: "Working: activity running, text streaming",
			ask: Q_BUILD,
			send: {
				response: OK,
				steps: [
					["started", 300, Q_BUILD],
					["run", 3000, "c1", "Reading the bill of materials for PF-18"],
					BOM_DONE,
					[
						"text",
						2500,
						"PF-18 uses 14 components, most of them from the Raw Steel Yard. Next I'll compare them with what is in stock.\n\n",
						2,
					],
					["run", 600, "c2", "Checking stock for 14 items"],
				],
			},
		},
		answer: {
			label: "Answer with table, chips and list link",
			ask: Q_BUILD,
			send: { response: OK, steps: build_steps() },
		},
		"streaming-table": {
			label: "Streaming a table (held back until rows complete)",
			ask: Q_BUILD,
			send: { response: OK, steps: build_steps(40, 900).slice(0, -1) },
		},
		scrolled: {
			label: "Two answers, scrolled up (Jump to latest)",
			stored: true,
			get_session: [session_payload([STOCK_TURN, BUILD_TURN])],
			scroll_up: true,
		},
		stopped: {
			label: "Stopped by the user",
			ask: Q_BUILD,
			stop_at: 16500,
			send: { response: OK, steps: build_steps(30, 700).slice(0, -1) },
			on_stop:
				"Not this week. You're short of 7 of the 14 materials.\n\nThe 310UB40 on PUR-ORD-2026-00038 arrives Friday but only",
		},
		"error-permission": {
			label: "Tool error: no permission",
			ask: "Who owes us money more than 30 days overdue?",
			send: {
				response: OK,
				steps: [
					["started", 300],
					["run", 5000, "c1", "Checking overdue invoices"],
					[
						"error",
						700,
						"c1",
						"Checking overdue invoices",
						"Could not read sales invoices: no permission",
					],
					[
						"text",
						6000,
						"You don't have permission to read sales invoices. Ask an administrator for the Accounts User role.",
						2,
					],
					[
						"completed",
						300,
						"You don't have permission to read sales invoices. Ask an administrator for the Accounts User role.",
						[],
					],
				],
			},
		},
		"error-model": {
			label: "Model unreachable, with Try again",
			ask: "Which projects are over budget or running late?",
			send: {
				response: OK,
				steps: [
					["started", 300],
					[
						"failed",
						9000,
						"model_unreachable",
						"Foreman couldn't reach the model. Try again in a moment.",
						true,
					],
				],
			},
			retry: {
				response: { ok: true, session: SESSION, turn: "turn_8888888888888888" },
				turn: "turn_8888888888888888",
				steps: [
					["started", 300],
					["run", 3000, "c1", "Checking project budgets"],
					[
						"done",
						1500,
						"c1",
						"Checking project budgets",
						"Checked 6 projects",
						{
							doctype: "Project",
							report: null,
							filters: ["Status is Open"],
							row_count: 6,
							total_count: 6,
							list_route: "/desk/project?status=Open",
						},
						[],
					],
					[
						"text",
						5000,
						"Two projects need attention.\n\n- **Harbour Warehouse** is 4% over budget.\n- **Riverside Canopy** is 9 days late.",
						3,
					],
					[
						"completed",
						300,
						"Two projects need attention.\n\n- **Harbour Warehouse** is 4% over budget.\n- **Riverside Canopy** is 9 days late.",
						[],
					],
				],
			},
		},
		"rate-limited": {
			label: "Daily quota used up (no Try again)",
			ask: "Which projects are over budget or running late?",
			send: {
				response: OK,
				steps: [
					["started", 300],
					[
						"failed",
						2000,
						"rate_limited",
						"Today's free usage limit for the model is used up. It resets in about 9 hours; until then an administrator can choose another model in Foreman Settings.",
						false,
					],
				],
			},
		},
		"rate-limited-minute": {
			label: "Per-minute limit, with Try again",
			ask: "Which projects are over budget or running late?",
			send: {
				response: OK,
				steps: [
					["started", 300],
					[
						"failed",
						2000,
						"rate_limited",
						"The model's usage limit was reached. Try again in a minute.",
						true,
					],
				],
			},
		},
		stock: {
			label: "Real-shaped answer: units in headings, code in backticks",
			ask: "How much 310UB40 do we have and where?",
			send: {
				response: OK,
				steps: [
					["started", 1200, "How much 310UB40 do we have and where?"],
					["run", 600, "c1", "Checking stock for 310UB40"],
					[
						"done",
						900,
						"c1",
						"Checking stock for 310UB40",
						"Checked stock for 310UB40 in 2 warehouses",
						{
							doctype: "Bin",
							report: null,
							filters: ["Item is 310UB40"],
							row_count: 2,
							total_count: 2,
							list_route: "/desk/bin?item_code=310UB40",
						},
						[],
					],
					["text", 9000, STOCK_TEXT, 4, 500],
					["completed", 300, STOCK_TEXT, []],
				],
			},
		},
		"hostile-text": {
			label: "Raw HTML in labels, summaries, titles and answer",
			ask: "Show me <b>everything</b>",
			send: {
				response: OK,
				steps: [
					["started", 300],
					["run", 1000, "c1", 'Checking stock for <img src=x onerror="alert(1)">'],
					[
						"done",
						900,
						"c1",
						"x",
						'Checked <img src=x onerror="alert(2)"> items',
						{
							doctype: "<script>alert(3)</script>",
							report: null,
							filters: ['Item is <img src=x onerror="alert(4)">'],
							row_count: 1,
							total_count: 1,
							list_route: "javascript:alert(5)",
						},
						[
							{
								doctype: "Item",
								name: "ITEM-<b>1",
								title: '<img src=x onerror="alert(6)">',
								status: "<i>Open</i>",
								indicator: "orange",
							},
						],
					],
					[
						"text",
						2000,
						"Here: <script>alert(7)</script> and ITEM-<b>1 and [link](javascript:alert(8)) ![img](https://example.com/x.png)",
						2,
					],
					[
						"completed",
						300,
						"Here: <script>alert(7)</script> and ITEM-<b>1 and [link](javascript:alert(8)) ![img](https://example.com/x.png)",
						[
							{
								doctype: "Item",
								name: "ITEM-<b>1",
								title: '<img src=x onerror="alert(6)">',
								status: "<i>Open</i>",
								indicator: "orange",
							},
						],
					],
				],
			},
		},
		internal: {
			label: "Unexpected error, retryable",
			ask: "Which projects are over budget or running late?",
			send: {
				response: OK,
				steps: [
					["started", 300],
					["run", 3000, "c1", "Checking project budgets"],
					["reset", 4000, ""],
					[
						"failed",
						1500,
						"internal",
						"Foreman hit an unexpected error and stopped. Try again.",
						true,
					],
				],
			},
		},
		"hourly-limit": {
			label: "Rejected: hourly limit",
			ask: "Which items are below their reorder level?",
			send: {
				response: reject(
					"hourly_limit",
					"You've reached the limit of 30 messages an hour. Wait a little before sending more."
				),
			},
		},
		"too-long": {
			label: "Rejected: message too long",
			ask: "Check these items: " + "310UB40, 250PFC, Z200, ".repeat(190),
			send: {
				response: reject(
					"too_long",
					"That message is too long. Keep it to 4,000 characters or fewer."
				),
			},
		},
		"session-full": {
			label: "Session full (composer replaced)",
			stored: true,
			get_session: [session_payload([BUILD_TURN], "session_full")],
		},
		"session-closed": {
			label: "Rejected on send: session closed",
			stored: true,
			get_session: [session_payload([STOCK_TURN])],
			ask: "And the 250PFC?",
			send: {
				response: reject(
					"session_closed",
					"Foreman's settings have changed since this conversation began. Start a new one to continue."
				),
			},
		},
		recovery: {
			label: "Recovery: reload mid-turn, then a seq gap",
			stored: true,
			get_session: [
				session_payload([STOCK_TURN, RUNNING_TURN]),
				session_payload([
					STOCK_TURN,
					{ ...BUILD_TURN, turn: RUNNING_TURN.turn, last_seq: 15 },
				]),
			],
			// After the snapshot: seq 4 is a duplicate of what get_session held, then 6 skips 5.
			replay: script(
				RUNNING_TURN.turn,
				"",
				[
					["run", 3000, "c2", "Checking stock for 14 items"],
					STOCK_DONE,
					["run", 300, "c3", "Looking for orders arriving this week"],
				],
				3
			).concat(script(RUNNING_TURN.turn, "", [["text", 2000, "Not this week.", 1]], 7)),
		},
		"action-ignored": {
			label: "An action_proposed event is ignored",
			ask: "Order 2,000 M20 bolts from our usual supplier at the last price",
			send: {
				response: OK,
				steps: [
					["started", 300],
					[
						"text",
						6000,
						"Pacific Fasteners Ltd at **$0.84** each, the price on their last order.",
						2,
					],
					["action", 300],
					[
						"completed",
						300,
						"Pacific Fasteners Ltd at **$0.84** each, the price on their last order.",
						[],
					],
				],
			},
		},
	};

	// -----------------------------------------------------------------------------------------
	// Runner

	const name = SCENARIOS[params.get("scenario")] ? params.get("scenario") : "answer";
	const sc = SCENARIOS[name];
	H.scenario = name;
	H.SCENARIOS = SCENARIOS;
	H.route = ["Form", "Project", "PROJ-0003"];
	window.cur_frm = {
		doctype: "Project",
		docname: "PROJ-0003",
		doc: {},
		get_title: () => "Harbour Warehouse",
	};
	frappe.boot.foreman.configured = sc.configured !== false;

	try {
		localStorage.removeItem(`foreman:session:${USER}`);
		if (sc.stored) localStorage.setItem(`foreman:session:${USER}`, SESSION);
		if (params.get("wide") === "1") localStorage.setItem(`foreman:wide:${USER}`, "1");
		else localStorage.removeItem(`foreman:wide:${USER}`);
	} catch (error) {
		console.warn(error);
	}

	let session_calls = 0;
	let partial = "";

	H.answer = function (method, args) {
		switch (method) {
			case "get_starter_prompts":
				return { ok: true, prompts: PROMPTS };
			case "get_session": {
				const list = sc.get_session || [];
				const payload = list[Math.min(session_calls, list.length - 1)];
				session_calls += 1;
				if (session_calls === 1 && sc.replay)
					setTimeout(() => H.play(sc.replay), H.delay(400));
				return (
					payload ||
					reject("not_found", "That conversation no longer exists. Start a new one.")
				);
			}
			case "send_message": {
				const plan = args.retry_of ? sc.retry : sc.send;
				if (!plan)
					return reject(
						"busy",
						"Foreman is still working on your last message. Wait for it, or press Stop."
					);
				if (plan.steps) {
					const turn = plan.turn || T;
					const steps = script(turn, args.client_ref, plan.steps);
					partial = "";
					H.play(steps, plan.until);
				}
				return plan.response;
			}
			case "stop_turn": {
				const text = sc.on_stop || partial;
				setTimeout(() => {
					H.handlers.foreman_event.forEach((h) =>
						h({
							v: 1,
							session: SESSION,
							turn: args.turn,
							seq: H.last_seq + 1,
							type: "turn_failed",
							code: "stopped",
							message:
								"You stopped this answer. Nothing from it was kept in the conversation.",
							retryable: false,
							text,
							ended_at: new Date().toISOString(),
						})
					);
					H.stopped = true;
				}, H.delay(800));
				return { ok: true, turn: args.turn };
			}
		}
		return undefined;
	};

	// Track the last seq so a stop can follow it, and drop the replay once stopped.
	const emit = H.emit;
	H.emit = function (event) {
		if (H.stopped) return;
		H.last_seq = event.seq;
		emit(event);
	};

	function type_and_send(text) {
		const input = document.getElementById("fm-input");
		input.value = text;
		input.dispatchEvent(new Event("input", { bubbles: true }));
		input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
	}

	H.start = function () {
		if (sc.closed) return;
		foreman.panel.open();
		if (sc.ask) setTimeout(() => type_and_send(sc.ask), H.delay(sc.stored ? 600 : 300));
		if (sc.stop_at) {
			setTimeout(() => {
				const stop = document.querySelector(".fm-stop");
				if (stop) stop.click();
			}, H.delay(sc.stop_at));
		}
		// `#…&expand=<ms>` opens the first trace that long after loading, for screenshots.
		if (params.get("expand")) {
			setTimeout(
				() => {
					const line = document.querySelector("button.fm-activity__line");
					if (line) line.click();
				},
				Number(params.get("expand"))
			);
		}
		if (sc.scroll_up) {
			setTimeout(() => {
				const log = document.querySelector(".fm-log");
				log.scrollTop = 120;
				log.dispatchEvent(new Event("scroll"));
			}, 800);
		}
	};
})();
