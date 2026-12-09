"""Smoke tests for the package skeleton. They run without Frappe installed."""

import re
import subprocess
import sys
from pathlib import Path

import foreman

REPO_ROOT = Path(__file__).resolve().parent.parent

# PEP 440 public version: release segment plus optional pre, post and dev parts.
PEP440_VERSION = re.compile(r"^\d+(\.\d+)*((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?$")


def test_version_is_valid() -> None:
	assert PEP440_VERSION.match(foreman.__version__)


def test_agent_imports_without_frappe() -> None:
	# A fresh interpreter, so modules imported by pytest or other tests cannot mask a frappe import.
	code = "import sys, foreman.agent; sys.exit(1 if 'frappe' in sys.modules else 0)"
	result = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True)
	assert result.returncode == 0, result.stderr or "importing foreman.agent imported frappe"


def test_modules_txt_lists_only_foreman() -> None:
	modules = (REPO_ROOT / "foreman" / "modules.txt").read_text(encoding="utf-8").splitlines()
	assert modules == ["Foreman"]
