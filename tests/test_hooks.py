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
	assert hooks.fixtures[0] == {"dt": "Role", "filters": [["name", "=", "Foreman User"]]}


def test_custom_field_fixture_is_exactly_the_d365_key_fields() -> None:
	from foreman.demo.d365.entities import KEY_FIELDS

	fields = json.loads((PACKAGE_ROOT / "fixtures" / "custom_field.json").read_text(encoding="utf-8"))
	expected = {f"{doctype}-{fieldname}" for doctype, fieldname in KEY_FIELDS.items()}
	assert {(field["dt"], field["fieldname"]) for field in fields} == set(KEY_FIELDS.items())
	assert {field["name"] for field in fields} == expected
	assert all(field["unique"] == 1 and field["fieldtype"] == "Data" for field in fields)
	[entry] = [fixture for fixture in hooks.fixtures if fixture["dt"] == "Custom Field"]
	[[field, operator, names]] = entry["filters"]
	assert (field, operator, set(names)) == ("name", "in", expected)
	assert [fixture["dt"] for fixture in hooks.fixtures] == ["Role", "Custom Field"]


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
