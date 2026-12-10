import json
from pathlib import Path

from foreman import hooks

PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "foreman"


def test_desk_loads_only_the_launcher_bundle() -> None:
	assert hooks.app_include_js == "foreman.bundle.js"
	assert hooks.app_include_css == "foreman.bundle.css"
	public = PACKAGE_ROOT / "public"
	assert (public / "js" / "foreman.bundle.js").is_file()
	assert (public / "js" / "foreman_panel.bundle.js").is_file()
	assert (public / "scss" / "foreman.bundle.scss").is_file()


def test_boot_hook_points_at_a_function_in_the_app() -> None:
	module, _, name = hooks.extend_bootinfo.rpartition(".")
	path = PACKAGE_ROOT.parent / (module.replace(".", "/") + ".py")
	assert f"def {name}(" in path.read_text(encoding="utf-8")


def test_role_fixture_ships_the_foreman_user_role() -> None:
	roles = json.loads((PACKAGE_ROOT / "fixtures" / "role.json").read_text(encoding="utf-8"))
	assert [(role["doctype"], role["name"], role["desk_access"]) for role in roles] == [
		("Role", "Foreman User", 1)
	]
	assert hooks.fixtures == [{"dt": "Role", "filters": [["name", "=", "Foreman User"]]}]


def test_apps_screen_tile_is_named_after_the_app_and_opens_the_demo_home() -> None:
	[tile] = hooks.add_to_apps_screen
	assert tile["name"] == "foreman"
	# The title names the app across Desk, on any site; it must not be the demo company's.
	assert tile["title"] == hooks.app_title == "Foreman"
	assert tile["route"] == "/desk/tasman-ridge"
	asset = tile["logo"].removeprefix("/assets/foreman/")
	assert asset == "images/foreman-mark.svg"
	assert (PACKAGE_ROOT / "public" / asset).is_file()
	module, _, name = tile["has_permission"].rpartition(".")
	path = PACKAGE_ROOT.parent / (module.replace(".", "/") + ".py")
	assert f"def {name}(" in path.read_text(encoding="utf-8")
