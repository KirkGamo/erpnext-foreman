import re
from pathlib import Path

import pytest

IMAGES = Path(__file__).resolve().parents[1] / "foreman" / "public" / "images"
WORDMARK = IMAGES / "tasman-ridge-wordmark.svg"
MARK = IMAGES / "tasman-ridge-mark.svg"
BRAND_COLOURS = {"#27313B", "#F2C230", "#EEF1F4", "#5B6B7A"}


@pytest.mark.parametrize("image", [WORDMARK, MARK], ids=["wordmark", "mark"])
def test_the_logos_use_only_the_brand_colours(image: Path) -> None:
	svg = image.read_text(encoding="utf-8")
	colours = {colour.upper() for colour in re.findall(r"#[0-9A-Fa-f]{6}\b", svg)}
	assert colours
	assert colours <= BRAND_COLOURS


@pytest.mark.parametrize("image", [WORDMARK, MARK], ids=["wordmark", "mark"])
def test_the_logos_are_labelled_for_screen_readers(image: Path) -> None:
	svg = image.read_text(encoding="utf-8")
	assert 'role="img"' in svg
	assert 'aria-label="Tasman Ridge Structures"' in svg


def test_the_foreman_mark_uses_only_the_brand_colours_and_is_square() -> None:
	svg = (IMAGES / "foreman-mark.svg").read_text(encoding="utf-8")
	colours = {colour.upper() for colour in re.findall(r"#[0-9A-Fa-f]{6}\b", svg)}
	assert colours and colours <= BRAND_COLOURS
	assert 'role="img"' in svg and 'aria-label="Foreman"' in svg
	assert 'viewBox="0 0 48 48"' in svg


def test_the_favicon_mark_is_square() -> None:
	view_box = re.search(r'viewBox="0 0 (\d+) (\d+)"', MARK.read_text(encoding="utf-8"))
	assert view_box
	assert view_box.group(1) == view_box.group(2)
