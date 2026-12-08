/* In-browser replacement for the server API, used by the static site.
 *
 * app.js keeps calling api("/api/…"); in static mode those calls land here instead of
 * going over the network. Competition data comes from one JSON file (written by
 * `python -m app.export`), and the viewer's own location lives in this browser's
 * localStorage only. Filtering is computed by core.js.
 *
 * The only requests that leave the browser are the data file itself and, when the user
 * runs an address search, one query to Nominatim.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory(require("./core.js"));
  else root.LocalApi = factory(root.Core);
})(typeof self !== "undefined" ? self : this, function (Core) {
  "use strict";

  // The data file version this page reads (app/export.py). 3: registration bounds may be
  // intervals, which core.js reads; any other version is refused rather than misread.
  const SCHEMA_VERSION = 3;
  const HOME_KEY = "dgm.home";
  // Earlier versions stored a player profile (rating, birth year, gender) under this key.
  // It is no longer used, so it is removed from the browser on the first request.
  const LEGACY_PROFILE_KEY = "dgm.profile";
  const MIN_RELOAD_MS = 10 * 60 * 1000; // how often an open tab re-checks the data file
  const FETCH_TIMEOUT_MS = 20 * 1000;
  const STALE_MS = 24 * 3600 * 1000; // the export job runs every few hours; older means it is failing

  // Used when the browser blocks localStorage (e.g. private mode): settings last for the visit.
  const memory = new Map();
  const memoryStorage = {
    getItem: (k) => (memory.has(k) ? memory.get(k) : null),
    setItem: (k, v) => void memory.set(k, String(v)),
    removeItem: (k) => void memory.delete(k),
  };

  const api = {
    dataUrl: "data/competitions.json",
    nominatimUrl: "https://nominatim.openstreetmap.org",
    now: () => new Date(),
    fetch: (url, opts) => fetch(url, opts),
    storage: null, // set to override localStorage (tests)
  };

  class ApiError extends Error {
    constructor(status, message) {
      super(status + " " + message);
      this.status = status;
    }
  }

  // ---------------------------------------------------------------- storage

  function storage() {
    if (api.storage) return api.storage;
    try {
      const ls = globalThis.localStorage;
      const probe = "dgm.probe";
      ls.setItem(probe, "1");
      ls.removeItem(probe);
      return ls;
    } catch (e) {
      return memoryStorage;
    }
  }

  // A value lands in `overrides` when the storage refused the write (quota, policy).
  // Such a value is newer than whatever the storage holds, so reads check it first.
  const overrides = new Map();

  function readJson(key) {
    try {
      const raw = overrides.has(key) ? overrides.get(key) : storage().getItem(key);
      return raw == null ? null : JSON.parse(raw);
    } catch (e) {
      return null;
    }
  }

  function writeJson(key, value) {
    const raw = JSON.stringify(value);
    try {
      storage().setItem(key, raw);
      overrides.delete(key);
    } catch (e) {
      overrides.set(key, raw);
    }
  }

  function removeKey(key) {
    overrides.delete(key);
    try {
      storage().removeItem(key);
    } catch (e) {
      overrides.set(key, "null"); // could not remove: hide the stored value for this visit
    }
  }

  function getHome() {
    const h = readJson(HOME_KEY);
    if (!Core.validPoint(h)) return null;
    return { lat: h.lat, lng: h.lng, label: typeof h.label === "string" ? h.label : "" };
  }

  function setHome(body) {
    if (!Core.validPoint(body)) throw new ApiError(422, "invalid coordinates");
    const home = { lat: body.lat, lng: body.lng, label: String(body.label || "").trim().slice(0, 200) };
    writeJson(HOME_KEY, home);
    return home;
  }

  let legacyRemoved = false;
  function removeLegacyKeys() {
    if (legacyRemoved) return;
    legacyRemoved = true;
    removeKey(LEGACY_PROFILE_KEY);
  }

  // ------------------------------------------------------------------- data

  let doc = null;
  let checkedAt = 0; // last time a (re)load was started, successful or not
  let loading = null;
  let lastLoadFailed = false;

  async function fetchDoc() {
    const opts = { cache: "no-cache" };
    if (typeof AbortSignal !== "undefined" && AbortSignal.timeout) opts.signal = AbortSignal.timeout(FETCH_TIMEOUT_MS);
    const r = await api.fetch(api.dataUrl, opts);
    if (!r.ok) throw new ApiError(r.status, api.dataUrl);
    const d = await r.json();
    if (
      !d ||
      d.schema_version !== SCHEMA_VERSION ||
      !Array.isArray(d.competitions) ||
      typeof d.generated_at !== "string" ||
      !d.window ||
      typeof d.window.to !== "string"
    ) {
      throw new ApiError(500, "unsupported data file");
    }
    return d;
  }

  function reloadDoc() {
    if (!loading) {
      checkedAt = api.now().getTime(); // also after a failure, so a broken network is not hammered
      loading = fetchDoc()
        .then((d) => {
          doc = d;
          lastLoadFailed = false;
          return d;
        })
        .catch((e) => {
          lastLoadFailed = true;
          if (doc) return doc; // keep showing what we have
          throw e;
        })
        .finally(() => {
          loading = null;
        });
    }
    return loading;
  }

  /**
   * The data file. Once a copy is in memory it is returned at once, so filtering never
   * waits for the network; a due re-check then runs in the background. `wait` makes the
   * caller wait for that re-check instead (the periodic status poll and the refresh button).
   */
  function loadDoc(wait, force) {
    if (!doc) return reloadDoc();
    const due = force || api.now().getTime() - checkedAt >= MIN_RELOAD_MS;
    if (!due) return Promise.resolve(doc);
    const p = reloadDoc();
    if (wait) return p;
    p.catch(() => {});
    return Promise.resolve(doc);
  }

  function buildViews(d) {
    const now = api.now();
    const home = getHome();
    return { home: home, views: d.competitions.map((row) => Core.buildView(row, now, home, d)) };
  }

  // -------------------------------------------------------------- endpoints

  /**
   * Query string -> criteria. Values that make no sense are rejected, never reinterpreted.
   * Unknown parameters are ignored, as the server does.
   */
  function criteriaFromQuery(q, hasHome) {
    const bad = (k) => {
      throw new ApiError(422, "invalid " + k);
    };
    const raw = (k) => (q.get(k) == null || q.get(k) === "" ? null : q.get(k));
    const days = (k) => {
      const v = raw(k);
      if (v === null) return null;
      if (!/^\d+$/.test(v) || Number(v) < 1) bad(k);
      return Number(v);
    };
    const isoDay = (k) => {
      const v = raw(k);
      if (v !== null && !/^\d{4}-\d{2}-\d{2}$/.test(v)) bad(k);
      return v;
    };
    const choice = (k, allowed) => {
      const v = raw(k) || "any";
      if (!allowed.includes(v)) bad(k);
      return v;
    };
    const flag = (k) => {
      const v = raw(k) || "false";
      if (v !== "true" && v !== "false") bad(k);
      return v === "true";
    };
    let maxKm = null;
    if (raw("max_km") !== null) {
      maxKm = Number(raw("max_km"));
      if (!Number.isFinite(maxKm) || maxKm <= 0) bad("max_km");
    }
    return {
      date_from: isoDay("date_from"),
      date_to: isoDay("date_to"),
      min_days: days("min_days"),
      max_days: days("max_days"),
      max_km: hasHome ? maxKm : null, // a distance limit means nothing without a home
      registration: choice("registration", ["open", "not_open", "any"]),
      include_hidden: flag("include_hidden"),
      series: raw("series"),
      weekends_only: flag("weekends_only"),
    };
  }

  async function competitions(q) {
    const d = await loadDoc(false, false);
    const built = buildViews(d);
    const views = built.views;
    const crit = criteriaFromQuery(q, built.home !== null);
    const res = Core.applyFilters(views, crit);
    const visible = views.filter((v) => !v.hidden_reason);
    const parents = Object.create(null); // keys are series names from the data
    for (const v of views) if (v.hidden_reason === "series_parent") parents[v.name] = { id: v.id, url: v.url };
    return {
      series: Core.summarizeSeries(res.items, parents),
      without_location: res.items.filter((v) => v.lat === null).length,
      visible_total: visible.length,
      count: res.items.length,
      total: res.total_before_filters,
      excluded_unknown: res.excluded_unknown,
      has_home: built.home !== null,
      driving_status: "disabled", // the static site has straight-line distances only
      distance_kind: "straight_line",
      max_km_applied: crit.max_km !== null,
      items: res.items,
    };
  }

  async function status(force) {
    let d = null;
    try {
      d = await loadDoc(true, force);
    } catch (e) {
      /* reported below as a failed run */
    }
    const now = api.now();
    const today = Core.isoDay(now);
    const fallbackTo = Core.isoDay(new Date(now.getFullYear(), now.getMonth() + 6, now.getDate()));
    const age = d ? now.getTime() - Date.parse(d.generated_at) : null;
    // The window starts today in the viewer's time, not on the day the data was fetched:
    // with older data the default view must not present played competitions as upcoming.
    const to = d && d.window.to >= today ? d.window.to : fallbackTo;
    return {
      last_success_at: d ? d.generated_at : null,
      last_run: lastLoadFailed ? { status: "error" } : null,
      sync: { running: false, phase: "", done: 0, total: 0 },
      window: { from: today, to: to },
      stale: age !== null && age > STALE_MS,
      static_site: true,
    };
  }

  async function geocode(q) {
    const text = (q.get("q") || "").trim().split(/\s+/).join(" ").slice(0, 200);
    if (text.length < 2) return [];
    const params = new URLSearchParams({
      q: text, format: "jsonv2", limit: "5", countrycodes: "fi", "accept-language": "fi",
    });
    const r = await api.fetch(api.nominatimUrl + "/search?" + params.toString());
    if (!r.ok) throw new ApiError(502, "address search failed");
    const results = await r.json();
    if (!Array.isArray(results)) return [];
    return results
      .map((x) => ({ label: x.display_name || "", lat: parseFloat(x.lat), lng: parseFloat(x.lon) }))
      .filter(Core.validPoint);
  }

  /** Same contract as fetching the server API: resolves to the JSON body or throws. */
  api.request = async function (path, opts) {
    opts = opts || {};
    const method = (opts.method || "GET").toUpperCase();
    const cut = path.indexOf("?");
    const route = cut < 0 ? path : path.slice(0, cut);
    const q = new URLSearchParams(cut < 0 ? "" : path.slice(cut + 1));
    const body = opts.body ? JSON.parse(opts.body) : null;
    const key = method + " " + route;
    removeLegacyKeys();

    if (key === "GET /api/competitions") return competitions(q);
    if (key === "GET /api/status") return status(false);
    if (key === "POST /api/refresh") {
      await status(true);
      return { started: true };
    }
    if (key === "GET /api/home") return getHome();
    if (key === "PUT /api/home") return setHome(body);
    if (key === "DELETE /api/home") {
      removeKey(HOME_KEY);
      return { ok: true };
    }
    if (key === "GET /api/geocode") return geocode(q);
    throw new ApiError(404, key);
  };

  api.ApiError = ApiError;
  return api;
});
