// The "Aikaväli" menu (static/date-presets.js): ready-made date ranges named by their dates.
// Weekdays of the test days checked from the calendar: 9.12.2026 Wed, 12.12. Sat, 13.12. Sun,
// 25.12. Fri, 30.12.2026 Wed, 2.1.2027 Sat, 30.1.2027 Sat, 28.7.2027 Wed, 31.7.2027 Sat.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const DatePresets = require(path.join(__dirname, "..", "..", "static", "date-presets.js"));

// The dates the data covers: "Kaikki" shows all of them.
const ALL = { from: "2026-12-07", to: "2027-06-07" };

test("on a Wednesday the menu runs from the coming weekend to all dates, shortest first", () => {
  assert.deepEqual(DatePresets.list(new Date(2026, 11, 9), ALL), [
    { id: "thisWeekend", label: "Viikonloppu 12.–13.12.", from: "2026-12-12", to: "2026-12-13", weekends: false },
    { id: "nextWeekend", label: "Viikonloppu 19.–20.12.", from: "2026-12-19", to: "2026-12-20", weekends: false },
    { id: "next7", label: "Seuraavat 7 päivää", from: "2026-12-09", to: "2026-12-15", weekends: false },
    { id: "thisMonth", label: "Joulukuu", from: "2026-12-09", to: "2026-12-31", weekends: false },
    { id: "nextMonth", label: "Tammikuu", from: "2027-01-01", to: "2027-01-31", weekends: false },
    { id: "nextMonthWeekends", label: "Tammikuun viikonloput", from: "2027-01-01", to: "2027-01-31", weekends: true },
    { id: "next3m", label: "Seuraavat 3 kuukautta", from: "2026-12-09", to: "2027-03-09", weekends: false },
    { id: "all", label: "Kaikki", from: "2026-12-07", to: "2027-06-07", weekends: false },
  ]);
});

// [label, from, to] of the presets with these ids.
function pick(today, ...ids) {
  const byId = new Map(DatePresets.list(today, ALL).map((p) => [p.id, p]));
  return ids.map((id) => [byId.get(id).label, byId.get(id).from, byId.get(id).to]);
}

test("on a Saturday the weekend starts today", () => {
  assert.deepEqual(pick(new Date(2026, 11, 12), "thisWeekend", "nextWeekend"), [
    ["Viikonloppu 12.–13.12.", "2026-12-12", "2026-12-13"],
    ["Viikonloppu 19.–20.12.", "2026-12-19", "2026-12-20"],
  ]);
});

test("on a Sunday the weekend is the one day left of it", () => {
  assert.deepEqual(pick(new Date(2026, 11, 13), "thisWeekend", "nextWeekend"), [
    ["Viikonloppu 13.12.", "2026-12-13", "2026-12-13"],
    ["Viikonloppu 19.–20.12.", "2026-12-19", "2026-12-20"],
  ]);
});

test("a weekend across a month boundary names both months", () => {
  assert.deepEqual(pick(new Date(2027, 6, 28), "thisWeekend", "thisMonth", "nextMonth", "nextMonthWeekends"), [
    ["Viikonloppu 31.7.–1.8.", "2027-07-31", "2027-08-01"],
    ["Heinäkuu", "2027-07-28", "2027-07-31"],
    ["Elokuu", "2027-08-01", "2027-08-31"],
    ["Elokuun viikonloput", "2027-08-01", "2027-08-31"],
  ]);
});

test("at the turn of the year the weekend and the next month are in the new year", () => {
  assert.deepEqual(pick(new Date(2026, 11, 30), "thisWeekend", "thisMonth", "nextMonth", "next3m"), [
    ["Viikonloppu 2.–3.1.", "2027-01-02", "2027-01-03"],
    ["Joulukuu", "2026-12-30", "2026-12-31"],
    ["Tammikuu", "2027-01-01", "2027-01-31"],
    ["Seuraavat 3 kuukautta", "2026-12-30", "2027-03-30"],
  ]);
});

test("until the dates the data covers are known, Kaikki covers the next 183 days", () => {
  const all = DatePresets.list(new Date(2026, 11, 9), null).find((p) => p.id === "all");
  assert.deepEqual([all.from, all.to], ["2026-12-09", "2027-06-10"]);
});

// The preset the menu shows for the date fields, as its id; null for dates of one's own.
function shown(today, from, to, weekends, chosenId = null) {
  const p = DatePresets.matching(DatePresets.list(today, ALL), { from, to, weekends }, chosenId);
  return p && p.id;
}

test("the dates decide the preset shown, and the weekends box keeps it unless a preset has the box too", () => {
  const wed = new Date(2026, 11, 9);
  assert.deepEqual(
    [
      shown(wed, "2026-12-07", "2027-06-07", true),
      shown(wed, "2026-12-09", "2026-12-31", true),
      shown(wed, "2027-01-01", "2027-01-31", true),
      shown(wed, "2027-01-01", "2027-01-31", false),
    ],
    ["all", "thisMonth", "nextMonthWeekends", "nextMonth"],
  );
});

test("when two presets cover the same dates, the chosen one stays shown", () => {
  const fri = new Date(2026, 11, 25); // Joulukuu and Seuraavat 7 päivää are both 25.–31.12.
  const sat = new Date(2027, 0, 30); // Tammikuu and Viikonloppu 30.–31.1. are both 30.–31.1.
  assert.deepEqual(
    [
      shown(fri, "2026-12-25", "2026-12-31", false, "thisMonth"),
      shown(fri, "2026-12-25", "2026-12-31", false, "next7"),
      shown(sat, "2027-01-30", "2027-01-31", false, "thisMonth"),
      shown(sat, "2027-01-30", "2027-01-31", false, "thisWeekend"),
    ],
    ["thisMonth", "next7", "thisMonth", "thisWeekend"],
  );
});

test("dates of one's own show no preset", () => {
  assert.equal(shown(new Date(2026, 11, 9), "2026-12-10", "2026-12-24", false, "thisMonth"), null);
});
