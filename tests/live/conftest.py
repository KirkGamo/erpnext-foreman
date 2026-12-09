import os

import pytest


def pytest_runtest_setup(item: pytest.Item) -> None:
	if not os.environ.get("GEMINI_API_KEY"):
		pytest.skip("GEMINI_API_KEY is not set")
