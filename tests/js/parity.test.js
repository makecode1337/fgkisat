// Parity test: static/core.js must give the same results as the Python reference.
// The vectors come from `python -m tests.parity_vectors --out <file>`; pass the file in
// PARITY_FILE. Normally run through pytest (tests/test_js_parity.py).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const Core = require(path.join(__dirname, "..", "..", "static", "core.js"));

const file = process.env.PARITY_FILE;
if (!file) throw new Error("PARITY_FILE is not set; run `python -m tests.parity_vectors --out <file>` first");
const vectors = JSON.parse(fs.readFileSync(file, "utf8"));
const doc = vectors.export;

/** Report at most a few mismatches with enough context to find them. */
function collector(limit) {
  const failures = [];
  let count = 0;
  return {
    check(actual, expected, label) {
      try {
        assert.deepStrictEqual(actual, expected);
      } catch (e) {
        count++;
        if (failures.length < limit) failures.push(label + "\n" + e.message);
      }
    },
    done() {
      if (count) assert.fail(count + " mismatches, first " + failures.length + ":\n\n" + failures.join("\n\n"));
    },
  };
}

function buildViews(c) {
  const now = new Date(c.now);
  return doc.competitions.map((row) => Core.buildView(row, now, c.home, doc));
}

test("vectors are not empty", () => {
  assert.ok(doc.competitions.length > 100);
  assert.ok(vectors.cases.length >= 8);
});

vectors.cases.forEach((cs, i) => {
  const label = "case " + i + " (now " + cs.now + ", home " + JSON.stringify(cs.home) + ")";

  test("buildView matches Python: " + label, () => {
    const views = buildViews(cs);
    assert.equal(views.length, cs.views.length);
    const c = collector(3);
    views.forEach((v, j) => c.check(v, cs.views[j], "competition " + v.id));
    c.done();
  });

  test("applyFilters and summarizeSeries match Python: " + label, () => {
    const views = buildViews(cs);
    const c = collector(3);
    for (const f of cs.filters) {
      const res = Core.applyFilters(views, f.criteria);
      const tag = "criteria " + JSON.stringify(f.criteria);
      c.check(res.items.map((v) => v.id), f.ids, tag + " ids");
      c.check(res.excluded_unknown, f.excluded_unknown, tag + " excluded_unknown");
      c.check(res.total_before_filters, f.total_before_filters, tag + " total");
      c.check(Core.summarizeSeries(res.items, cs.parents), f.series, tag + " series");
    }
    c.done();
  });
});

test("coordinates outside the valid range give an unknown distance", () => {
  const row = Object.assign({}, doc.competitions[0], { lat: 123, lng: 500 });
  const v = Core.buildView(row, new Date("2026-11-15T12:00:00Z"), { lat: 60.17, lng: 24.94 }, doc);
  assert.equal(v.distance_km, null);
  assert.equal(v.distance_kind, null);
});
