// The drawer's width and its resize handle (layout.js). Run with `node --test "tests/js/*.test.mjs"`.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
	BIG_STEP,
	MAX_WIDTH,
	MIN_WIDTH,
	STEP,
	can_resize,
	clamp_width,
	default_width,
	drawer_width,
	migrate_wide,
	width_for_key,
	width_from_pointer,
} from "../../foreman/public/js/foreman/layout.js";

test("the drawer resizes between 360 and 640 pixels", () => {
	assert.equal(MIN_WIDTH, 360);
	assert.equal(MAX_WIDTH, 640);
	assert.equal(clamp_width(200), 360);
	assert.equal(clamp_width(900), 640);
	assert.equal(clamp_width(500.4), 500);
	assert.equal(clamp_width("512"), 512);
	for (const junk of [null, undefined, "", "wide", NaN, Infinity]) {
		assert.equal(clamp_width(junk), null, String(junk));
	}
});

test("without a chosen width the drawer follows the window's breakpoints", () => {
	assert.equal(default_width(1440), 420);
	assert.equal(default_width(1200), 420);
	assert.equal(default_width(1024), 380);
	assert.equal(drawer_width(null, 1440), 420);
	assert.equal(drawer_width(null, 1024), 380);
	assert.equal(drawer_width(560, 1024), 560);
	assert.equal(drawer_width("junk", 1440), 420);
});

test("the full-screen sheet below 768 pixels has no handle", () => {
	assert.equal(can_resize(767), false);
	assert.equal(can_resize(768), true);
});

test("arrow keys move the handle, Shift by more; left makes the drawer wider", () => {
	assert.equal(width_for_key("ArrowLeft", 420), 420 + STEP);
	assert.equal(width_for_key("ArrowRight", 420), 420 - STEP);
	assert.equal(width_for_key("ArrowLeft", 500, { shift: true }), 500 + BIG_STEP);
	assert.equal(width_for_key("ArrowRight", 500, { shift: true }), 500 - BIG_STEP);
	// It stops at the ends rather than going past them.
	assert.equal(width_for_key("ArrowLeft", 636), 640);
	assert.equal(width_for_key("ArrowRight", 362, { shift: true }), 360);
});

test("Home and End go to the narrowest and widest, Enter back to the default", () => {
	assert.equal(width_for_key("Home", 500), MIN_WIDTH);
	assert.equal(width_for_key("End", 500), MAX_WIDTH);
	assert.equal(width_for_key("Enter", 500), "reset");
	assert.equal(width_for_key("Tab", 500), null);
	assert.equal(width_for_key("a", 500), null);
});

test("dragging sets the width from the pointer to the window's right edge", () => {
	assert.equal(width_from_pointer(1440, 1000), 440);
	assert.equal(width_from_pointer(1440, 1300), 360);
	assert.equal(width_from_pointer(1440, 100), 640);
});

test("the old wider-panel setting becomes the widest width once", () => {
	assert.equal(migrate_wide("1", null), 640);
	assert.equal(migrate_wide(null, null), null);
	assert.equal(migrate_wide("1", "480"), 480);
	assert.equal(migrate_wide(null, "480"), 480);
});
