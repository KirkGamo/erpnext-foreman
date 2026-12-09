// Screenshots of harness scenarios through a headless Edge or Chrome, driven over the DevTools
// protocol so the viewport can be any width (a headless window cannot be narrower than ~500px).
//
//   node tests/harness/shoot.mjs <harness folder> <shots folder> <scenario>[:extra] ...
//
// Each scenario is shot in light and dark at 1440, 1024 and 390 pixels wide (SHOT_WIDTHS and
// SHOT_THEMES override). `extra` is added to the URL hash, for example `answer:expand=3000`.
// Scenarios replay ten times faster than recorded; SHOT_WAIT_MS is how long each page runs.
// SHOT_EVAL is a JavaScript expression run in the page before each shot; its value is printed.

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [harness, shots, ...scenarios] = process.argv.slice(2);
if (!harness || !shots || !scenarios.length) {
	console.error("usage: node tests/harness/shoot.mjs <harness> <shots> <scenario>[:extra] ...");
	process.exit(2);
}
const WIDTHS = (process.env.SHOT_WIDTHS || "1440,1024,390").split(",").map(Number);
const THEMES = (process.env.SHOT_THEMES || "light,dark").split(",");
const WAIT_MS = Number(process.env.SHOT_WAIT_MS || 6000);
const PORT = 9333;

const BROWSERS = [
	process.env.BROWSER,
	"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
	"C:/Program Files/Google/Chrome/Application/chrome.exe",
	"/usr/bin/chromium",
	"/usr/bin/google-chrome",
].filter(Boolean);
const browser_path = BROWSERS.find((path) => existsSync(path));
if (!browser_path) throw new Error("No Edge or Chrome found; set BROWSER.");

const profile = mkdtempSync(join(tmpdir(), "fm-shots-"));
const browser = spawn(browser_path, [
	"--headless=new",
	"--disable-gpu",
	"--hide-scrollbars",
	"--allow-file-access-from-files",
	`--remote-debugging-port=${PORT}`,
	`--user-data-dir=${profile}`,
	"about:blank",
]);

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

async function devtools_url() {
	for (let attempt = 0; attempt < 50; attempt++) {
		try {
			const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
			const page = targets.find((target) => target.type === "page");
			if (page) return page.webSocketDebuggerUrl;
		} catch {
			// The browser is still starting.
		}
		await sleep(200);
	}
	throw new Error("The browser did not start.");
}

function connect(url) {
	const socket = new WebSocket(url);
	let id = 0;
	const pending = new Map();
	socket.onmessage = (message) => {
		const data = JSON.parse(message.data);
		if (data.id && pending.has(data.id)) {
			pending.get(data.id)(data);
			pending.delete(data.id);
		}
	};
	const send = (method, params = {}) =>
		new Promise((done, fail) => {
			id += 1;
			pending.set(id, (data) =>
				data.error ? fail(new Error(data.error.message)) : done(data.result)
			);
			socket.send(JSON.stringify({ id, method, params }));
		});
	return new Promise(
		(done) => (socket.onopen = () => done({ send, close: () => socket.close() }))
	);
}

try {
	const cdp = await connect(await devtools_url());
	await cdp.send("Page.enable");
	mkdirSync(shots, { recursive: true });
	const index = pathToFileURL(resolve(harness, "index.html")).href;
	for (const entry of scenarios) {
		const [scenario, extra] = entry.split(":");
		for (const theme of THEMES) {
			for (const width of WIDTHS) {
				const mobile = width < 768;
				await cdp.send("Emulation.setDeviceMetricsOverride", {
					width,
					height: mobile ? 844 : 900,
					deviceScaleFactor: 1,
					mobile,
				});
				const hash = `scenario=${scenario}&theme=${theme}&speed=0.1${extra ? "&" + extra : ""}`;
				await cdp.send("Page.navigate", { url: "about:blank" });
				await cdp.send("Page.navigate", { url: `${index}#${hash}` });
				await sleep(WAIT_MS);
				if (process.env.SHOT_EVAL) {
					// An expression run in the page before the shot, for checks and set-up.
					const { result } = await cdp.send("Runtime.evaluate", {
						expression: process.env.SHOT_EVAL,
						awaitPromise: true,
						returnByValue: true,
					});
					console.log(JSON.stringify(result.value));
					await sleep(500);
				}
				const { data } = await cdp.send("Page.captureScreenshot", { format: "png" });
				const tag = extra ? "-" + extra.split("=")[0] : "";
				const file = join(shots, `${scenario}${tag}-${theme}-${width}.png`);
				writeFileSync(file, Buffer.from(data, "base64"));
				console.log(file);
			}
		}
	}
	cdp.close();
} finally {
	browser.kill();
	await sleep(300);
	rmSync(profile, { recursive: true, force: true });
}
