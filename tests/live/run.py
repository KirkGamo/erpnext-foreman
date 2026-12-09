"""Runs the live tests where pytest is not installed, such as the app image: `python -m tests.live.run`.

Name tests as arguments to run only those.
"""

import os
import sys
import time
import traceback

from tests.live import test_gemini


def main() -> int:
	if not os.environ.get("GEMINI_API_KEY"):
		print("GEMINI_API_KEY is not set; nothing was run")
		return 0
	failed = 0
	chosen = sys.argv[1:]
	for name in [name for name in vars(test_gemini) if name.startswith("test_")]:
		if chosen and name not in chosen:
			continue
		started = time.monotonic()
		try:
			getattr(test_gemini, name)()
			status = "passed"
		except Exception:
			failed += 1
			status = "FAILED"
			traceback.print_exc()
		print(f"{name}: {status} in {time.monotonic() - started:.2f}s")
	print(f"requests sent: {test_gemini.CountingTransport.sent}")
	return 1 if failed else 0


if __name__ == "__main__":
	sys.exit(main())
