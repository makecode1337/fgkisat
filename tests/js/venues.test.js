// Map venues (static/venues.js): competitions whose courses sit at practically the same spot
// share one marker. The positions are real course coordinates from Metrix (2026-12-07).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const Venues = require(path.join(__dirname, "..", "..", "static", "venues.js"));

// Two layouts of one park, 24 m apart.
const PUOLARMAARI_WINTER = { lat: 60.17643303464982, lng: 24.69814383050172 };
const PUOLARMAARI_LED = { lat: 60.17656769028531, lng: 24.697806262335774 };

let nextId = 1;
function comp(pos, courseName, dateStart) {
  return {
    id: nextId++,
    lat: pos.lat,
    lng: pos.lng,
    course_name: courseName,
    date_start: dateStart,
    start_time: null,
    location_source: "course_id",
  };
}

test("competitions on courses under 100 m apart share one venue at the busier course", () => {
  const winter = "Puolarmaarin frisbeegolfrata → Puolarmaarin frisbeegolfrata talvi";
  const led = "Puolarmaarin frisbeegolfrata → Puolarmaarin LED-rata";
  const venues = Venues.buildVenues([
    comp(PUOLARMAARI_LED, led, "2026-12-20"),
    comp(PUOLARMAARI_WINTER, winter, "2026-12-13"),
    comp(PUOLARMAARI_WINTER, winter, "2026-12-27"),
  ]);
  assert.equal(venues.length, 1);
  const [v] = venues;
  assert.equal(v.name, "Puolarmaarin frisbeegolfrata");
  assert.deepEqual([v.lat, v.lng], [PUOLARMAARI_WINTER.lat, PUOLARMAARI_WINTER.lng]);
  assert.deepEqual(v.items.map((c) => c.date_start), ["2026-12-13", "2026-12-20", "2026-12-27"]);
  assert.equal(v.courses.length, 2);
});

test("a venue lists its courses busiest first, each with its label, count and colour slot", () => {
  const winter = "Puolarmaarin frisbeegolfrata → Puolarmaarin frisbeegolfrata talvi";
  const led = "Puolarmaarin frisbeegolfrata → Puolarmaarin LED-rata";
  const ledComp = comp(PUOLARMAARI_LED, led, "2026-12-20");
  const [v] = Venues.buildVenues([
    ledComp,
    comp(PUOLARMAARI_WINTER, winter, "2026-12-13"),
    comp(PUOLARMAARI_WINTER, winter, "2026-12-27"),
  ]);
  assert.deepEqual(
    v.courses.map((k) => [k.label, k.count, k.slot]),
    [
      ["Puolarmaarin frisbeegolfrata talvi", 2, 0],
      ["Puolarmaarin LED-rata", 1, 1],
    ],
  );
  assert.equal(Venues.courseOf(v, ledComp).slot, 1);
});

test("courses under 100 m apart share a venue whatever their names, named after the busiest", () => {
  // KIPPIS DiscGolfPark: Metrix lists its Pro, Am and Inter courses 23–38 m apart.
  const am = { lat: 61.21200794594201, lng: 26.051782183349133 };
  const inter = { lat: 61.21193161296097, lng: 26.052204443432544 };
  const pro = { lat: 61.212213159569885, lng: 26.05180263519287 };
  const venues = Venues.buildVenues([
    comp(pro, "KIPPIS Pro DiscGolfPark → Long (2026)", "2027-05-01"),
    comp(inter, "KIPPIS Inter DiscGolfPark (2026) → Inter", "2027-05-02"),
    comp(am, "KIPPIS Am DiscGolfPark → Short (2026)", "2027-05-03"),
    comp(am, "KIPPIS Am DiscGolfPark → Long (2026)", "2027-05-04"),
  ]);
  assert.equal(venues.length, 1);
  assert.equal(venues[0].name, "KIPPIS Am DiscGolfPark");
  assert.equal(venues[0].items.length, 4);
  assert.equal(venues[0].courses.length, 4);
});

test("courses 150 m apart keep their own venues", () => {
  const north = { lat: PUOLARMAARI_WINTER.lat + 0.00135, lng: PUOLARMAARI_WINTER.lng }; // 150 m north
  const venues = Venues.buildVenues([
    comp(PUOLARMAARI_WINTER, "Puolarmaarin frisbeegolfrata → Puolarmaarin frisbeegolfrata talvi", "2026-12-13"),
    comp(north, "Toinen rata → Pääreitti", "2026-12-14"),
  ]);
  assert.equal(venues.length, 2);
});

test("courses 99 m apart share a venue and courses 101 m apart do not", () => {
  const north = (dLat) => ({ lat: PUOLARMAARI_WINTER.lat + dLat, lng: PUOLARMAARI_WINTER.lng });
  const venueCount = (dLat) =>
    Venues.buildVenues([
      comp(PUOLARMAARI_WINTER, "Puolarmaarin frisbeegolfrata → Puolarmaarin frisbeegolfrata talvi", "2026-12-13"),
      comp(north(dLat), "Toinen rata → Pääreitti", "2026-12-14"),
    ]).length;
  assert.deepEqual([venueCount(0.00089), venueCount(0.000909)], [1, 2]); // 99 m and 101 m north
});

test("courses in a row under 100 m apart share a venue, though the ends are farther apart", () => {
  // 90 m between neighbours and 180 m between the ends; the busiest course is at one end.
  const a = { lat: 60.2, lng: 24.7 };
  const b = { lat: 60.20081, lng: 24.7 }; // 90 m north of a
  const c = { lat: 60.20162, lng: 24.7 }; // 90 m north of b
  const venues = Venues.buildVenues([
    comp(a, "Rata → A", "2026-12-13"),
    comp(a, "Rata → A", "2026-12-14"),
    comp(a, "Rata → A", "2026-12-15"),
    comp(b, "Rata → B", "2026-12-16"),
    comp(c, "Rata → C", "2026-12-17"),
  ]);
  assert.deepEqual(venues.map((v) => [v.items.length, v.lat]), [[5, 60.2]]);
});

test("a venue is named after the course its marker stands at, also when two courses tie", () => {
  const pro = { lat: 61.2, lng: 26.0 };
  const am = { lat: 61.20027, lng: 26.0 }; // 30 m north; Am's competitions come first
  const [v] = Venues.buildVenues([
    comp(am, "Am Park → Long", "2026-12-12"),
    comp(am, "Am Park → Short", "2026-12-13"),
    comp(pro, "Pro Park → Long", "2026-12-20"),
    comp(pro, "Pro Park → Short", "2026-12-21"),
  ]);
  assert.deepEqual([v.name, v.lat], ["Pro Park", 61.2]);
});

test("a venue stands at Metrix's own coordinates when a course has them, though an approximate one is busier", () => {
  const exact = { lat: 61.2, lng: 26.0 };
  const guessed = { lat: 61.20036, lng: 26.0 }; // 40 m north, placed from the course's name
  const approx = (pos, name, day) => ({ ...comp(pos, name, day), location_source: "nominatim" });
  const [v] = Venues.buildVenues([
    comp(exact, "Metrix Park → Long", "2026-12-12"),
    approx(guessed, "Nimetty Puisto → Rata", "2026-12-13"),
    approx(guessed, "Nimetty Puisto → Rata", "2026-12-14"),
  ]);
  assert.deepEqual([v.lat, v.name, v.approx], [61.2, "Metrix Park", false]);
  const [onlyGuessed] = Venues.buildVenues([approx(guessed, "Nimetty Puisto → Rata", "2026-12-13")]);
  assert.equal(onlyGuessed.approx, true);
});

test("a competition without coordinates gets no venue", () => {
  assert.deepEqual(Venues.buildVenues([comp({ lat: null, lng: null }, "Rata → Reitti", "2026-12-13")]), []);
});

test("a course goes by its layout when its park is the venue's, otherwise by its whole name", () => {
  const am = { lat: 61.21200794594201, lng: 26.051782183349133 };
  const pro = { lat: 61.212213159569885, lng: 26.05180263519287 };
  const [v] = Venues.buildVenues([
    comp(am, "KIPPIS Am DiscGolfPark → Short (2026)", "2027-05-01"),
    comp(am, "KIPPIS Am DiscGolfPark → Short (2026)", "2027-05-08"),
    comp(pro, "KIPPIS Pro DiscGolfPark → Long (2026)", "2027-05-02"),
  ]);
  assert.equal(v.name, "KIPPIS Am DiscGolfPark");
  assert.deepEqual(
    v.courses.map((k) => k.label),
    ["Short (2026)", "KIPPIS Pro DiscGolfPark → Long (2026)"],
  );
});

test("a competition whose course Metrix does not name is on an unknown course, not on one of its own", () => {
  const winter = "Puolarmaarin frisbeegolfrata → Puolarmaarin frisbeegolfrata talvi";
  const [v] = Venues.buildVenues([
    comp(PUOLARMAARI_WINTER, winter, "2026-12-13"),
    comp(PUOLARMAARI_WINTER, winter, "2026-12-20"),
    comp(PUOLARMAARI_LED, "", "2026-12-27"),
  ]);
  assert.deepEqual(
    v.courses.map((k) => [k.label, k.count]),
    [
      ["Puolarmaarin frisbeegolfrata talvi", 2],
      ["Rata ei tiedossa", 1],
    ],
  );
  assert.equal(v.courseCount, 1);
});

test("a group of venues counts the courses in them, not the venues", () => {
  const venues = Venues.buildVenues([
    comp(PUOLARMAARI_WINTER, "Puolarmaarin frisbeegolfrata → Puolarmaarin frisbeegolfrata talvi", "2026-12-13"),
    comp(PUOLARMAARI_LED, "Puolarmaarin frisbeegolfrata → Puolarmaarin LED-rata", "2026-12-20"),
    comp({ lat: 60.3, lng: 24.9 }, "Toinen rata → Pääreitti", "2026-12-14"),
  ]);
  assert.deepEqual([venues.length, Venues.courseTotal(venues)], [2, 3]);
});

test("a venue counts the courses Metrix names", () => {
  const am = { lat: 61.21200794594201, lng: 26.051782183349133 };
  const pro = { lat: 61.212213159569885, lng: 26.05180263519287 };
  const count = (...items) => Venues.buildVenues(items)[0].courseCount;
  assert.deepEqual(
    [
      count(comp(am, "KIPPIS Am DiscGolfPark → Short (2026)", "2027-05-01"), comp(pro, "KIPPIS Pro DiscGolfPark → Long (2026)", "2027-05-02")),
      count(comp(am, "KIPPIS Am DiscGolfPark → Short (2026)", "2027-05-01"), comp(am, "KIPPIS Am DiscGolfPark → Short (2026)", "2027-05-08")),
      count(comp(am, "", "2027-05-01")), // Metrix names no course: still one place
    ],
    [2, 1, 1],
  );
});

// A filter change rebuilds the venues; an open venue panel follows its competitions.
const WINTER = "Puolarmaarin frisbeegolfrata → Puolarmaarin frisbeegolfrata talvi";
const LED = "Puolarmaarin frisbeegolfrata → Puolarmaarin LED-rata";

test("an open venue is followed by its selected competition when its busiest course changes", () => {
  const w1 = comp(PUOLARMAARI_WINTER, WINTER, "2026-12-13");
  const w2 = comp(PUOLARMAARI_WINTER, WINTER, "2026-12-27");
  const w3 = comp(PUOLARMAARI_WINTER, WINTER, "2027-01-03");
  const l1 = comp(PUOLARMAARI_LED, LED, "2026-12-20");
  const l2 = comp(PUOLARMAARI_LED, LED, "2027-01-10");
  const [open] = Venues.buildVenues([w1, w2, w3, l1, l2]);
  // A date filter leaves the LED course the busier one, so the venue's key changes.
  const after = Venues.buildVenues([w1, l1, l2]);
  assert.deepEqual([open.key, after[0].key], ["60.1764,24.6981", "60.1766,24.6978"]);
  assert.equal(Venues.stillShowing(after, open.items.map((c) => c.id), l1.id), after[0]);
});

test("with its selected competition filtered out, an open venue is followed by its other competitions", () => {
  const w1 = comp(PUOLARMAARI_WINTER, WINTER, "2026-12-13");
  const w2 = comp(PUOLARMAARI_WINTER, WINTER, "2026-12-27");
  const l1 = comp(PUOLARMAARI_LED, LED, "2026-12-20");
  const [open] = Venues.buildVenues([w1, w2, l1]);
  const after = Venues.buildVenues([w1, l1]);
  assert.equal(Venues.stillShowing(after, open.items.map((c) => c.id), w2.id), after[0]);
});

test("when an open venue splits in two, it is followed by its selected competition", () => {
  // Three spots in a row, 80 m apart: the middle one holds the ends together, 160 m apart.
  const x = { lat: 60.2, lng: 24.7 };
  const y = { lat: 60.20072, lng: 24.7 }; // 80 m north of x
  const z = { lat: 60.20144, lng: 24.7 }; // 80 m north of y, 160 m from x
  const y1 = comp(y, "Rata → Y", "2026-12-13");
  const x1 = comp(x, "Rata → X", "2026-12-16");
  const x2 = comp(x, "Rata → X", "2026-12-17");
  const z1 = comp(z, "Rata → Z", "2026-12-18");
  const before = Venues.buildVenues([y1, x1, x2, z1]);
  // A filter drops the middle spot's competition.
  const after = Venues.buildVenues([x1, x2, z1]);
  assert.deepEqual([before.length, after.map((v) => v.items.length)], [1, [2, 1]]);
  assert.equal(Venues.stillShowing(after, before[0].items.map((c) => c.id), z1.id), after[1]);
});

test("an open venue none of whose competitions is shown any more is not followed", () => {
  const w1 = comp(PUOLARMAARI_WINTER, WINTER, "2026-12-13");
  const elsewhere = comp({ lat: 61.5, lng: 23.8 }, "Toinen rata → Pääreitti", "2026-12-14");
  const [open] = Venues.buildVenues([w1]);
  const after = Venues.buildVenues([elsewhere]);
  assert.equal(Venues.stillShowing(after, open.items.map((c) => c.id), w1.id), null);
});
