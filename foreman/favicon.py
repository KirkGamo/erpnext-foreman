"""/favicon.ico, which browsers ask for on their own, answered with a redirect to the site's icon.

Desk and the sign-in page link the icon from the website context: Website Settings' favicon when
one is set (the demo seed sets the Tasman Ridge mark), otherwise the Foreman mark from this app's
`website_context` hook. A browser that asks for /favicon.ico gets the same icon, so the tab never
shows one icon on the page and another in the history or bookmarks.

Registered as a `page_renderer` hook: Frappe asks the app's renderers before its own, so this
answers only /favicon.ico and leaves every other path to Frappe.
"""

import frappe
from frappe.website.page_renderers.base_renderer import BaseRenderer

PATH = "favicon.ico"
# The icon when Website Settings names none: the same as `website_context` in hooks.py.
FOREMAN_MARK = "/assets/foreman/images/foreman-mark.svg"
# A temporary redirect, cached for an hour, so a change of icon reaches browsers the same day.
CACHE_SECONDS = 3600


def icon_path(configured: str | None) -> str:
	"""The site's icon as a path on this site. Anything that is not a plain local path (another
	host, a protocol-relative URL, a scheme) falls back to the Foreman mark, so the redirect never
	leaves the site."""
	value = (configured or "").strip()
	# Browsers drop whitespace and control characters from a URL, so "/\t/host" would leave the site.
	if any(char.isspace() or not char.isprintable() for char in value):
		return FOREMAN_MARK
	if not value.startswith("/") or value.startswith("//") or "\\" in value or ":" in value:
		return FOREMAN_MARK
	return value


class FaviconRedirect(BaseRenderer):
	def can_render(self) -> bool:
		return self.path == PATH

	def render(self):
		target = icon_path(frappe.db.get_single_value("Website Settings", "favicon"))
		return self.build_response(
			"",
			302,
			{"Location": target, "Cache-Control": f"public, max-age={CACHE_SECONDS}"},
		)
