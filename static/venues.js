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
  // Exact only when Metrix links the competition to a course with coordinates.
  const isApprox = (c) => !!c.location_source && c.location_source !== "course_id";
  // The spot a venue's marker stands at comes first: Metrix's own coordinates before approximate
  // ones, then the busiest. A tie goes by key, so the result does not depend on the input order.
  const markerFirst = (a, b) => b.exact - a.exact || b.items.length - a.items.length || a.key.localeCompare(b.key);

  // The park name most of these competitions share (the earliest one's on a tie), or "".
  function commonPark(items) {
    const counts = new Map();
    for (const c of items) {
      const n = parkName(c);
      if (n) counts.set(n, (counts.get(n) || 0) + 1);
    }
    const best = [...counts].sort((a, b) => b[1] - a[1])[0];
    return best ? best[0] : "";
  }

  // Competitions sharing coordinates form a spot. Spots under MERGE_WITHIN_KM apart share a venue,
  // also through a spot between them, so which course is the busiest does not change the grouping.
  // The marker stands at one spot of the venue, never at a computed midpoint: the busiest one with
  // Metrix's own coordinates, or the busiest one if none has them. The venue takes that spot's key
  // and is named after its park. Venues come busiest first.
  function buildVenues(items) {
    const spots = new Map();
    for (const c of items) {
      if (c.lat == null || c.lng == null) continue;
      const key = `${c.lat.toFixed(4)},${c.lng.toFixed(4)}`;
      if (!spots.has(key)) spots.set(key, { key, lat: c.lat, lng: c.lng, exact: false, items: [] });
      const s = spots.get(key);
      if (!s.exact && !isApprox(c)) Object.assign(s, { lat: c.lat, lng: c.lng, exact: true });
      s.items.push(c);
    }
    let groups = [];
    for (const s of spots.values()) {
      const near = groups.filter((g) => g.some((t) => Core.haversineKm(t, s) < MERGE_WITHIN_KM));
      groups = groups.filter((g) => !near.includes(g));
      groups.push([s, ...near.flat()]);
    }
    const venues = groups.map((g) => {
      const [marked] = g.sort(markerFirst);
      const v = { key: marked.key, lat: marked.lat, lng: marked.lng, approx: !marked.exact };
      v.items = g.flatMap((s) => s.items).sort(byStart);
      const park = commonPark([...marked.items].sort(byStart)) || commonPark(v.items);
      v.name = park || v.items[0].location_note || UNKNOWN_COURSE;
      v.courses = courseList(v.items, v.name);
      // The courses Metrix names; at least one, as the competitions are held somewhere.
      v.courseCount = Math.max(1, v.courses.filter((k) => k.name).length);
      v.suspicious = v.items.some((c) => c.coords_suspicious);
      return v;
    });
    return venues.sort((a, b) => b.items.length - a.items.length || a.key.localeCompare(b.key));
  }

  // A course goes by its layout when its park is the venue's own, otherwise by its whole name.
  function courseLabel(c, ownPark) {
    const name = c.course_name || "";
    const i = name.indexOf(LAYOUT_SEP);
    return i >= 0 && parkName(c) === ownPark ? name.slice(i + LAYOUT_SEP.length) : name;
  }

  // The venue's courses, busiest first. `slot` numbers them for the colours that tell them apart.
  // Competitions whose course Metrix does not name share one entry, "Rata ei tiedossa".
  function courseList(items, ownPark) {
    const byName = new Map();
    for (const c of items) {
      const name = c.course_name || "";
      if (!byName.has(name)) byName.set(name, { name, label: name ? courseLabel(c, ownPark) : UNKNOWN_COURSE, count: 0 });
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
  // the course its marker stands at. So an open venue panel follows its competitions instead: to
  // the venue that now has its selected competition, or else the first one with any of its
  // competitions. null when none of them is shown any more.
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
