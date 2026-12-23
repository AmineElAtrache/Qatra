import test from "node:test";
import assert from "node:assert/strict";
import { waterVolumeM3 } from "../src/lib/labels.ts";

test("daily irrigation volume converts millimetres over hectares to cubic metres", () => {
  assert.equal(waterVolumeM3(1.83, 1.2), 21.96);
});

test("zero dose remains a real zero volume", () => {
  assert.equal(waterVolumeM3(0, 1.2), 0);
});

test("unknown or invalid measurements do not produce a volume", () => {
  assert.equal(waterVolumeM3(null, 1.2), null);
  assert.equal(waterVolumeM3(1.83, null), null);
  assert.equal(waterVolumeM3(-1, 1.2), null);
  assert.equal(waterVolumeM3(1.83, 0), null);
  assert.equal(waterVolumeM3(Number.NaN, 1.2), null);
});
