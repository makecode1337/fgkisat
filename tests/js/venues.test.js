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
