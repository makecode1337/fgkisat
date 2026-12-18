// Navigation in the venue panel on a narrow screen (static/panel-nav.js): a course first, then its
// competitions, then one competition. The venues come from static/venues.js, built from the two
// courses of Puolarmaari, 24 m apart (real course coordinates from Metrix, as in venues.test.js).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const Venues = require(path.join(__dirname, "..", "..", "static", "venues.js"));
const PanelNav = require(path.join(__dirname, "..", "..", "static", "panel-nav.js"));

const WINTER_SPOT = { lat: 60.17643303464982, lng: 24.69814383050172 };
const LED_SPOT = { lat: 60.17656769028531, lng: 24.697806262335774 };
const WINTER = "Puolarmaarin frisbeegolfrata → Puolarmaarin frisbeegolfrata talvi";
const LED = "Puolarmaarin frisbeegolfrata → Puolarmaarin LED-rata";

let nextId = 1;
// A competition on a course; null for one whose course Metrix does not name.
function comp(courseName, dateStart) {
  const spot = courseName === LED ? LED_SPOT : WINTER_SPOT;
  return { id: nextId++, ...spot, course_name: courseName, date_start: dateStart, start_time: null, location_source: "course_id" };
}

// The one venue the competitions make up.
function venue(...comps) {
  const venues = Venues.buildVenues(comps);
  assert.equal(venues.length, 1);
  return venues[0];
}

test("a venue with one competition opens on that competition", () => {
  const c = comp(WINTER, "2026-12-20");
  assert.deepEqual(PanelNav.start(venue(c)), [{ level: "detail", id: c.id }]);
});

test("a venue with one course and several competitions opens on the list of all its competitions", () => {
  const v = venue(comp(WINTER, "2026-12-13"), comp(WINTER, "2026-12-20"));
  assert.deepEqual(PanelNav.start(v), [{ level: "list", course: PanelNav.ALL }]);
});

test("a venue with several courses opens on the choice of a course", () => {
  const v = venue(comp(WINTER, "2026-12-13"), comp(LED, "2026-12-20"));
  assert.deepEqual(PanelNav.start(v), [{ level: "courses" }]);
});

test("choosing a course with several competitions opens the list of that course", () => {
  const v = venue(comp(WINTER, "2026-12-13"), comp(WINTER, "2026-12-27"), comp(LED, "2026-12-20"));
  assert.deepEqual(PanelNav.chooseCourse(v, [{ level: "courses" }], WINTER), [
    { level: "courses" },
    { level: "list", course: WINTER },
  ]);
});

test("choosing a course with one competition opens that competition", () => {
  const led = comp(LED, "2026-12-20");
  const v = venue(comp(WINTER, "2026-12-13"), comp(WINTER, "2026-12-27"), led);
  assert.deepEqual(PanelNav.chooseCourse(v, [{ level: "courses" }], LED), [
    { level: "courses" },
    { level: "detail", id: led.id },
  ]);
});

test("the list of a course holds its competitions in order of start", () => {
  const late = comp(WINTER, "2026-12-27");
  const early = comp(WINTER, "2026-12-13");
  const v = venue(late, comp(LED, "2026-12-20"), early);
  assert.deepEqual(
    PanelNav.listItems(v, WINTER).map((c) => c.id),
    [early.id, late.id],
  );
});

test("all competitions open as one list of the whole venue in order of start", () => {
  const late = comp(WINTER, "2026-12-27");
  const led = comp(LED, "2026-12-20");
  const early = comp(WINTER, "2026-12-13");
  const v = venue(late, led, early);
  const stack = PanelNav.chooseAll([{ level: "courses" }]);
  assert.deepEqual(stack, [{ level: "courses" }, { level: "list", course: PanelNav.ALL }]);
  assert.deepEqual(
    PanelNav.listItems(v, stack[1].course).map((c) => c.id),
    [early.id, led.id, late.id],
  );
});

test("competitions whose course Metrix does not name are a course of their own", () => {
  const unnamed = [comp(null, "2026-12-13"), comp(null, "2026-12-27")];
  const v = venue(comp(WINTER, "2026-12-20"), ...unnamed);
  assert.deepEqual(PanelNav.start(v), [{ level: "courses" }]);
  assert.deepEqual(
    PanelNav.listItems(v, "").map((c) => c.id),
    unnamed.map((c) => c.id),
  );
});

test("back from a competition returns to the list it was picked from", () => {
  const c = comp(LED, "2026-12-20");
  const list = PanelNav.chooseAll([{ level: "courses" }]);
  const picked = PanelNav.pick(list, c.id);
  assert.deepEqual(picked, [...list, { level: "detail", id: c.id }]);
  assert.deepEqual(PanelNav.back(picked), list);
});

test("back from the first level leaves nothing to show, which closes the panel", () => {
  assert.deepEqual(PanelNav.back([{ level: "courses" }]), []);
});

test("a competition opened from the results shows on top of its course's list and the courses", () => {
  const c = comp(WINTER, "2026-12-27");
  const v = venue(comp(WINTER, "2026-12-13"), c, comp(LED, "2026-12-20"));
  assert.deepEqual(PanelNav.startAt(v, c.id), [
    { level: "courses" },
    { level: "list", course: WINTER },
    { level: "detail", id: c.id },
  ]);
});

test("a competition opened from the results, alone on its course, shows on top of the courses", () => {
  const led = comp(LED, "2026-12-20");
  const v = venue(comp(WINTER, "2026-12-13"), comp(WINTER, "2026-12-27"), led);
  assert.deepEqual(PanelNav.startAt(v, led.id), [{ level: "courses" }, { level: "detail", id: led.id }]);
});

test("a competition opened from the results at a venue of one course shows on top of the venue's list", () => {
  const c = comp(WINTER, "2026-12-27");
  const v = venue(comp(WINTER, "2026-12-13"), c);
  assert.deepEqual(PanelNav.startAt(v, c.id), [
    { level: "list", course: PanelNav.ALL },
    { level: "detail", id: c.id },
  ]);
});

test("a course to choose tells how many competitions it has and which comes next", () => {
  const late = comp(WINTER, "2026-12-27");
  const led = comp(LED, "2026-12-20");
  const early = comp(WINTER, "2026-12-13");
  const v = venue(late, led, early);
  assert.deepEqual(
    PanelNav.courseRows(v).map((r) => [r.name, r.label, r.count, r.next.id]),
    [
      [WINTER, "Puolarmaarin frisbeegolfrata talvi", 2, early.id],
      [LED, "Puolarmaarin LED-rata", 1, led.id],
    ],
  );
});

const SUMMER = "Puolarmaarin frisbeegolfrata → Kesä"; // a third course, for the data changes below

test("after the data changes, the levels whose course and competition still show stay", () => {
  const c = comp(WINTER, "2026-12-27");
  const comps = [comp(WINTER, "2026-12-13"), c, comp(LED, "2026-12-20")];
  const stack = PanelNav.startAt(venue(...comps), c.id);
  const after = venue(...comps, comp(LED, "2027-01-03"));
  assert.deepEqual(PanelNav.keep(after, stack), stack);
});

test("after the data changes, a competition no longer shown leaves its course's list on top", () => {
  const gone = comp(LED, "2027-01-03");
  const comps = [comp(WINTER, "2026-12-13"), comp(LED, "2026-12-20"), comp(LED, "2026-12-27")];
  const stack = PanelNav.startAt(venue(...comps, gone), gone.id);
  assert.deepEqual(PanelNav.keep(venue(...comps), stack), [{ level: "courses" }, { level: "list", course: LED }]);
});

test("after the data changes, a course no longer shown leaves the choice of a course on top", () => {
  const comps = [comp(WINTER, "2026-12-13"), comp(SUMMER, "2026-12-27")];
  const led = [comp(LED, "2026-12-20"), comp(LED, "2027-01-03")];
  const stack = PanelNav.chooseCourse(venue(...comps, ...led), [{ level: "courses" }], LED);
  assert.deepEqual(PanelNav.keep(venue(...comps), stack), [{ level: "courses" }]);
});

test("after the data changes, a venue left with one course opens as from its marker", () => {
  const winter = [comp(WINTER, "2026-12-13"), comp(WINTER, "2026-12-27")];
  const led = [comp(LED, "2026-12-20"), comp(LED, "2027-01-03")];
  const stack = PanelNav.startAt(venue(...winter, ...led), led[0].id);
  assert.deepEqual(PanelNav.keep(venue(...winter), stack), [{ level: "list", course: PanelNav.ALL }]);
});
