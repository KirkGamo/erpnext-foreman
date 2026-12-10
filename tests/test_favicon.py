"""The browser tab's icon: the Foreman mark from the website context unless the site sets its own,
and /favicon.ico redirecting to whichever icon that is."""

import importlib
import sys
import types
from pathlib import Path

import pytest

from foreman import hooks

APP = Path(hooks.__file__).parent


def test_the_website_context_points_at_a_shipped_mark():
	favicon = hooks.website_context["favicon"]
	assert favicon == "/assets/foreman/images/foreman-mark.svg"
	assert (APP / "public" / "images" / "foreman-mark.svg").is_file()
	assert hooks.page_renderer == ["foreman.favicon.FaviconRedirect"]


def test_the_demo_keeps_the_tasman_ridge_mark_as_its_favicon():
	source = (APP / "demo" / "steps" / "site.py").read_text(encoding="utf-8")
	assert '"favicon": MARK' in source
	assert 'MARK = "/assets/foreman/images/tasman-ridge-mark.svg"' in source


@pytest.fixture
def favicon(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
	frappe = types.ModuleType("frappe")
	renderers = types.ModuleType("frappe.website.page_renderers.base_renderer")

	class BaseRenderer:
		def __init__(self, path=None, http_status_code=None):
			self.path = (path or "").strip("/ ")

		def build_response(self, data, http_status_code=None, headers=None):
			return http_status_code, headers

	renderers.BaseRenderer = BaseRenderer
	frappe.db = types.SimpleNamespace(get_single_value=lambda doctype, field: frappe.configured)
	frappe.configured = None
	monkeypatch.setitem(sys.modules, "frappe", frappe)
	monkeypatch.setitem(sys.modules, "frappe.website", types.ModuleType("frappe.website"))
	monkeypatch.setitem(
		sys.modules, "frappe.website.page_renderers", types.ModuleType("frappe.website.page_renderers")
	)
	monkeypatch.setitem(sys.modules, "frappe.website.page_renderers.base_renderer", renderers)
	monkeypatch.delitem(sys.modules, "foreman.favicon", raising=False)
	module = importlib.import_module("foreman.favicon")
	module.frappe_stub = frappe
	yield module
	sys.modules.pop("foreman.favicon", None)


def test_only_favicon_ico_is_answered(favicon):
	assert favicon.FaviconRedirect("/favicon.ico").can_render()
	assert not favicon.FaviconRedirect("/favicon.png").can_render()
	assert not favicon.FaviconRedirect("/login").can_render()


def test_it_redirects_to_the_site_icon_or_the_foreman_mark(favicon):
	favicon.frappe_stub.configured = "/assets/foreman/images/tasman-ridge-mark.svg"
	status, headers = favicon.FaviconRedirect("favicon.ico").render()
	assert status == 302
	assert headers["Location"] == "/assets/foreman/images/tasman-ridge-mark.svg"
	assert headers["Cache-Control"] == "public, max-age=3600"
	favicon.frappe_stub.configured = None
	assert favicon.FaviconRedirect("favicon.ico").render()[1]["Location"] == favicon.FOREMAN_MARK


@pytest.mark.parametrize(
	"configured",
	[
		"",
		"   ",
		"https://elsewhere.example/icon.png",
		"//elsewhere.example/icon.png",
		"javascript:x",
		"icon.png",
		"/\t/evil.example",
		"/\n/evil.example",
		"/ /evil.example",
		"/files/icon\x00.png",
	],
)
def test_the_redirect_never_leaves_the_site(favicon, configured):
	assert favicon.icon_path(configured) == favicon.FOREMAN_MARK


def test_an_uploaded_icon_is_followed(favicon):
	assert favicon.icon_path("/files/icon.png") == "/files/icon.png"
