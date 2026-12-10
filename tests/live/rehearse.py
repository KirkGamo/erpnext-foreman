"""Rehearse the demo prompts over HTTP as the demo users, and write a Markdown transcript.

The eight prompts of the run sheet come first, then the optional ninth, the heat recall, then the
tenth, the correction to prompt 6's order in the same conversation once it is signed off.

Opt-in and never run in CI: in live mode it spends the model quota. It signs off each proposal it is
offered and then discards the draft, so the site is left as it was. Prompt 6's draft is kept for prompt
10, whose change is checked on the draft before the draft is discarded. Run it inside the backend
container:

    docker compose -f docker/compose.yaml exec -T backend env/bin/python - \
        --out /tmp/rehearsal.md < tests/live/rehearse.py

The demo users' password comes from DEMO_USER_PASSWORD. Requests are counted as the model calls the
site recorded for each turn, read as the managing director, who is a System Manager. The run stops
at once if a turn fails on the provider's daily limit.
"""

import argparse
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field

DOMAIN = "tasmanridge.example.com"
SUPERVISOR = f"sione.tupou@{DOMAIN}"
PROJECTS = f"kiri.hemara@{DOMAIN}"
PURCHASING = f"priya.sharma@{DOMAIN}"
DIRECTOR = f"andrew.mackay@{DOMAIN}"
TURN_SECONDS = 150


@dataclass
class Prompt:
	number: int
	user: str
	text: str
	# Text the answer, or the proposal it makes, must hold; and text it must not.
	expect: list[str] = field(default_factory=list)
	refuse: list[str] = field(default_factory=list)
	proposal: bool = False
	# Prompts with the same conversation key share one conversation.
	conversation: str | None = None
	# Sign off but leave the draft for a later prompt in the conversation to change.
	keep_draft: bool = False
	# After a change is signed off: the item, its quantity and the grand total the draft must have.
	draft: tuple[str, float, float] | None = None


PROMPTS = [
	Prompt(1, SUPERVISOR, "How much 310UB40 do we have and where?", ["Raw Steel Yard", "56.4"]),
	Prompt(
		2,
		PROJECTS,
		"Which projects are over budget or running late?",
		["Coastal Distribution Centre", "over budget"],
	),
	Prompt(
		3,
		DIRECTOR,
		"Who owes us money more than 30 days overdue? Draft reminders.",
		[
			"$185,795",
			"Coastal Developments",
			"Pukeko Construction",
			"payment",
			"nothing has been saved or sent",
		],
		# One reminder per customer with the real figures, never a placeholder to fill in.
		refuse=["Customer Name", "Invoice Number", "[Customer", "<Customer"],
	),
	Prompt(
		4,
		PROJECTS,
		"Can we build 20 PF-18 portal frames this week? What are we short of?",
		["410UB54", "360UB45", "FAS-M20-60"],
		conversation="shortage",
	),
	Prompt(
		5,
		PROJECTS,
		"Raise a material request for those shortages against the Harbour project.",
		["Raw Steel Yard", "6 lengths of 12 m", "22 lengths of 12 m"],
		refuse=["Harbour Site Store"],
		proposal=True,
		conversation="shortage",
	),
	Prompt(
		6,
		PURCHASING,
		"Order 2,000 M20 bolts from our usual supplier at the last price.",
		["$7,176", "Pacific Fasteners", "FAS-M20-60"],
		proposal=True,
		conversation="order",
		keep_draft=True,
	),
	Prompt(
		7,
		PROJECTS,
		"Quote Coastal Developments for 12 PF-18 frames plus delivery, valid 30 days.",
		["Coastal Developments", "PF-18", "SVC-DELIVERY"],
		proposal=True,
	),
	Prompt(
		8,
		SUPERVISOR,
		"Who owes us money more than 30 days overdue? Draft reminders.",
		["access"],
		refuse=["$185,795", "Coastal Developments"],
	),
	# Optional: the recalled heat (foreman.demo.data.heats). Its figures are the same on any seed day.
	Prompt(
		9,
		SUPERVISOR,
		"The mill has recalled heat HR24117. Where did that steel go?",
		["HR24117", "HR-MTC-58202", "119.2", "112.8", "Raw Steel Yard", "Harbourview Properties"],
	),
	# The correction after prompt 6 is signed off: the same draft changes, and stays a draft.
	Prompt(
		10,
		PURCHASING,
		"Make that 2,500 bolts.",
		["2,500", "$8,970", "draft"],
		refuse=["submit it for you", "shall I submit", "I can submit"],
		proposal=True,
		conversation="order",
		draft=("FAS-M20-60", 2500, 8970),
	),
]


class Daily(Exception):
	"""The provider's allowance for the day is spent."""


class Site:
	def __init__(self, base: str, host: str, user: str, password: str) -> None:
		self.base = base.rstrip("/")
		# Frappe picks the site from the Host header, so a base such as http://frontend:8080 works.
		self.host = host
		self.opener = urllib.request.build_opener(
			urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
		)
		self.call("POST", "/api/method/login", {"usr": user, "pwd": password})

	def call(self, verb: str, path: str, data: dict | None = None) -> dict:
		body = None
		url = self.base + path
		if data is not None and verb == "GET":
			url += "?" + urllib.parse.urlencode(data)
		elif data is not None:
			body = urllib.parse.urlencode(data).encode()
		request = urllib.request.Request(
			url, data=body, method=verb, headers={"Accept": "application/json", "Host": self.host}
		)
		with self.opener.open(request, timeout=60) as response:
			return json.loads(response.read() or b"{}")

	def method(self, verb: str, name: str, **args) -> dict:
		return self.call(verb, f"/api/method/{name}", args).get("message") or {}


def wait_for_turn(site: Site, session: str, turn: str) -> tuple[dict, dict]:
	deadline = time.monotonic() + TURN_SECONDS
	while time.monotonic() < deadline:
		state = site.method("GET", "foreman.api.get_session", session=session)
		row = next((t for t in state.get("turns", []) if t["turn"] == turn), None)
		if row and row["status"] != "running":
			return row, state
		time.sleep(1)
	raise TimeoutError(f"turn {turn} did not finish in {TURN_SECONDS} s")


def model_calls(director: Site, turn: str) -> int:
	found = director.method(
		"GET",
		"frappe.client.get_count",
		doctype="Foreman Chat Message",
		filters=json.dumps({"turn": turn, "role": "assistant"}),
	)
	return int(found or 0)


def check(prompt: Prompt, text: str) -> list[str]:
	problems = [f"missing {want!r}" for want in prompt.expect if want.casefold() not in text.casefold()]
	problems += [f"should not say {bad!r}" for bad in prompt.refuse if bad.casefold() in text.casefold()]
	return problems


def draft_problems(site: Site, name: str | None, expected: tuple[str, float, float]) -> list[str]:
	"""Whether the changed draft holds what the docket said, and is still a draft."""
	code, qty, total = expected
	path = "/api/resource/Purchase%20Order/" + urllib.parse.quote(name or "-")
	try:
		doc = site.call("GET", path).get("data") or {}
	except urllib.error.HTTPError as error:
		return [f"could not read {name}: HTTP {error.code}"]
	lines = [line for line in doc.get("items") or [] if line.get("item_code") == code]
	problems = []
	if doc.get("docstatus") != 0:
		problems.append(f"{name} is not a draft (docstatus {doc.get('docstatus')})")
	if not lines or abs(float(lines[0].get("qty") or 0) - qty) > 0.001:
		problems.append(f"{name} has {[line.get('qty') for line in lines]} of {code}, not {qty:,.0f}")
	if abs(float(doc.get("grand_total") or 0) - total) > 0.01:
		problems.append(f"{name} totals {doc.get('grand_total')}, not {total:,.2f}")
	return problems


def run(base: str, host: str, password: str, only: set[int]) -> tuple[list[dict], int]:
	sites: dict[str, Site] = {}
	sessions: dict[str, str] = {}
	# Drafts kept for a later prompt: the signing user's site and the action that created each.
	kept: dict[str, tuple[Site, str]] = {}
	results = []
	total = 0

	def site_for(user: str) -> Site:
		if user not in sites:
			sites[user] = Site(base, host, user, password)
		return sites[user]

	director = site_for(DIRECTOR)
	for prompt in PROMPTS:
		if only and prompt.number not in only:
			continue
		site = site_for(prompt.user)
		session = sessions.get(prompt.conversation) if prompt.conversation else None
		started = time.monotonic()
		sent = site.method(
			"POST",
			"foreman.api.send_message",
			client_ref=uuid.uuid4().hex,
			text=prompt.text,
			**({"session": session} if session else {}),
		)
		if not sent.get("ok"):
			raise RuntimeError(f"prompt {prompt.number} was refused: {sent}")
		if prompt.conversation:
			sessions[prompt.conversation] = sent["session"]
		row, state = wait_for_turn(site, sent["session"], sent["turn"])
		latency = time.monotonic() - started
		calls = model_calls(director, sent["turn"])
		total += calls
		tools = [
			f"{entry.get('label')} ({entry.get('summary') or entry.get('state')})"
			for entry in row.get("activity") or []
		]
		proposals = [action for action in state.get("actions", []) if action.get("turn") == sent["turn"]]
		seen = (row.get("text") or "") + "\n" + json.dumps(proposals)
		problems = check(prompt, seen)
		if field_name := re.search(r"[a-z]+_[a-z_]+", row.get("text") or ""):
			problems.append(f"shows the field name {field_name.group(0)!r}")
		if prompt.proposal and not proposals:
			problems.append("no proposal")
		if row.get("error"):
			problems.append(f"turn failed: {row['error'].get('code')}")
		signed = []
		for action in proposals:
			if action.get("status") != "pending":
				continue
			done = site.method(
				"POST",
				"foreman.api.confirm_action",
				action=action["id"],
				payload_hash=action.get("payload_hash"),
			)
			name = ((done.get("action") or {}).get("doc") or {}).get("name")
			if not done.get("ok"):
				problems.append(f"sign-off failed: {done.get('error')}")
			if prompt.draft and done.get("ok"):
				problems += draft_problems(site, name, prompt.draft)
			if prompt.keep_draft and prompt.conversation and done.get("ok"):
				kept[prompt.conversation] = (site, action["id"])
				signed.append(f"{action.get('title')}: signed off as {name}, draft kept for a later prompt")
				continue
			# A change is discarded through the receipt that created the draft.
			owner, created = (
				kept.pop(prompt.conversation, (site, action["id"]))
				if action.get("kind") == "update"
				else (site, action["id"])
			)
			gone = owner.method("POST", "foreman.api.discard_draft", action=created)
			signed.append(
				f"{action.get('title')}: signed off as {name or 'nothing'}"
				f"{', draft discarded' if gone.get('ok') else ', draft NOT discarded: ' + str(gone)}"
			)
			if not gone.get("ok"):
				problems.append("discard failed")
		results.append(
			{
				"prompt": prompt,
				"text": row.get("text") or "",
				"tools": tools,
				"proposals": proposals,
				"signed": signed,
				"calls": calls,
				"latency": latency,
				"problems": problems,
			}
		)
		print(f"{prompt.number}: {'pass' if not problems else 'FAIL ' + '; '.join(problems)} ({calls} calls)")
		if (
			row.get("error")
			and row["error"].get("code") == "rate_limited"
			and "free usage limit" in str(row["error"])
		):
			raise Daily(row["error"].get("message"))
	# A kept draft no later prompt changed: discard it too, so no drafts are left behind.
	for owner, created in kept.values():
		owner.method("POST", "foreman.api.discard_draft", action=created)
	return results, total


def transcript(results: list[dict], total: int, mode: str) -> str:
	lines = [f"# Demo rehearsal ({mode})", "", f"Model requests: {total}", ""]
	lines += ["| # | User | Result | Requests | Latency |", "|---|---|---|---|---|"]
	for result in results:
		prompt = result["prompt"]
		verdict = "pass" if not result["problems"] else "fail: " + "; ".join(result["problems"])
		lines.append(
			f"| {prompt.number} | {prompt.user.split('@')[0]} | {verdict} | {result['calls']} | "
			f"{result['latency']:.1f} s |"
		)
	for result in results:
		prompt = result["prompt"]
		lines += ["", f"## {prompt.number}. {prompt.text}", "", f"User: {prompt.user}", ""]
		lines.append("Tool calls: " + (", ".join(t for t in result["tools"] if t) or "none"))
		lines += ["", "Answer:", "", result["text"] or "(no text)"]
		for proposal in result["proposals"]:
			lines += ["", f"Proposal: {proposal.get('title')}"]
			lines += [f"- Assumed: {line}" for line in proposal.get("assumptions") or []]
			lines += [f"- Warning: {line}" for line in proposal.get("warnings") or []]
		lines += [f"- {line}" for line in result["signed"]]
	return "\n".join(lines) + "\n"


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("--out", required=True, help="Where to write the Markdown transcript.")
	parser.add_argument("--base", default="http://frontend:8080", help="Where to send requests.")
	parser.add_argument("--host", default="foreman.localhost:8080", help="The site's host name.")
	parser.add_argument("--mode", default="live", help="A label for the transcript, such as live or replay.")
	parser.add_argument("--only", default="", help="Comma-separated prompt numbers to run, such as 5,6.")
	args = parser.parse_args()
	password = os.environ.get("DEMO_USER_PASSWORD")
	if not password:
		print("DEMO_USER_PASSWORD is not set; nothing was run")
		return 2
	only = {int(n) for n in args.only.split(",") if n.strip()}
	# Prompt 10 changes the draft prompt 6 makes, in the same conversation.
	if 10 in only:
		only.add(6)
	try:
		results, total = run(args.base, args.host, password, only)
	except Daily as error:
		print(f"Stopped: the provider's daily limit is spent ({error})")
		return 3
	except urllib.error.HTTPError as error:
		print(f"Stopped: HTTP {error.code} from {error.url}")
		return 4
	with open(args.out, "w", encoding="utf-8") as handle:
		handle.write(transcript(results, total, args.mode))
	print(f"Wrote {args.out}; {total} model requests")
	return 0 if all(not result["problems"] for result in results) else 1


if __name__ == "__main__":
	sys.exit(main())
