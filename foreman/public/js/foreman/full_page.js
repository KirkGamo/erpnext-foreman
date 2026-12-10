// What the full page does with Desk's route, without Vue or Frappe so it runs under Node's test
// runner. store.js and FullPage.vue apply the answers.

import { full_page_route, full_page_session, is_full_page, page_context } from "./routes.js";

// The full page, the conversation its URL names, and the page context sent with a message. The
// full page is about no document: no context chip, and no page goes with a message.
export function route_state(route, pathname) {
	const full_page = is_full_page(route);
	return {
		full_page,
		route_session: full_page_session(route),
		page: full_page ? null : page_context(route, pathname),
	};
}

// What the page does when the conversation its URL names changes (a row picked, a link followed,
// Back or Forward): "open" that conversation, "sync" the URL back to the one on screen, or null.
export function on_route_session({ full_page, route_session, session }) {
	if (!full_page) return null;
	if (route_session && route_session !== session) return "open";
	if (!route_session && session) return "sync";
	return null;
}

// The route that makes the URL name the conversation on screen, or null when it already does.
// It replaces the current history entry, so a new conversation getting its id, or a link to one
// that is not the user's, leaves no extra entry for Back.
export function url_for({ route_session, session }) {
	if ((route_session || null) === (session || null)) return null;
	return full_page_route(session || null);
}

// After opening the conversation a URL names: whether to say it is not available. The URL then
// goes back to the conversation still on screen.
export function is_missing(result) {
	return result === "not_found";
}
