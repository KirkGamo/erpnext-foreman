"""Smoke tests for the package skeleton. They run without Frappe installed."""

import ast
import re
from pathlib import Path

import foreman
from foreman import hooks

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_ROOT = REPO_ROOT / "foreman"

# PEP 440 public version: release segment plus optional pre, post and dev parts.
PEP440_VERSION = re.compile(r"^\d+(\.\d+)*((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?$")


def imported_top_level_names(source: str) -> set[str]:
	"""Return the top-level package of every import in a module, including imports inside functions."""
	names: set[str] = set()
	for node in ast.walk(ast.parse(source)):
		if isinstance(node, ast.Import):
			names.update(alias.name.split(".")[0] for alias in node.names)
		elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
			names.add(node.module.split(".")[0])
	return names


def test_version_is_valid() -> None:
	assert PEP440_VERSION.match(foreman.__version__)


def test_agent_package_never_imports_frappe() -> None:
	# Reading the source catches lazy imports and modules nothing imports yet.
	offenders = [
		str(path.relative_to(REPO_ROOT))
		for path in sorted((PACKAGE_ROOT / "agent").rglob("*.py"))
		if "frappe" in imported_top_level_names(path.read_text(encoding="utf-8"))
	]
	assert offenders == []


def test_import_scan_sees_lazy_and_dotted_imports() -> None:
	source = "import os\n\ndef load():\n\tfrom frappe.utils import now\n\timport frappe.model\n"
	assert imported_top_level_names(source) == {"os", "frappe"}


def test_hooks_metadata() -> None:
	assert hooks.app_name == "foreman"
	assert hooks.required_apps == ["erpnext"]


def test_every_listed_module_has_a_package() -> None:
	modules = (PACKAGE_ROOT / "modules.txt").read_text(encoding="utf-8").splitlines()
	assert modules == ["Foreman"]
	for module in modules:
		folder = PACKAGE_ROOT / module.lower().replace(" ", "_")
		assert (folder / "__init__.py").is_file(), f"{module} has no package at {folder}"
