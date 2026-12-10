// A smoke test of Foreman in a real browser against the running demo site, in replay mode.
//
// Opt-in and never run in CI. Replay answers from the committed script, so it makes no model call;
// the tools still run against the site. It turns replay on for the run and puts it back as it was.
//
//     cd tests/smoke && npm ci && node smoke.mjs
//
// The demo users' password comes from DEMO_USER_PASSWORD, or else from the backend container's
// environment. It is never printed. FOREMAN_URL (default http://foreman.localhost:8080) and
// FOREMAN_SMOKE_BROWSER (an installed Chrome or Edge, tried in that order) may be set.
// Each step prints one PASS or FAIL line; the run stops at the first failure and exits 1.

import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const COMPOSE = resolve(ROOT, "docker", "compose.yaml");
const SITE = "foreman.localhost";
const BASE = (process.env.FOREMAN_URL || "http://foreman.localhost:8080").replace(/\/$/, "");
const DOMAIN = "tasmanridge.example.com";
const SUPERVISOR = `sione.tupou@${DOMAIN}`;
const PROJECTS = `kiri.hemara@${DOMAIN}`;
const TURN_MS = 45_000;
const STEP_MS = 20_000;

// Demo prompts 1, 4, 5 and 8 (docs/demo-script.md), as the replay script knows them.
const STOCK = "How much 310UB40 do we have and where?";
const SHORTAGE = "Can we build 20 PF-18 portal frames this week? What are we short of?";
const REQUEST = "Raise a material request for those shortages against the Harbour project.";
const RECEIVABLES = "Who owes us money more than 30 days overdue? Draft reminders.";

// What the seeded demo data and the replay script make the answers say. Change these together with
// foreman/demo/data/ or the replay script, never on their own.
const SEEDED = {
	stock_warehouse: "Raw Steel Yard", // prompt 1: where the 310UB40 is
	stock_metres: "56.4", // prompt 1: how much of it
	short_item: "410UB54", // prompt 4: the item the PF-18 frames are short of
	short_project: "PF-18", // prompt 4: the conversation's title on the full page
	receivables_total: "$185,795", // prompt 8: the overdue total the supervisor must not see
	refusal_word: "access", // prompt 8: the supervisor's refusal says so
};

function bench(...args) {
	return execFileSync(
		"docker",
		["compose", "-f", COMPOSE, "exec", "-T", "backend", "bench", "--site", SITE, ...args],
		{ encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }
	).trim();
}

function replay_is_on() {
	const status = bench("foreman-replay", "status");
	if (/Replay is on\b/.test(status)) return true;
	if (/Replay is off\b/.test(status)) return false;
	throw new Error("foreman-replay status said neither on nor off");
}

// Whether this run turned replay on and so must turn it off again: null until known.
let turned_on = null;

function put_replay_back() {
	if (turned_on !== true) return true;
	try {
		bench("foreman-replay", "off");
		turned_on = false;
		console.log("PASS replay turned back off");
		return true;
	} catch (error) {
		console.log(`FAIL replay turned back off: ${error.message.split("\n")[0]}`);
		return false;
	}
}

// Ctrl+C or a kill puts replay back too, then exits as the signal would (128 + its number).
for (const [signal, code] of [
	["SIGINT", 130],
	["SIGTERM", 143],
]) {
	process.once(signal, () => {
		console.log(`Stopped by ${signal}`);
		put_replay_back();
		process.exit(code);
	});
}

function password() {
	if (process.env.DEMO_USER_PASSWORD) return process.env.DEMO_USER_PASSWORD;
	const value = execFileSync(
		"docker",
		["compose", "-f", COMPOSE, "exec", "-T", "backend", "printenv", "DEMO_USER_PASSWORD"],
		{ encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }
	).trim();
	if (!value) throw new Error("DEMO_USER_PASSWORD is not set here or in the backend container");
	return value;
}

async function launch() {
	const wanted = process.env.FOREMAN_SMOKE_BROWSER;
	const channels = wanted ? [wanted] : ["chrome", "msedge"];
	let last;
	for (const channel of channels) {
		try {
			return await chromium.launch({ channel, headless: !process.env.HEADED });
		} catch (error) {
			last = error;
		}
	}
	throw new Error(`no browser found (tried ${channels.join(", ")}): ${last && last.message}`);
}

// Console errors and uncaught exceptions on every page of a signed-in user.
const problems = [];

// Requests go from inside the page: Node itself may not resolve a .localhost name, the browser does.
async function fetch_in(page, path, init) {
	return page.evaluate(
		async ({ path, init }) => {
			const answer = await fetch(path, init);
			return { status: answer.status, body: await answer.text() };
		},
		{ path, init }
	);
}

async function sign_in(browser, user, secret) {
	const context = await browser.newContext({ baseURL: BASE });
	const page = await context.newPage();
	page.setDefaultTimeout(STEP_MS);
	await page.goto("/login");
	const answer = await fetch_in(page, "/api/method/login", {
		method: "POST",
		headers: { "Content-Type": "application/x-www-form-urlencoded" },
		body: new URLSearchParams({ usr: user, pwd: secret }).toString(),
	});
	if (answer.status !== 200) throw new Error(`sign-in as ${user} answered ${answer.status}`);
	page.on("console", (message) => {
		if (message.type() === "error") problems.push(`${user}: ${message.text()}`);
	});
	page.on("pageerror", (error) => problems.push(`${user}: ${error.message}`));
	return { context, page };
}

async function open_desk(page, path) {
	await page.goto(path);
	await page.waitForFunction(() => window.frappe && frappe.boot && window.foreman);
}

async function open_panel(page) {
	await page.keyboard.press("Control+j");
	await page.locator("#fm-drawer.is-open #fm-input").waitFor();
}

// Send a question and wait for its answer to finish; returns the answer's text.
async function ask(page, text) {
	const before = await page.locator("#fm-drawer .fm-turn").count();
	await page.locator("#fm-input").fill(text);
	await page.locator("#fm-input").press("Enter");
	const turn = page.locator("#fm-drawer .fm-turn").nth(before);
	await turn.waitFor();
	await page.waitForFunction(
		(index) => {
			const turns = document.querySelectorAll("#fm-drawer .fm-turn");
			const turn = turns[index];
			const send = document.querySelector("#fm-drawer .fm-send");
			return (
				turn &&
				!turn.querySelector(".fm-reply.is-streaming") &&
				send &&
				!send.classList.contains("fm-stop")
			);
		},
		before,
		{ timeout: TURN_MS }
	);
	return turn.innerText();
}

function expect(condition, detail) {
	if (!condition) throw new Error(detail);
}

function contains(text, ...words) {
	for (const word of words)
		expect(text.includes(word), `the answer does not say ${JSON.stringify(word)}`);
}

async function count(page, doctype) {
	const answer = await fetch_in(
		page,
		`/api/method/frappe.client.get_count?doctype=${encodeURIComponent(doctype)}`
	);
	expect(answer.status === 200, `counting ${doctype} answered ${answer.status}`);
	return JSON.parse(answer.body).message;
}

async function main() {
	const started = Date.now();
	let failed = false;
	const users = [];
	const step = async (name, run) => {
		if (failed) return;
		const begun = Date.now();
		try {
			const detail = await run();
			const seconds = ((Date.now() - begun) / 1000).toFixed(1);
			console.log(`PASS ${name}${detail ? `: ${detail}` : ""} (${seconds} s)`);
		} catch (error) {
			failed = true;
			console.log(
				`FAIL ${name}: ${String((error && error.message) || error).split("\n")[0]}`
			);
		}
	};

	let browser;
	let secret;
	let sione;
	let kiri;
	try {
		await step("replay turned on", () => {
			const was_on = replay_is_on();
			if (!was_on) {
				// Set first, so an interrupt during the switch still turns it off again.
				turned_on = true;
				bench("foreman-replay", "on");
			}
			expect(replay_is_on(), "replay did not turn on");
			return was_on ? "it was already on" : "it was off";
		});
		await step("browser started", async () => {
			secret = password();
			browser = await launch();
			return browser.version();
		});
		await step("supervisor signed in", async () => {
			sione = await sign_in(browser, SUPERVISOR, secret);
			users.push(sione);
			await open_desk(sione.page, "/desk");
		});
		await step("Ctrl+J opens the panel", () => open_panel(sione.page));
		await step("demo prompt 1 gives the 310UB40 figures", async () => {
			const answer = await ask(sione.page, STOCK);
			contains(answer, SEEDED.stock_warehouse, SEEDED.stock_metres);
		});
		await step("a record chip opens its record", async () => {
			const chip = sione.page.locator("#fm-drawer .fm-turn .fm-doc").first();
			const href = await chip.getAttribute("href");
			expect(href && href.startsWith("/desk/"), `the chip links to ${href}`);
			await chip.click();
			await sione.page.waitForURL((url) => decodeURI(url.pathname) === decodeURI(href));
			return href;
		});
		await step("the supervisor is refused overdue receivables", async () => {
			if (!(await sione.page.locator("#fm-drawer.is-open").count()))
				await open_panel(sione.page);
			await sione.page
				.locator("#fm-drawer")
				.getByRole("button", { name: "New conversation" })
				.click();
			const answer = await ask(sione.page, RECEIVABLES);
			contains(answer, SEEDED.refusal_word);
			expect(
				!answer.includes(SEEDED.receivables_total),
				"the answer shows the receivables total"
			);
		});
		await step("project manager signed in", async () => {
			kiri = await sign_in(browser, PROJECTS, secret);
			users.push(kiri);
			await open_desk(kiri.page, "/desk");
			await open_panel(kiri.page);
		});
		let requests_before;
		await step("demo prompts 4 and 5 prepare a material request", async () => {
			requests_before = await count(kiri.page, "Material Request");
			contains(await ask(kiri.page, SHORTAGE), SEEDED.short_item);
			await ask(kiri.page, REQUEST);
			await kiri.page.locator("#fm-drawer .fm-docket").last().waitFor();
		});
		await step("the proposal is discarded and nothing is saved", async () => {
			const docket = kiri.page.locator("#fm-drawer .fm-docket").last();
			await docket.locator("button.fm-textlink", { hasText: "Discard" }).click();
			await docket.waitFor({ state: "detached" });
			const after = await count(kiri.page, "Material Request");
			expect(
				after === requests_before,
				`material requests went from ${requests_before} to ${after}`
			);
			return `${after} material requests, as before`;
		});
		await step("the full page lists the conversation", async () => {
			await kiri.page.goto("/desk/foreman");
			const row = kiri.page
				.locator(".fm-page .fm-session", {
					hasText: SEEDED.short_project,
				})
				.first();
			await row.waitFor();
			await row.click();
			await kiri.page
				.locator(".fm-page .fm-turn", { hasText: SEEDED.short_item })
				.first()
				.waitFor();
		});
		await step("no console errors", () => {
			expect(!problems.length, `${problems.length}: ${problems.slice(0, 3).join(" | ")}`);
		});
	} finally {
		for (const user of users) await user.context.close().catch(() => {});
		if (browser) await browser.close().catch(() => {});
		if (!put_replay_back()) failed = true;
	}
	const seconds = ((Date.now() - started) / 1000).toFixed(0);
	console.log(
		failed ? `Smoke test failed in ${seconds} s` : `Smoke test passed in ${seconds} s`
	);
	process.exitCode = failed ? 1 : 0;
}

await main();
