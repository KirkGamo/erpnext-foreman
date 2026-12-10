// When the empty panel fetches its starter prompts, without Vue or Frappe so it runs under Node's
// test runner. store.js makes the request and keeps the answer in `ui`.
//
// The prompts belong to a page. They are fetched when the panel is empty and has none for the page
// on screen, and fetched again after a failed fetch: a failure is never kept as the page's answer,
// or the empty panel would show no prompts until the user left the page.

export function prompts_key(page) {
	return JSON.stringify(page || null);
}

// Whether to fetch the prompts for `key` now.
export function needs_prompts(ui, key, has_turns) {
	if (has_turns) return false;
	if (ui.prompts_for !== key) return true;
	return ui.prompts_status === "failed";
}

export function begin_prompts(ui, key) {
	ui.prompts_for = key;
	ui.prompts_status = "loading";
}

// The answer to the fetch for `key`. An answer for a page the panel has since left is dropped.
// Returns whether it was used.
export function settle_prompts(ui, key, response) {
	if (ui.prompts_for !== key) return false;
	const prompts = response && response.ok === true ? response.prompts : null;
	if (Array.isArray(prompts)) {
		ui.prompts = prompts;
		ui.prompts_status = "ready";
	} else {
		ui.prompts = [];
		ui.prompts_status = "failed";
	}
	return true;
}

// The page's prompts no longer apply (the chip was removed): the next empty panel fetches again.
export function forget_prompts(ui) {
	ui.prompts_for = null;
	ui.prompts_status = null;
}
