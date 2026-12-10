// Text typed but not sent, per conversation, without Vue or Frappe so it runs under Node's test
// runner. The store keeps one table for the drawer and the full page, so a draft survives the
// switch between them and between conversations. A conversation not yet started has the key "".

function key(session) {
	return session || "";
}

export function get_draft(drafts, session) {
	return drafts[key(session)] || "";
}

export function set_draft(drafts, session, text) {
	if (text) drafts[key(session)] = text;
	else delete drafts[key(session)];
}

// The conversation on screen changed from `from` to `to`. When it is a new conversation getting
// its id from the server (`sent`: its first message is on screen), the text being typed for it
// goes with it. Opening another conversation leaves each draft where it was typed.
export function carry_draft(drafts, from, to, sent) {
	if (from || !to || !sent) return;
	const text = get_draft(drafts, null);
	set_draft(drafts, null, "");
	if (text && !get_draft(drafts, to)) set_draft(drafts, to, text);
}
