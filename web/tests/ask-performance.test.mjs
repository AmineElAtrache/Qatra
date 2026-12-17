// Run with node --test tests/ask-performance.test.mjs on Node 22.18+.
import test from "node:test";
import assert from "node:assert/strict";
import { summarize, percent } from "../src/app/ask/performance/metrics.ts";

const local = { latency_ms: 8, source: "template", helpful: null, reason: null,
  total_tokens: 0, attempts: 0, retries: 0, reported: 0 };

test("missing ratings and missing provider usage are not zero scores", () => {
  const s = summarize([local]);
  assert.equal(percent(s.positive, s.rated), "—");
  assert.equal(s.reported, 0);
  assert.equal(s.fallback, 0);
});

test("nearest rank latency, ratings, partial token reports and fallback reasons", () => {
  const rows = Array.from({length: 20}, (_, i) => ({ ...local, latency_ms: 20 - i }));
  Object.assign(rows[0], {source: "fallback", reason: "measurement", helpful: false,
    attempts: 2, retries: 1, reported: 1, total_tokens: 120});
  Object.assign(rows[1], {source: "fallback", reason: "timeout", attempts: 1});
  Object.assign(rows[2], {source: "gemini", helpful: true, reported: 1, attempts: 1, total_tokens: 200});
  const s = summarize(rows);
  assert.deepEqual([s.median, s.p95, s.max], [10, 19, 20]);
  assert.deepEqual([s.positive, s.rated, s.fallback, s.blocked], [1, 2, 2, 1]);
  assert.equal(s.causes.length, 2);
  assert.deepEqual([s.reported, s.attempts, s.retries, s.tokens], [2, 4, 1, 320]);
});
