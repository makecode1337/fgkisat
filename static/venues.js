/* Map venues: the competitions that share one marker on the map.
 * No DOM access, so the same file runs in the browser and in Node tests (tests/js/venues.test.js).
 *
 * Metrix often lists the layouts of one park as separate courses a few dozen metres apart:
 * Puolarmaari's winter and LED courses are 24 m apart. Markers that close overlap until the map
 * is zoomed in almost all the way, so courses under MERGE_WITHIN_KM apart share one venue.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory(require("./core.js"));
  else root.Venues = factory(root.Core);
})(typeof self !== "undefined" ? self : this, function (Core) {
  "use strict";

  const MERGE_WITHIN_KM = 0.1;
  const LAYOUT_SEP = " → "; // Metrix course names read "Park → Layout"
  const UNKNOWN_COURSE = "Rata ei tiedossa";

  const parkName = (c) => (c.course_name || "").split(LAYOUT_SEP)[0].trim();
  const byStart = (a, b) => (a.date_start + (a.start_time || "")).localeCompare(b.date_start + (b.start_time || ""));
  // A tie goes by key, so the result does not depend on the order of the competitions.
  const busiestFirst = (a, b) => b.items.length - a.items.length || a.key.localeCompare(b.key);

  // The park name shared by most competitions of a venue.
  function venueName(items) {
    const counts = new Map();
    for (const c of items) {
      const n = parkName(c);
      if (n) counts.set(n, (counts.get(n) || 0) + 1);
    }
    const best = [...counts].sort((a, b) => b[1] - a[1])[0];
    return best ? best[0] : items[0].location_note || UNKNOWN_COURSE;
  }

  // Competitions sharing coordinates form a spot. Spots under MERGE_WITHIN_KM apart share a venue,
  // also through a spot between them, so which course is the busiest does not change the grouping.
  // A venue keeps the key and position of its busiest spot: Metrix's own coordinates, never a
  // computed midpoint. Venues come busiest first.
  function buildVenues(items) {
    const spots = new Map();
    for (const c of items) {
      if (c.lat == null || c.lng == null) continue;
      const key = `${c.lat.toFixed(4)},${c.lng.toFixed(4)}`;
      if (!spots.has(key)) spots.set(key, { key, lat: c.lat, lng: c.lng, items: [] });
      spots.get(key).items.push(c);
    }
    let groups = [];
    for (const s of spots.values()) {
      const near = groups.filter((g) => g.some((t) => Core.haversineKm(t, s) < MERGE_WITHIN_KM));
      groups = groups.filter((g) => !near.includes(g));
      groups.push([s, ...near.flat()]);
    }
    groups = groups.map((g) => g.sort(busiestFirst)).sort((g, h) => busiestFirst(g[0], h[0]));
    return groups.map(([busiest, ...rest]) => {
      const v = { key: busiest.key, lat: busiest.lat, lng: busiest.lng };
      v.items = [busiest, ...rest].flatMap((s) => s.items).sort(byStart);
      v.name = venueName(v.items);
      v.courses = courseList(v.items, v.name);
      // The courses Metrix names; at least one, as the competitions are held somewhere.
      v.courseCount = Math.max(1, v.courses.filter((k) => k.name).length);
      v.suspicious = v.items.some((c) => c.coords_suspicious);
      // Exact only when Metrix links the competition to a course with coordinates.
      v.approx = v.items.some((c) => c.location_source && c.location_source !== "course_id");
      return v;
    });
  }

  // A course goes by its layout when its park is the venue's own, otherwise by its whole name.
  function courseLabel(c, venueName) {
    const name = c.course_name || "";
    const i = name.indexOf(LAYOUT_SEP);
    return i >= 0 && name.slice(0, i).trim() === venueName ? name.slice(i + LAYOUT_SEP.length) : name;
  }

  // The venue's courses, busiest first. `slot` numbers them for the colours that tell them apart.
  // Competitions whose course Metrix does not name share one entry, "Rata ei tiedossa".
  function courseList(items, venueName) {
    const byName = new Map();
    for (const c of items) {
      const name = c.course_name || "";
      if (!byName.has(name)) byName.set(name, { name, label: name ? courseLabel(c, venueName) : UNKNOWN_COURSE, count: 0 });
      byName.get(name).count++;
    }
    const courses = [...byName.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, "fi"));
    courses.forEach((k, i) => (k.slot = i));
    return courses;
  }

  const courseOf = (venue, c) => venue.courses.find((k) => k.name === (c.course_name || ""));

  // How many courses a group of venues holds, e.g. the venues behind one cluster marker.
  const courseTotal = (venues) => venues.reduce((n, v) => n + v.courseCount, 0);

  // A filter change rebuilds the venues, and a venue's key can change with it, as the key follows
  // the busiest course. So an open venue panel follows its competitions instead: to the venue
  // that now has its selected competition, or else the first one with any of its competitions.
  // null when none of them is shown any more.
  function stillShowing(venues, ids, selectedId) {
    const had = new Set(ids);
    return (
      venues.find((v) => v.items.some((c) => c.id === selectedId)) ||
      venues.find((v) => v.items.some((c) => had.has(c.id))) ||
      null
    );
  }

  return { buildVenues: buildVenues, courseOf: courseOf, courseTotal: courseTotal, stillShowing: stillShowing };
});
