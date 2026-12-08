// The in-browser API (static/store.js) must answer like the server did: same filtering
// results for the query strings app.js sends, and settings kept in local storage only.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const LocalApi = require(path.join(__dirname, "..", "..", "static", "store.js"));

const file = process.env.PARITY_FILE;
if (!file) throw new Error("PARITY_FILE is not set; run `python -m tests.parity_vectors --out <file>` first");
const vectors = JSON.parse(fs.readFileSync(file, "utf8"));

function memoryStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => void m.set(k, String(v)),
    removeItem: (k) => void m.delete(k),
    keys: () => Array.from(m.keys()),
  };
}

const requests = [];
function install(now, doc) {
  requests.length = 0;
  LocalApi.storage = memoryStorage();
  LocalApi.now = () => new Date(now);
  LocalApi.fetch = async (url) => {
    requests.push(url);
    if (url === LocalApi.dataUrl) return { ok: true, status: 200, json: async () => doc };
    if (url.startsWith(LocalApi.nominatimUrl)) {
      return {
        ok: true, status: 200,
        json: async () => [
          { display_name: "Tampere, Suomi", lat: "61.4980", lon: "23.7603" },
          { display_name: "broken" },
        ],
      };
    }
    return { ok: false, status: 404, json: async () => null };
  };
}

/** Build the query string the way readFilters() in app.js does. */
function query(c, hasHome) {
  const p = new URLSearchParams();
  if (c.date_from) p.set("date_from", c.date_from);
  if (c.date_to) p.set("date_to", c.date_to);
  if (hasHome && c.max_km != null) p.set("max_km", c.max_km);
  p.set("registration", c.registration || "any");
  if (c.include_hidden) p.set("include_hidden", "true");
  if (c.min_days != null) p.set("min_days", c.min_days);
  if (c.max_days != null) p.set("max_days", c.max_days);
  if (c.series) p.set("series", c.series);
  if (c.weekends_only) p.set("weekends_only", "true");
  return p.toString();
}

test("competitions endpoint matches the Python reference for every filter case", async () => {
  let checked = 0;
  for (const cs of vectors.cases) {
    install(cs.now, vectors.export);
    await LocalApi.request("/api/status", {}); // loads the data file
    if (cs.home) await LocalApi.request("/api/home", { method: "PUT", body: JSON.stringify(cs.home) });
    const visible = cs.views.filter((v) => !v.hidden_reason);
    for (const f of cs.filters) {
      // Without a home the server ignores max_km, and so does the UI; skip those reference cases.
      if (!cs.home && f.criteria.max_km != null) continue;
      const res = await LocalApi.request("/api/competitions?" + query(f.criteria, Boolean(cs.home)), {});
      const tag = JSON.stringify(f.criteria);
      assert.deepStrictEqual(res.items.map((v) => v.id), f.ids, tag);
      assert.deepStrictEqual(res.excluded_unknown, f.excluded_unknown, tag);
      assert.deepStrictEqual(res.series, f.series, tag);
      assert.equal(res.count, f.ids.length);
      assert.equal(res.total, f.total_before_filters);
      assert.equal(res.visible_total, visible.length);
      assert.equal(res.has_home, Boolean(cs.home));
      assert.equal(res.distance_kind, "straight_line");
      assert.equal(res.driving_status, "disabled");
      assert.equal(res.without_location, res.items.filter((v) => v.lat === null).length);
      checked++;
    }
  }
  assert.ok(checked > 1000, "checked " + checked);
});

test("max_km is ignored when no home is set", async () => {
  const cs = vectors.cases.find((c) => !c.home);
  install(cs.now, vectors.export);
  const all = await LocalApi.request("/api/competitions?registration=any", {});
  const limited = await LocalApi.request("/api/competitions?registration=any&max_km=10", {});
  assert.equal(limited.count, all.count);
  assert.equal(limited.max_km_applied, false);
});

test("removed features have no routes any more", async () => {
  install("2026-11-15T12:00:00Z", vectors.export);
  for (const route of ["/api/divisions", "/api/profile"]) {
    await assert.rejects(LocalApi.request(route, {}), (e) => e.status === 404, route);
  }
  await assert.rejects(LocalApi.request("/api/profile", { method: "PUT", body: "{}" }), (e) => e.status === 404);
});

test("unknown query parameters of earlier versions are ignored", async () => {
  install("2026-11-15T12:00:00Z", vectors.export);
  const plain = await LocalApi.request("/api/competitions?registration=any", {});
  const old = await LocalApi.request(
    "/api/competitions?registration=any&sfl=yes&divisions=MPO&hide_full=true&eligibility=yes", {});
  assert.deepStrictEqual(old.items.map((v) => v.id), plain.items.map((v) => v.id));
});

test("a profile stored by an earlier version is removed from the browser", async () => {
  const { Api } = freshApi("2026-11-15T12:00:00Z", vectors.export);
  const store = memoryStorage();
  store.setItem("dgm.profile", JSON.stringify({ metrix_rating: 850, birth_year: 1985, gender: "F" }));
  store.setItem("dgm.home", JSON.stringify({ lat: 61.5, lng: 23.8, label: "Kept" }));
  Api.storage = store;
  assert.equal((await Api.request("/api/home", {})).label, "Kept");
  assert.deepStrictEqual(store.keys(), ["dgm.home"]);
});

test("home is stored locally and validated", async () => {
  install("2026-11-15T12:00:00Z", vectors.export);
  assert.equal(await LocalApi.request("/api/home", {}), null);
  const home = await LocalApi.request("/api/home", { method: "PUT", body: JSON.stringify({ lat: 61.5, lng: 23.8, label: "  Koti  " }) });
  assert.deepStrictEqual(home, { lat: 61.5, lng: 23.8, label: "Koti" });
  assert.deepStrictEqual(await LocalApi.request("/api/home", {}), home);
  await assert.rejects(LocalApi.request("/api/home", { method: "PUT", body: JSON.stringify({ lat: 99, lng: 0 }) }));
  await LocalApi.request("/api/home", { method: "DELETE" });
  assert.equal(await LocalApi.request("/api/home", {}), null);
  // Nothing was requested: the location never leaves the browser.
  assert.deepStrictEqual(Array.from(new Set(requests)), []);
});

test("the browser's localStorage is used when no storage is injected", async () => {
  install("2026-11-15T12:00:00Z", vectors.export);
  const browserStorage = memoryStorage();
  const desc = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", { value: browserStorage, configurable: true });
  LocalApi.storage = null;
  try {
    browserStorage.setItem("dgm.home", JSON.stringify({ lat: 61.5, lng: 23.8, label: "Stored earlier" }));
    assert.deepStrictEqual(await LocalApi.request("/api/home", {}), { lat: 61.5, lng: 23.8, label: "Stored earlier" });
    await LocalApi.request("/api/home", { method: "PUT", body: JSON.stringify({ lat: 60.2, lng: 24.9, label: "New" }) });
    assert.equal(JSON.parse(browserStorage.getItem("dgm.home")).label, "New");
  } finally {
    if (desc) Object.defineProperty(globalThis, "localStorage", desc);
    else delete globalThis.localStorage;
  }
});

test("status reports data age and a failed load", async () => {
  // The committed snapshot was fetched on 2026-12-01 at 10:00 UTC.
  install("2026-12-01T12:00:00Z", vectors.export);
  let s = await LocalApi.request("/api/status", {});
  assert.equal(s.last_success_at, vectors.export.generated_at);
  assert.equal(s.window.to, vectors.export.window.to);
  assert.equal(s.stale, false);
  assert.equal(s.sync.running, false);

  install("2026-12-03T12:00:00Z", vectors.export);
  await LocalApi.request("/api/refresh", { method: "POST" });
  s = await LocalApi.request("/api/status", {});
  assert.equal(s.stale, true);

  // A failing reload keeps the data already in memory and flags the failure.
  LocalApi.fetch = async () => ({ ok: false, status: 503, json: async () => null });
  await LocalApi.request("/api/refresh", { method: "POST" });
  s = await LocalApi.request("/api/status", {});
  assert.equal(s.last_run.status, "error");
  assert.equal(s.last_success_at, vectors.export.generated_at);
  const res = await LocalApi.request("/api/competitions?registration=any", {});
  assert.ok(res.count > 100);
});

test("unsupported data file version is rejected", async () => {
  assert.equal(vectors.export.schema_version, 3);
  // Version 1 is the format of the page-reading fetch, with fields this version cannot use.
  // Version 2 is refused too: the check is exact, so pages and data files of different
  // versions never meet (a version 2 page would read an interval bound as "open").
  for (const version of [1, 2, 4, 999, undefined]) {
    // Fresh module state: no document in memory yet.
    delete require.cache[require.resolve(path.join(__dirname, "..", "..", "static", "store.js"))];
    const Fresh = require(path.join(__dirname, "..", "..", "static", "store.js"));
    Fresh.storage = memoryStorage();
    Fresh.fetch = async () => ({ ok: true, status: 200, json: async () => Object.assign({}, vectors.export, { schema_version: version }) });
    const s = await Fresh.request("/api/status", {});
    assert.equal(s.last_success_at, null, String(version));
    assert.equal(s.last_run.status, "error");
    assert.match(s.window.from, /^\d{4}-\d{2}-\d{2}$/);
    await assert.rejects(Fresh.request("/api/competitions?registration=any", {}));
  }
});

test("a data file without its window or fetch time is rejected", async () => {
  for (const drop of ["window", "generated_at"]) {
    delete require.cache[require.resolve(path.join(__dirname, "..", "..", "static", "store.js"))];
    const Fresh = require(path.join(__dirname, "..", "..", "static", "store.js"));
    Fresh.storage = memoryStorage();
    const doc = Object.assign({}, vectors.export);
    delete doc[drop];
    Fresh.fetch = async () => ({ ok: true, status: 200, json: async () => doc });
    const s = await Fresh.request("/api/status", {});
    assert.equal(s.last_success_at, null, drop);
    assert.equal(s.last_run.status, "error", drop);
  }
});

test("a series may be called __proto__", async () => {
  // Series names come from the data and are used as object keys.
  const row = {
    id: 990002, name: "Osakilpailu", parent_name: "__proto__", date_start: "2026-12-05", date_end: "2026-12-05",
    start_time: null, course_name: "Rata", lat: 60.2, lng: 24.9, location_source: "course_id",
    location_note: null, reg_start: null, reg_end: null, registered_players: null, pdga_tier: null,
    hidden_reason: null, warnings: [],
  };
  const parent = Object.assign({}, row, { id: 990001, name: "__proto__", parent_name: null, date_end: "2026-12-30", hidden_reason: "series_parent" });
  const { Api } = freshApi("2026-12-01T12:00:00+00:00", Object.assign({}, vectors.export, { competitions: [parent, row] }));
  await Api.request("/api/status", {});
  const res = await Api.request(ALL, {});
  assert.equal(res.series.length, 1);
  assert.equal(res.series[0].name, "__proto__");
  assert.equal(res.series[0].parent_id, 990001);
});

/** A separate copy of the module: no document in memory, no state from other tests. */
function freshApi(now, doc) {
  delete require.cache[require.resolve(path.join(__dirname, "..", "..", "static", "store.js"))];
  const Api = require(path.join(__dirname, "..", "..", "static", "store.js"));
  const ctl = { now: new Date(now).getTime(), calls: 0, mode: "ok" };
  Api.storage = memoryStorage();
  Api.now = () => new Date(ctl.now);
  Api.fetch = (url) => {
    ctl.calls++;
    if (ctl.mode === "hang") return new Promise(() => {});
    if (ctl.mode === "fail") return Promise.reject(new Error("offline"));
    return Promise.resolve({ ok: true, status: 200, json: async () => (typeof doc === "function" ? doc() : doc) });
  };
  return { Api, ctl };
}
const localDay = (ms) => {
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
};
const ALL = "/api/competitions?registration=any";

test("filtering never waits for the network once data is in memory", async () => {
  const { Api, ctl } = freshApi("2026-11-15T12:00:00Z", vectors.export);
  const first = await Api.request(ALL, {});
  assert.equal(ctl.calls, 1);

  // Re-check is due and the network hangs: the answer still comes from memory.
  ctl.now += 11 * 60 * 1000;
  ctl.mode = "hang";
  const res = await Promise.race([
    Api.request(ALL, {}),
    new Promise((resolve) => setTimeout(() => resolve("blocked"), 500)),
  ]);
  assert.notEqual(res, "blocked");
  assert.equal(res.count, first.count);
  assert.equal(ctl.calls, 2); // one background re-check was started

  await Api.request(ALL, {});
  assert.equal(ctl.calls, 2); // and not another while it is still running
});

test("a failed re-check is not repeated on every request", async () => {
  const { Api, ctl } = freshApi("2026-11-15T12:00:00Z", vectors.export);
  await Api.request(ALL, {});
  ctl.now += 11 * 60 * 1000;
  ctl.mode = "fail";
  for (let i = 0; i < 5; i++) {
    assert.ok((await Api.request(ALL, {})).count > 100);
    await new Promise((resolve) => setImmediate(resolve)); // let the failed re-check settle
  }
  assert.equal(ctl.calls, 2);
  ctl.now += 11 * 60 * 1000;
  await Api.request(ALL, {});
  assert.equal(ctl.calls, 3); // tried again only after the next interval
});

test("a failed first load recovers on the next status poll", async () => {
  const { Api, ctl } = freshApi("2026-11-15T12:00:00Z", vectors.export);
  ctl.mode = "fail";
  let s = await Api.request("/api/status", {});
  assert.equal(s.last_success_at, null);
  assert.equal(s.last_run.status, "error");
  await assert.rejects(Api.request(ALL, {}));

  ctl.mode = "ok";
  s = await Api.request("/api/status", {});
  assert.equal(s.last_success_at, vectors.export.generated_at);
  assert.equal(s.last_run, null);
  assert.ok((await Api.request(ALL, {})).count > 100);
});

test("the date window starts today even when the data is older", async () => {
  // Data fetched on 2026-12-01, page opened three days later.
  const now = "2026-12-04T10:00:00Z";
  const { Api, ctl } = freshApi(now, vectors.export);
  const s = await Api.request("/api/status", {});
  assert.equal(s.window.from, localDay(ctl.now));
  assert.ok(s.window.from > vectors.export.window.from);
  assert.equal(s.window.to, vectors.export.window.to);
  assert.equal(s.stale, true);

  // Data so old that its window has ended: the window still lies ahead of today.
  const late = freshApi("2027-08-01T10:00:00Z", vectors.export);
  const s2 = await late.Api.request("/api/status", {});
  assert.equal(s2.window.from, localDay(late.ctl.now));
  assert.ok(s2.window.to > s2.window.from);
});

test("a value the storage refuses to save is still used for this visit", async () => {
  const { Api } = freshApi("2026-11-15T12:00:00Z", vectors.export);
  const inner = memoryStorage();
  inner.setItem("dgm.home", JSON.stringify({ lat: 60.2, lng: 24.9, label: "Old" }));
  let refuse = true;
  Api.storage = {
    getItem: (k) => inner.getItem(k),
    setItem: (k, v) => {
      if (refuse) throw new Error("QuotaExceededError");
      inner.setItem(k, v);
    },
    removeItem: (k) => {
      if (refuse) throw new Error("SecurityError");
      inner.removeItem(k);
    },
  };
  const home = await Api.request("/api/home", { method: "PUT", body: JSON.stringify({ lat: 65.0, lng: 25.5, label: "New" }) });
  assert.deepStrictEqual(await Api.request("/api/home", {}), home);
  const res = await Api.request(ALL, {});
  assert.equal(res.has_home, true);
  const oulu = res.items.find((v) => v.distance_km !== null);
  const expected = require(path.join(__dirname, "..", "..", "static", "core.js")).haversineKm({ lat: 65.0, lng: 25.5 }, { lat: oulu.lat, lng: oulu.lng });
  assert.equal(oulu.distance_km, Number(expected.toFixed(1)));

  await Api.request("/api/home", { method: "DELETE" });
  assert.equal(await Api.request("/api/home", {}), null); // the old stored value does not come back

  refuse = false;
  await Api.request("/api/home", { method: "PUT", body: JSON.stringify({ lat: 61.0, lng: 24.0 }) });
  assert.equal(JSON.parse(inner.getItem("dgm.home")).lat, 61.0);
  assert.equal((await Api.request("/api/home", {})).lat, 61.0);
});

test("settings work when the browser has no usable localStorage", async () => {
  const { Api } = freshApi("2026-11-15T12:00:00Z", vectors.export);
  const desc = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", {
    get() {
      throw new Error("SecurityError");
    },
    configurable: true,
  });
  Api.storage = null;
  try {
    await Api.request("/api/home", { method: "PUT", body: JSON.stringify({ lat: 61.5, lng: 23.8, label: "Visit only" }) });
    assert.equal((await Api.request("/api/home", {})).label, "Visit only");
  } finally {
    if (desc) Object.defineProperty(globalThis, "localStorage", desc);
    else delete globalThis.localStorage;
  }
});

test("query values that make no sense are rejected like the server did", async () => {
  const { Api } = freshApi("2026-11-15T12:00:00Z", vectors.export);
  await Api.request("/api/home", { method: "PUT", body: JSON.stringify({ lat: 61.5, lng: 23.8 }) });
  const bad = [
    "min_days=e", "min_days=0", "min_days=-1", "max_days=1.5", "max_days=abc", "max_km=abc", "max_km=0", "max_km=-5",
    "registration=closed", "weekends_only=1", "include_hidden=yes", "date_from=15.11.2026",
    "date_to=2026-1-5",
  ];
  for (const b of bad) {
    await assert.rejects(Api.request("/api/competitions?" + b, {}), (e) => e.status === 422, b);
  }
  const ok = await Api.request("/api/competitions?min_days=1&max_days=3&max_km=120.5&registration=open&include_hidden=false&date_from=2026-12-01", {});
  assert.equal(ok.max_km_applied, true);
  // Empty values mean "not set", as when a form field is left blank.
  const blank = await Api.request("/api/competitions?min_days=&max_days=&max_km=&series=&date_from=", {});
  assert.equal(blank.count, (await Api.request(ALL, {})).count);
});

test("address search goes to Nominatim and drops unusable results", async () => {
  install("2026-11-15T12:00:00Z", vectors.export);
  const res = await LocalApi.request("/api/geocode?q=" + encodeURIComponent("  Tampere   keskusta "), {});
  assert.deepStrictEqual(res, [{ label: "Tampere, Suomi", lat: 61.498, lng: 23.7603 }]);
  assert.equal(requests.length, 1);
  const u = new URL(requests[0]);
  assert.equal(u.origin + u.pathname, "https://nominatim.openstreetmap.org/search");
  assert.equal(u.searchParams.get("q"), "Tampere keskusta");
  assert.equal(u.searchParams.get("countrycodes"), "fi");
  assert.deepStrictEqual(await LocalApi.request("/api/geocode?q=a", {}), []);
});

test("unknown routes fail instead of guessing", async () => {
  await assert.rejects(LocalApi.request("/api/route?competition_id=1", {}));
});
