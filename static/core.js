/* Pure data logic for the static site: view building, filtering and series summaries.
 * No DOM access, so the same file runs in the browser and in Node tests.
 *
 * This is a port of app/filters.py and app/geo/distance.py. The Python code is the reference: tests/parity_vectors.py runs it on a set of inputs and
 * tests/js/parity.test.js requires this file to give identical results. Change both sides
 * together.
 *
 * Principle (same as the Python side): never guess. Unknown values stay null and a
 * narrowing filter only keeps competitions whose value is known to match.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Core = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // ---------------------------------------------------------------- helpers

  function cmp(a, b) {
    return a < b ? -1 : a > b ? 1 : 0;
  }

  /** Compare arrays element by element, like Python tuples (false < true). */
  function cmpTuple(a, b) {
    for (let i = 0; i < a.length; i++) {
      const c = cmp(a[i], b[i]);
      if (c) return c;
    }
    return 0;
  }

  /** Sorted unique strings, ordered by code unit like Python's sorted(set(...)). */
  function sortedUnique(values) {
    return Array.from(new Set(values)).sort(cmp);
  }

  /** Days since the epoch for an ISO date, computed in UTC so no time zone can shift the day. */
  function dayNumber(iso) {
    const p = iso.split("-");
    return Date.UTC(Number(p[0]), Number(p[1]) - 1, Number(p[2])) / 86400000;
  }

  /**
   * Round to one decimal on the exact value of the double. Same as Python's round(x, 1)
   * except for exact ties (x.x5 exactly representable, e.g. 12.25): Python rounds those
   * to even, this rounds up. A great-circle distance does not land on one in practice.
   */
  function round1(x) {
    return Number(x.toFixed(1));
  }

  // --------------------------------------------------------------- distance

  const EARTH_RADIUS_KM = 6371.0088; // mean Earth radius (IUGG)

  function validPoint(p) {
    return (
      p != null && typeof p.lat === "number" && typeof p.lng === "number" &&
      p.lat >= -90 && p.lat <= 90 && p.lng >= -180 && p.lng <= 180
    );
  }

  function haversineKm(a, b) {
    const rad = Math.PI / 180;
    const lat1 = a.lat * rad;
    const lat2 = b.lat * rad;
    const dlat = lat2 - lat1;
    const dlng = (b.lng - a.lng) * rad;
    const h = Math.sin(dlat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dlng / 2) ** 2;
    return 2 * EARTH_RADIUS_KM * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  // ------------------------------------------------------------------ views

  /** Local calendar day of a Date as YYYY-MM-DD. */
  function isoDay(dt) {
    const pad = (n) => String(n).padStart(2, "0");
    return dt.getFullYear() + "-" + pad(dt.getMonth() + 1) + "-" + pad(dt.getDate());
  }

  // Rough bounding box of Finland incl. Åland; used only to flag suspicious coordinates.
  const FINLAND_BBOX = [59.3, 70.2, 19.0, 31.7]; // lat_min, lat_max, lng_min, lng_max

  /**
   * Earliest and latest moment (ms) of a registration bound; null for an open end. A bound is
   * exact ("2027-04-15T18:00:00+03:00") or the interval it certainly lies in
   * ("earliest/latest", ".." for an open end), as app/metrix/api.py writes it.
   */
  function boundRange(bound) {
    const i = bound.indexOf("/");
    const first = i < 0 ? bound : bound.slice(0, i);
    const last = i < 0 ? bound : bound.slice(i + 1);
    return [first === ".." ? null : Date.parse(first), last === ".." ? null : Date.parse(last)];
  }

  /**
   * now: Date. Returns open | not_yet_open | closed | unknown, where unknown means that
   * Metrix has no registration period for the competition, or that the status cannot be
   * told right now because a bound is known only roughly (e.g. a day without a time).
   */
  function registrationStatus(row, now) {
    const start = row.reg_start;
    const end = row.reg_end;
    if (!start && !end) return "unknown";
    const t = now.getTime();
    const [sFirst, sLast] = start ? boundRange(start) : [null, null];
    const [eFirst, eLast] = end ? boundRange(end) : [null, null];
    if (sFirst !== null && t < sFirst) return "not_yet_open";
    if (eLast !== null && t > eLast) return "closed";
    // Metrix omits a bound when it is not restricted (e.g. only an end time). A bound known
    // only roughly says nothing while `now` is within its interval.
    const opened = !start || (sLast !== null && t >= sLast);
    const stillOpen = !end || (eFirst !== null && t <= eFirst);
    return opened && stillOpen ? "open" : "unknown";
  }

  /**
   * For a competition whose status is "unknown" although it has registration bounds: the
   * bound that leaves it open right now, "start" or "end" (null when it has no bounds).
   * The page shows that bound's day next to "Ei tiedossa". For display only: app/filters.py
   * has no counterpart, and no status or filter depends on it.
   */
  function undecidedBound(row, now) {
    if (!row.reg_start && !row.reg_end) return null;
    if (row.reg_start) {
      const last = boundRange(row.reg_start)[1];
      if (last === null || now.getTime() < last) return "start";
    }
    return row.reg_end ? "end" : null;
  }

  function durationDays(row) {
    if (!row.date_start || !row.date_end) return null;
    const d1 = dayNumber(row.date_start);
    const d2 = dayNumber(row.date_end);
    if (d2 < d1) return null;
    return d2 - d1 + 1;
  }

  /**
   * Build the view object the UI renders from one exported competition row.
   *
   * row:  one item of competitions.json `competitions`
   * now:  Date; registration status depends on it
   * home: {lat, lng} or null
   * meta: {metrix_base_url} from competitions.json
   *
   * Distances are straight-line only; there is no routing in the static site.
   */
  function buildView(row, now, home, meta) {
    const hasCoords = row.lat != null && row.lng != null;
    let dist = null;
    let kind = null;
    if (home && hasCoords) {
      const dest = { lat: row.lat, lng: row.lng };
      // Coordinates outside the valid range cannot be measured; the distance stays unknown.
      if (validPoint(home) && validPoint(dest)) {
        dist = haversineKm(home, dest);
        kind = "straight_line";
      }
    }
    const suspicious =
      hasCoords &&
      !(row.lat >= FINLAND_BBOX[0] && row.lat <= FINLAND_BBOX[1] && row.lng >= FINLAND_BBOX[2] && row.lng <= FINLAND_BBOX[3]);
    const baseUrl = (meta && meta.metrix_base_url) || "https://discgolfmetrix.com";
    const rounded = dist === null ? null : round1(dist);

    return {
      id: row.id,
      name: row.name,
      parent_name: row.parent_name == null ? null : row.parent_name,
      date_start: row.date_start,
      date_end: row.date_end == null ? null : row.date_end,
      start_time: row.start_time == null ? null : row.start_time,
      duration_days: durationDays(row),
      course_name: row.course_name == null ? null : row.course_name,
      lat: row.lat == null ? null : row.lat,
      lng: row.lng == null ? null : row.lng,
      location_source: row.lat != null ? row.location_source || null : null,
      location_note: row.location_note == null ? null : row.location_note,
      comment: row.comment == null ? null : row.comment,
      registration_status: registrationStatus(row, now),
      reg_start: row.reg_start == null ? null : row.reg_start,
      reg_end: row.reg_end == null ? null : row.reg_end,
      registered_players: row.registered_players == null ? null : row.registered_players,
      pdga_tier: row.pdga_tier == null ? null : row.pdga_tier,
      hidden_reason: row.hidden_reason == null ? null : row.hidden_reason,
      coords_suspicious: suspicious,
      distance_km: rounded,
      distance_kind: kind,
      drive_minutes: null,
      straight_km: rounded,
      warnings: row.warnings || [],
      url: baseUrl + "/" + row.id,
    };
  }

  /** True if any day of the competition is a Saturday or Sunday. */
  function touchesWeekend(v) {
    const d1 = dayNumber(v.date_start);
    let d2 = v.date_end ? dayNumber(v.date_end) : d1;
    if (d2 < d1) d2 = d1;
    if (d2 - d1 >= 6) return true;
    for (let d = d1; d <= d2; d++) {
      const wd = new Date(d * 86400000).getUTCDay(); // 0 = Sunday, 6 = Saturday
      if (wd === 0 || wd === 6) return true;
    }
    return false;
  }

  // ---------------------------------------------------------------- filters

  const DEFAULT_CRITERIA = {
    date_from: null, // ISO date; filters by the competition's START date
    date_to: null,
    min_days: null,
    max_days: null,
    max_km: null,
    registration: "any", // open | not_open | any
    include_hidden: false,
    series: null,
    weekends_only: false,
  };

  /**
   * Returns {items, excluded_unknown, total_before_filters}. Competitions dropped because
   * a value is unknown are counted in excluded_unknown so the UI can say so.
   */
  function applyFilters(views, criteria) {
    const c = Object.assign({}, DEFAULT_CRITERIA, criteria);
    const unknown = { registration: 0, duration: 0, distance: 0 };
    const out = [];

    for (const v of views) {
      if (v.hidden_reason && !c.include_hidden) continue;
      if (c.series != null && v.parent_name !== c.series) continue;
      if (c.date_from && v.date_start < c.date_from) continue;
      if (c.date_to && v.date_start > c.date_to) continue;
      if (c.weekends_only && !touchesWeekend(v)) continue;

      if (c.min_days != null || c.max_days != null) {
        if (v.duration_days === null) {
          unknown.duration++;
          continue;
        }
        if (c.min_days != null && v.duration_days < c.min_days) continue;
        if (c.max_days != null && v.duration_days > c.max_days) continue;
      }

      if (c.max_km != null) {
        if (v.distance_km === null) {
          unknown.distance++;
          continue;
        }
        if (v.distance_km > c.max_km) continue;
      }

      if (c.registration !== "any") {
        const st = v.registration_status;
        if (st === "unknown") {
          unknown.registration++;
          continue;
        }
        if (c.registration === "open" && st !== "open") continue;
        if (c.registration === "not_open" && st === "open") continue;
      }

      out.push(v);
    }

    // Known distances first (nearest first), then by date and start time.
    const key = (v) => [v.distance_km === null, v.distance_km || 0, v.date_start, v.start_time || ""];
    out.sort((a, b) => cmpTuple(key(a), key(b)));
    return { items: out, excluded_unknown: unknown, total_before_filters: views.length };
  }

  /**
   * Group filtered competitions by series (parent name).
   * parents: {parent name: {id, url}} for hidden series parent rows, used for links.
   */
  function summarizeSeries(items, parents) {
    const groups = new Map();
    for (const v of items) {
      if (!v.parent_name) continue;
      if (!groups.has(v.parent_name)) groups.set(v.parent_name, []);
      groups.get(v.parent_name).push(v);
    }
    const out = [];
    for (const [name, group] of groups) {
      const evKey = (v) => [v.date_start, v.start_time || ""];
      const evs = group.slice().sort((a, b) => cmpTuple(evKey(a), evKey(b)));
      const dists = evs.filter((v) => v.distance_km !== null).map((v) => v.distance_km);
      const venues = sortedUnique(evs.filter((v) => v.course_name).map((v) => v.course_name.split(" → ")[0]));
      const p = (parents && Object.prototype.hasOwnProperty.call(parents, name) && parents[name]) || {};
      const last = evs[evs.length - 1];
      out.push({
        name: name,
        parent_id: p.id == null ? null : p.id,
        url: p.url == null ? null : p.url,
        count: evs.length,
        first_date: evs[0].date_start,
        last_date: last.date_end || last.date_start,
        next: {
          id: evs[0].id, date_start: evs[0].date_start, name: evs[0].name,
          registration_status: evs[0].registration_status,
        },
        nearest_km: dists.length ? Math.min.apply(null, dists) : null,
        venues: venues,
        unlocated: evs.filter((v) => v.lat === null).length,
        event_ids: evs.map((v) => v.id),
      });
    }
    const key = (g) => [g.nearest_km === null, g.nearest_km || 0, g.first_date];
    out.sort((a, b) => cmpTuple(key(a), key(b)));
    return out;
  }

  return {
    haversineKm: haversineKm,
    validPoint: validPoint,
    isoDay: isoDay,
    boundRange: boundRange,
    registrationStatus: registrationStatus,
    undecidedBound: undecidedBound,
    durationDays: durationDays,
    touchesWeekend: touchesWeekend,
    buildView: buildView,
    applyFilters: applyFilters,
    summarizeSeries: summarizeSeries,
    DEFAULT_CRITERIA: DEFAULT_CRITERIA,
  };
});
