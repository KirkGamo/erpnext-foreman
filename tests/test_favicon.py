"""The browser tab shows Foreman's mark: through the website context, and at /favicon.ico."""

import struct
from pathlib import Path

from foreman import hooks

APP = Path(hooks.__file__).parent


def test_the_website_context_points_at_a_shipped_mark():
	favicon = hooks.website_context["favicon"]
	assert favicon == "/assets/foreman/images/foreman-mark.svg"
	assert (APP / "public" / "images" / "foreman-mark.svg").is_file()


def test_favicon_ico_is_an_icon_frappe_serves_as_a_static_file():
	# Frappe's StaticPage serves a binary file from an app's www folder at the same path.
	data = (APP / "www" / "favicon.ico").read_bytes()
	reserved, kind, count = struct.unpack("<HHH", data[:6])
	assert (reserved, kind) == (0, 1)
	sizes = []
	for index in range(count):
		width, height, _colours, _reserved, _planes, _bits, length, offset = struct.unpack(
			"<BBBBHHII", data[6 + 16 * index : 22 + 16 * index]
		)
		assert data[offset : offset + 8] == b"\x89PNG\r\n\x1a\n"
		assert offset + length <= len(data)
		sizes.append((width, height))
	assert sizes == [(16, 16), (32, 32), (48, 48)]
