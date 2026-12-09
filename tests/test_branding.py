import re
from pathlib import Path

WORDMARK = Path(__file__).resolve().parents[1] / "foreman" / "public" / "images" / "tasman-ridge-wordmark.svg"
BRAND_COLOURS = {"#27313B", "#F2C230", "#EEF1F4", "#5B6B7A"}


def test_the_wordmark_uses_only_the_brand_colours() -> None:
	svg = WORDMARK.read_text(encoding="utf-8")
	colours = {colour.upper() for colour in re.findall(r"#[0-9A-Fa-f]{6}\b", svg)}
	assert colours
	assert colours <= BRAND_COLOURS


def test_the_wordmark_is_labelled_for_screen_readers() -> None:
	svg = WORDMARK.read_text(encoding="utf-8")
	assert 'role="img"' in svg
	assert 'aria-label="Tasman Ridge Structures"' in svg
