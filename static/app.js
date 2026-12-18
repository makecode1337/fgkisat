"use strict";

// ---------------------------------------------------------------- helpers
const $ = (sel) => document.querySelector(sel);
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const fmtDate = (iso) => (iso ? new Date(iso + "T00:00:00").toLocaleDateString("fi-FI") : "");
const fmtDateTime = (iso) =>
  iso ? new Date(iso).toLocaleString("fi-FI", { dateStyle: "short", timeStyle: "short" }) : "";
const debounce = (fn, ms) => {
  let t;
  return (...a) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...a), ms);
  };
};
// Static site: answered in the browser by store.js. Local server version: HTTP API.
const STATIC_SITE = window.APP_CONFIG?.mode === "static";
async function api(path, opts = {}) {
  if (STATIC_SITE) return LocalApi.request(path, opts);
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.status === 204 ? null : r.json();
}

const MAX_KM_NO_LIMIT = 800;
// "unknown" covers two cases: Metrix has no registration period for the competition (this
// label), or a bound is known only roughly and the status cannot be told now (regLabel).
const REG_LABEL = {
  open: "Auki",
  not_yet_open: "Ei vielä auki",
  closed: "Sulkeutunut",
  unknown: "Ei ilmoittautumisaikaa",
};
const REG_CLASS = { open: "st-open", not_yet_open: "st-soon", closed: "st-closed", unknown: "st-none" };

// ---------------------------------------------------------------- state
const state = {
  home: null,
  window: null,
  items: [],
  venues: [],
  venueOf: new Map(), // competition id -> venue
  panel: null, // open venue panel: { key, selectedId, picked, side, nav, scroll, depth, drawn } (see showPanel)
  picking: false,
  pollTimer: null,
  lastSuccess: null,
  series: null,
  fitNext: false,
  data: null,
  distanceKind: "straight_line",
};

const fmtDuration = (min) => (min == null ? "" : min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")} min`);
function distanceText(c) {
  if (c.distance_km == null) return c.lat == null ? "sijainti tuntematon" : "aseta oma sijainti";
  if (c.distance_kind === "driving")
    return `${c.distance_km} km ajaen · noin ${fmtDuration(c.drive_minutes)} (linnuntietä ${c.straight_km} km)`;
  return `${c.distance_km} km linnuntietä`;
}
const UNNAMED = "Nimetön kilpailu";
// Series events are named "Series → Event": mark the parts so a theme can stack them.
function nameHtml(c) {
  if (!c.name) return esc(UNNAMED);
  const i = c.name.indexOf(" → ");
  if (!c.parent_name || i < 0) return esc(c.name);
  return `<span class="li-series">${esc(c.name.slice(0, i))}</span><span class="li-arrow"> → </span>${esc(c.name.slice(i + 3))}`;
}
function distanceHtml(c) {
  if (c.distance_km == null) return '<span class="li-dist"></span>';
  if (c.distance_kind !== "driving") return `<span class="li-dist"><span class="d-km">${c.distance_km} km</span></span>`;
  return `<span class="li-dist"><span class="d-icon">🚗 </span><span class="d-km">${c.distance_km} km</span><span class="d-sep"> · </span><span class="d-min">${esc(fmtDuration(c.drive_minutes))}</span></span>`;
}
const distanceShort = (c) =>
  c.distance_km == null ? "" : c.distance_kind === "driving" ? `🚗 ${c.distance_km} km · ${fmtDuration(c.drive_minutes)}` : `${c.distance_km} km`;
// Diacritics-insensitive search text ("ahtari" matches "Ähtäri").
const fold = (t) => String(t ?? "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");

// ---------------------------------------------------------------- map
const map = L.map("map", { zoomControl: true }).setView([64.5, 26], 5);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 18,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
}).addTo(map);
// Metrix lets the site use its data on condition that the site credits Metrix.
map.attributionControl.addAttribution('Kilpailut &copy; <a href="https://discgolfmetrix.com" target="_blank" rel="noopener">Disc Golf Metrix</a>');
const markerLayer = L.layerGroup().addTo(map);
let homeMarker = null;

function renderHome() {
  if (homeMarker) {
    map.removeLayer(homeMarker);
    homeMarker = null;
  }
  const label = $("#home-label");
  if (state.home) {
    homeMarker = L.marker([state.home.lat, state.home.lng], {
      title: "Oma sijainti",
      icon: L.divIcon({ className: "home-icon", html: "⌂", iconSize: [28, 28], iconAnchor: [14, 14] }),
    }).addTo(map);
    label.textContent = state.home.label || `${state.home.lat.toFixed(4)}, ${state.home.lng.toFixed(4)}`;
    label.classList.remove("muted");
  } else {
    label.textContent = "Sijaintia ei ole asetettu";
    label.classList.add("muted");
  }
  $("#f-max-km").disabled = !state.home;
  updateKmLabel();
}

async function setHome(lat, lng, label) {
  state.home = await api("/api/home", { method: "PUT", body: JSON.stringify({ lat, lng, label }) });
  renderHome();
  loadCompetitions();
}

function setPicking(on) {
  state.picking = on;
  $("#pick-hint").hidden = !on;
  $("#map").classList.toggle("picking", on);
  $("#pick-home-btn").classList.toggle("active", on);
}

map.on("click", (e) => {
  if (!state.picking) {
    if (state.panel) closeVenuePanel();
    return;
  }
  setPicking(false);
  setHome(+e.latlng.lat.toFixed(6), +e.latlng.lng.toFixed(6), "Kartalta valittu sijainti");
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (state.picking) setPicking(false);
  else if (state.panel) closeVenuePanel();
});

// ---------------------------------------------------------------- filters
function readFilters() {
  const p = new URLSearchParams();
  const from = $("#f-date-from").value;
  const to = $("#f-date-to").value;
  if (from) p.set("date_from", from);
  if (to) p.set("date_to", to);
  const km = +$("#f-max-km").value;
  if (state.home && km < MAX_KM_NO_LIMIT) p.set("max_km", km);
  p.set("registration", document.querySelector("input[name=f-reg]:checked").value);
  const minD = $("#f-min-days").value;
  const maxD = $("#f-max-days").value;
  if (minD) p.set("min_days", minD);
  if (maxD) p.set("max_days", maxD);
  if (state.series) p.set("series", state.series);
  if ($("#f-weekends").checked) p.set("weekends_only", "true");
  return p;
}

function updateKmLabel() {
  const km = +$("#f-max-km").value;
  $("#max-km-label").textContent = !state.home
    ? "Aseta ensin oma sijainti"
    : km >= MAX_KM_NO_LIMIT
      ? "Ei rajausta"
      : `Enintään ${km} km (${state.distanceKind === "driving" ? "ajomatka" : "linnuntietä"})`;
}

function resetFilters() {
  $("#f-date-from").value = state.window?.from ?? "";
  $("#f-date-to").value = state.window?.to ?? "";
  $("#f-max-km").value = MAX_KM_NO_LIMIT;
  document.querySelector("input[name=f-reg][value=any]").checked = true;
  $("#f-weekends").checked = false;
  $("#f-min-days").value = "";
  $("#f-max-days").value = "";
  updateKmLabel();
}

const reload = debounce(() => loadCompetitions(), 250);
document.querySelectorAll(".filters input:not(#geocode-q)").forEach((el) => {
  el.addEventListener("input", () => {
    if (el.id === "f-max-km") updateKmLabel();
    reload();
  });
});
$("#reset-btn").addEventListener("click", () => {
  resetFilters();
  loadCompetitions();
});

// ---------------------------------------------------------------- home search
$("#geocode-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("#geocode-q").value.trim();
  const ul = $("#geocode-results");
  if (q.length < 2) return;
  ul.innerHTML = '<li class="muted">Haetaan…</li>';
  try {
    const res = await api("/api/geocode?q=" + encodeURIComponent(q));
    ul.innerHTML = res.length
      ? res.map((r, i) => `<li><button type="button" data-i="${i}" class="link">${esc(r.label)}</button></li>`).join("")
      : '<li class="muted">Ei tuloksia</li>';
    ul.onclick = (ev) => {
      const i = ev.target.dataset.i;
      if (i === undefined) return;
      const r = res[+i];
      ul.innerHTML = "";
      setHome(r.lat, r.lng, r.label);
      map.setView([r.lat, r.lng], 9);
    };
  } catch {
    ul.innerHTML = '<li class="error">Haku epäonnistui</li>';
  }
});
$("#pick-home-btn").addEventListener("click", () => setPicking(!state.picking));
// Browser geolocation: the position goes to this page only, never to a server of ours.
$("#locate-btn").hidden = !navigator.geolocation;
$("#locate-btn").addEventListener("click", () => {
  const note = $("#geocode-results");
  note.innerHTML = '<li class="muted">Paikannetaan…</li>';
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      note.innerHTML = "";
      const { latitude, longitude } = pos.coords;
      setHome(latitude, longitude, "Nykyinen sijainti");
      map.setView([latitude, longitude], 9);
    },
    (err) => {
      note.innerHTML = `<li class="error">${err.code === err.PERMISSION_DENIED ? "Paikannus estettiin selaimessa" : "Paikannus epäonnistui"}</li>`;
    },
    { enableHighAccuracy: false, timeout: 15000, maximumAge: 600000 }
  );
});
$("#clear-home-btn").addEventListener("click", async () => {
  await api("/api/home", { method: "DELETE" });
  state.home = null;
  renderHome();
  loadCompetitions();
});

// ---------------------------------------------------------------- rendering
function dateText(c) {
  if (c.date_end && c.date_end !== c.date_start) return `${fmtDate(c.date_start)} – ${fmtDate(c.date_end)}`;
  return `${fmtDate(c.date_start)}${c.start_time && c.start_time !== "00:00" ? " klo " + c.start_time : ""}`;
}

// "Ei ilmoittautumisaikaa" only when Metrix has no registration period at all. When it has
// one but a bound is known only roughly (a day without a time), the status is not known.
function regLabel(c) {
  if (c.registration_status === "unknown" && (c.reg_start || c.reg_end)) return "Ei tiedossa";
  return REG_LABEL[c.registration_status] ?? "Ei tiedossa";
}

// A registration bound for display: date and time when exact, only the day when Metrix gave
// no time or time zone (an "earliest/latest" interval), nothing when its date is unreadable.
function fmtBound(bound) {
  const i = bound.indexOf("/");
  if (i < 0) return fmtDateTime(bound);
  const first = bound.slice(0, i);
  return first === ".." ? "" : fmtDate(first.slice(0, 10));
}

// "avautuu …" or "sulkeutuu …" for the bound that matters to the shown status, or "".
function regWhen(c) {
  const st = c.registration_status;
  const which =
    st === "not_yet_open" ? "start" : st === "open" ? "end" : st === "unknown" ? Core.undecidedBound(c, new Date()) : null;
  const bound = which === "start" ? c.reg_start : which === "end" ? c.reg_end : null;
  const when = bound ? fmtBound(bound) : "";
  return when ? `${which === "start" ? "avautuu" : "sulkeutuu"} ${when}` : "";
}

function regText(c) {
  const when = regWhen(c);
  return regLabel(c) + (when ? ` (${when})` : "");
}

// Players registered in Metrix. A zero says nothing when the competition has no
// registration period in Metrix (players may sign up on site), so it is not shown then.
function playersText(c) {
  const n = c.registered_players;
  if (n == null || (n === 0 && !c.reg_start && !c.reg_end)) return "";
  return n === 1 ? "1 ilmoittautunut" : `${n} ilmoittautunutta`;
}

function locationNote(c) {
  if (c.lat == null)
    return '<p class="loc-note">📍 Sijainti tuntematon: Metrixissä ei ole rataa eikä paikkaa voitu tunnistaa yksiselitteisesti.</p>';
  if (c.location_source === "course_registry")
    return `<p class="loc-note">📍 Sijainti haettu Metrixin ratarekisteristä radan nimellä (${esc(c.location_note)}).</p>`;
  if (c.location_source === "nominatim")
    return `<p class="loc-note">📍 Likimääräinen sijainti: haettu paikan nimellä OpenStreetMapista (${esc(c.location_note)}). Tarkista.</p>`;
  return "";
}

function detailsHtml(c) {
  const players = playersText(c);
  return `
      <dl>
        <dt>Päivä</dt><dd>${esc(dateText(c))}</dd>
        <dt>Rata</dt><dd>${esc(c.course_name || "ei tiedossa")}</dd>
        ${c.pdga_tier ? `<dt>PDGA</dt><dd>${esc(c.pdga_tier)}-tier</dd>` : ""}
        <dt>Ilmoittautuminen</dt><dd><span class="badge ${REG_CLASS[c.registration_status]}">${esc(regText(c))}</span></dd>
        ${players ? `<dt>Ilmoittautuneet</dt><dd>${esc(players)}</dd>` : ""}
        <dt>Etäisyys</dt><dd>${esc(distanceText(c))}${
          c.distance_kind === "driving" ? '<br><button type="button" class="link" data-fit-route>Näytä koko reitti kartalla</button>' : ""
        }</dd>
        ${c.parent_name ? `<dt>Sarja</dt><dd>${esc(c.parent_name)}<br><button type="button" class="link" data-series="${esc(c.parent_name)}">Näytä sarjan osakilpailut</button></dd>` : ""}
      </dl>
      ${locationNote(c)}
      ${c.coords_suspicious ? '<p class="warn">⚠ Radan koordinaatit ovat Metrixissä Suomen ulkopuolella – sijainti ja etäisyys ovat todennäköisesti väärin.</p>' : ""}
      <a class="ext" href="${esc(c.url)}" target="_blank" rel="noopener">Avaa Metrixissä ↗</a>`;
}

// Best status wins for the marker colour: open > not yet open > closed > none.
const STATUS_RANK = ["open", "not_yet_open", "closed", "unknown"];
function groupStatus(items) {
  return items.map((c) => c.registration_status).sort((a, b) => STATUS_RANK.indexOf(a) - STATUS_RANK.indexOf(b))[0];
}

const isDiscTheme = () => document.documentElement.dataset.theme !== "classic";
const nComps = (n) => (n === 1 ? "1 kilpailu" : `${n} kilpailua`);
const nCourses = (n) => (n === 1 ? "1 rata" : `${n} rataa`);

// ---------------------------------------------------------------- venues, clusters and markers
const CLUSTER_RADIUS_PX = 48; // venues closer than this on screen share one marker
const CLUSTER_MAX_ZOOM = 12; // from the next zoom level on every venue has its own marker
const LABEL_MIN_ZOOM = 11; // course names are drawn under the markers from this zoom on

// A venue (the competitions sharing one marker) comes from static/venues.js; its status is
// the best registration status among them.
function buildVenues(items) {
  const venues = Venues.buildVenues(items);
  for (const v of venues) v.status = groupStatus(v.items);
  return venues;
}

// Greedy screen-space clustering: the busiest venues seed the clusters. The venue whose
// panel is open always keeps its own marker.
function clusterVenues(venues, zoom) {
  const alone = (v) => zoom > CLUSTER_MAX_ZOOM || v.key === state.panel?.key;
  const clusters = [];
  const pts = venues
    .map((v) => ({ v, p: map.project([v.lat, v.lng], zoom) }))
    .sort((a, b) => b.v.items.length - a.v.items.length);
  for (const { v, p } of pts) {
    let best = null;
    let bestD = CLUSTER_RADIUS_PX;
    if (!alone(v)) {
      for (const c of clusters) {
        const d = c.p.distanceTo(p);
        if (!c.alone && d < bestD) [best, bestD] = [c, d];
      }
    }
    if (best) best.venues.push(v);
    else clusters.push({ p, venues: [v], alone: alone(v) });
  }
  for (const c of clusters) {
    c.lat = c.venues.reduce((s, v) => s + v.lat, 0) / c.venues.length;
    c.lng = c.venues.reduce((s, v) => s + v.lng, 0) / c.venues.length;
    c.count = c.venues.reduce((s, v) => s + v.items.length, 0);
  }
  return clusters;
}

// A disc golf basket: band and tray take the status colour, the count sits in the chains.
// A cluster of several courses gets a second basket behind the first.
function basketSvg({ status, approx, count, cluster }) {
  const dy = cluster ? 3 : 0;
  const w = cluster ? 46 : 38;
  const h = 48 + dy;
  const cls = `bk ${REG_CLASS[status] ?? "st-none"}${approx ? " approx" : ""}`;
  const body = (withCount) => `
      <ellipse class="bk-ground" cx="19" cy="46" rx="7" ry="1.8"/>
      <rect class="bk-pole" x="17.6" y="8" width="2.8" height="38" rx="1"/>
      <path class="bk-chains" d="M7 9H31L23.5 28H14.5Z"/>
      <path class="bk-links" d="M12 9Q13 20 16.5 28M26 9Q25 20 21.5 28M19 9V28"/>
      <rect class="bk-band" x="5" y="2" width="28" height="7" rx="2.5"/>
      <path class="bk-body" d="M6 31H32L29.5 39H8.5Z"/>
      <rect class="bk-rim" x="4" y="27.5" width="30" height="4.5" rx="1.6"/>
      ${withCount ? `<text class="bk-count${count > 99 ? " small" : ""}" x="19" y="23">${count}</text>` : ""}`;
  const svg = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true">
      ${cluster ? `<g class="${cls} bk-twin" transform="translate(8 0)">${body(false)}</g>` : ""}
      <g class="${cls}" transform="translate(0 ${dy})">${body(count != null)}</g>
    </svg>`;
  return { svg, w, h, ax: 19, ay: 46 + dy, labelY: 40 + dy };
}

function markerIcon({ status, approx, count, cluster, label, selected }) {
  const cls = `mk${cluster ? " is-cluster" : ""}${selected ? " is-selected" : ""}`;
  const labelHtml = label ? `<span class="mk-label">${esc(label)}</span>` : "";
  if (isDiscTheme()) {
    const b = basketSvg({ status, approx, count, cluster });
    return L.divIcon({
      className: "mk-icon",
      html: `<div class="${cls} mk-basket" style="--lx:${b.ax}px;--ly:${b.labelY}px">${b.svg}${labelHtml}</div>`,
      iconSize: [b.w, b.h],
      iconAnchor: [b.ax, b.ay],
      tooltipAnchor: [0, -b.ay],
    });
  }
  const size = count > 1 ? Math.min(38, 20 + Math.log2(count) * 5) : 14;
  return L.divIcon({
    className: "mk-icon",
    html: `<div class="${cls}" style="--lx:${size / 2}px;--ly:${size + 2}px"><div class="pin ${REG_CLASS[status]}${
      approx ? " pin-approx" : ""
    }${cluster ? " pin-cluster" : ""}" style="width:${size}px;height:${size}px">${count > 1 ? count : ""}</div>${labelHtml}</div>`,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
    tooltipAnchor: [0, -size / 2],
  });
}

const TIP_OPTS = { direction: "top", className: "mk-tip", opacity: 1 };
const TIP_MAX_ROWS = 10;

function venueMarker(v, zoom) {
  const selected = v.key === state.panel?.key;
  const icon = markerIcon({ status: v.status, approx: v.approx, count: v.items.length, label: v.name, selected });
  const m = L.marker([v.lat, v.lng], { icon, riseOnHover: true, zIndexOffset: selected ? 1000 : 0 });
  // The name is already on the map once labels are shown, but not that the venue has several courses.
  const several = v.courseCount > 1;
  if (zoom < LABEL_MIN_ZOOM || several)
    m.bindTooltip(`<b>${esc(v.name)}</b> · ${several ? `${nCourses(v.courseCount)} · ` : ""}${nComps(v.items.length)}`, TIP_OPTS);
  m.on("click", () => openVenue(v));
  return m;
}

function clusterTipHtml(cl) {
  const vs = [...cl.venues].sort((a, b) => b.items.length - a.items.length || a.name.localeCompare(b.name, "fi"));
  const rows = vs
    .slice(0, TIP_MAX_ROWS)
    .map((v) => `<li><span class="dot ${REG_CLASS[v.status]}"></span><span class="tip-name">${esc(v.name)}</span><b>${v.items.length}</b></li>`)
    .join("");
  const more = vs.length > TIP_MAX_ROWS ? `<li class="tip-more">+ ${nCourses(Venues.courseTotal(vs.slice(TIP_MAX_ROWS)))}</li>` : "";
  return `<div class="tip-head">${nCourses(Venues.courseTotal(vs))} · ${nComps(cl.count)}</div><ul class="tip-list">${rows}${more}</ul>
    <div class="tip-foot">Lähennä klikkaamalla</div>`;
}

function clusterMarker(cl) {
  const icon = markerIcon({
    status: groupStatus(cl.venues.flatMap((v) => v.items)),
    approx: false,
    count: cl.count,
    cluster: true,
  });
  const m = L.marker([cl.lat, cl.lng], { icon, riseOnHover: true });
  m.bindTooltip(clusterTipHtml(cl), TIP_OPTS);
  m.on("click", () =>
    map.fitBounds(L.latLngBounds(cl.venues.map((v) => [v.lat, v.lng])), { ...viewPadding(60), maxZoom: CLUSTER_MAX_ZOOM + 1 }),
  );
  return m;
}

function drawMarkers() {
  markerLayer.clearLayers();
  const zoom = map.getZoom();
  map.getContainer().classList.toggle("labels-on", zoom >= LABEL_MIN_ZOOM);
  for (const cl of clusterVenues(state.venues, zoom)) {
    (cl.venues.length === 1 ? venueMarker(cl.venues[0], zoom) : clusterMarker(cl)).addTo(markerLayer);
  }
}
map.on("zoomend", drawMarkers);

let fittedOnce = false;
function render(data) {
  state.items = data.items;
  state.data = data;
  state.distanceKind = data.distance_kind;
  updateKmLabel();
  clearRoute();
  const open = state.panel ? state.venues.find((x) => x.key === state.panel.key) : null;
  state.venues = buildVenues(data.items);
  state.venueOf.clear();
  for (const v of state.venues) for (const c of v.items) state.venueOf.set(c.id, v);

  // Keep the venue panel open across reloads while any of its competitions is still in the results.
  if (state.panel) {
    const v = open && Venues.stillShowing(state.venues, open.items.map((c) => c.id), state.panel.selectedId);
    if (v) {
      state.panel.key = v.key;
      state.panel.nav = PanelNav.keep(v, state.panel.nav);
      renderVenuePanel(v);
      syncHistory();
      showRoute(v.items[0].id);
    } else closeVenuePanel();
  }
  drawMarkers();

  const inFinland = state.venues.filter((g) => !g.suspicious);
  if ((!fittedOnce || state.fitNext) && inFinland.length) {
    // No animation on the first fit: an animated zoom would swallow a following setView (deep links).
    const animate = fittedOnce;
    fittedOnce = true;
    state.fitNext = false;
    map.fitBounds(L.latLngBounds(inFinland.map((g) => [g.lat, g.lng])), { ...viewPadding(30), maxZoom: state.series ? 11 : 9, animate });
  }

  $("#result-summary").textContent = `Näytetään ${data.count}/${data.visible_total} kilpailua` +
    (!data.has_home
      ? " · Aseta oma sijainti nähdäksesi etäisyydet"
      : data.distance_kind === "driving"
        ? " · Järjestys: ajomatka"
        : " · Järjestys: etäisyys linnuntietä");
  $("#series-chip").hidden = !state.series;
  $("#series-chip-name").textContent = state.series || "";

  const u = data.excluded_unknown;
  const notes = [];
  if (u.registration) notes.push(`${u.registration} kilpailua, joiden ilmoittautumisaika ei ole tiedossa`);
  if (u.duration) notes.push(`${u.duration} kilpailua, joiden kesto ei ole tiedossa`);
  if (u.distance) notes.push(`${u.distance} kilpailua ilman koordinaatteja`);
  let note = notes.length ? "Piilotettu, koska tieto puuttuu: " + notes.join(", ") + ". " : "";
  if (data.has_home && data.driving_status === "unavailable") note += "Ajomatkoja ei saatu reitityspalvelusta, joten etäisyydet ovat linnuntietä. ";
  if (data.has_home && data.driving_status === "partial") note += "Osa ajomatkoista puuttuu (reitityspalvelu ei vastannut); niissä näkyy linnuntie. ";
  if (data.without_location) {
    note += `${data.without_location} kilpailua ilman tunnettua sijaintia näkyy vain listassa (📍?).`;
  }
  $("#unknown-note").textContent = note;

  renderLists();
}

// ---------------------------------------------------------------- list search
function searchTerms() {
  return fold($("#list-search").value).split(/\s+/).filter(Boolean);
}
const matchesAll = (haystack, terms) => terms.every((t) => haystack.includes(t));

// Weekly competitions: a name that says so (viikkokisa, viikkokilpailu, viikkarit, vk-kisat,
// weekly...). Metrix's API gives no competition type, so nothing else is inferred.
const WEEKLY_NAME_RE = /viikkokis|viikkokilp|viikkari|viikkis|wiikko|weekly|\bvk[ -]?kisa/;
const isWeekly = (c) => WEEKLY_NAME_RE.test(fold(c.name));

function compItemHtml(c) {
  return `
      <li data-id="${esc(c.id)}" data-st="${esc(c.registration_status)}" tabindex="0">
        <div class="li-top">
          <span class="li-name">${nameHtml(c)}</span>
          ${distanceHtml(c)}
        </div>
        <div class="li-meta">${esc([dateText(c), c.course_name].filter(Boolean).join(" · "))}</div>
        <div class="li-badges">
          <span class="badge ${REG_CLASS[c.registration_status]}">${esc(regLabel(c))}</span>
          ${c.pdga_tier ? `<span class="badge">PDGA ${esc(c.pdga_tier)}</span>` : ""}
          ${c.duration_days > 1 ? `<span class="badge">${c.duration_days} pv</span>` : ""}
          ${c.coords_suspicious ? '<span class="badge warn-badge">⚠ sijainti?</span>' : ""}
          ${c.lat == null ? '<span class="badge loc-badge" title="Sijainti tuntematon – ei karttamerkkiä">📍?</span>' : ""}
          ${c.location_source === "nominatim" ? '<span class="badge loc-badge" title="Likimääräinen sijainti (OpenStreetMap)">📍≈</span>' : ""}
        </div>
        <div class="li-details" hidden></div>
      </li>`;
}

function renderLists() {
  const data = state.data;
  if (!data) return;
  const terms = searchTerms();
  const byId = new Map(data.items.map((c) => [c.id, c]));
  const items = terms.length
    ? data.items.filter((c) => matchesAll(fold([c.name, c.course_name, c.location_note].join(" ")), terms))
    : data.items;
  const series = terms.length
    ? data.series.filter((s) =>
        matchesAll(
          fold([s.name, ...s.venues, ...s.event_ids.map((id) => byId.get(id)).filter(Boolean).map((c) => c.name)].join(" ")),
          terms,
        ),
      )
    : data.series;
  $("#tab-comps").textContent = terms.length ? `Kilpailut (${items.length}/${data.count})` : `Kilpailut (${data.count})`;
  $("#tab-series").textContent = terms.length ? `Sarjat (${series.length}/${data.series.length})` : `Sarjat (${data.series.length})`;
  renderSeries(series, terms.length > 0);
  const empty = terms.length ? "Ei hakutuloksia. Haku koskee vain listaa, ei karttaa." : "Ei tuloksia. Kokeile muuttaa suodattimia.";

  $("#comp-list").innerHTML = items.length ? items.map(compItemHtml).join("") : `<li class="empty">${empty}</li>`;

  const weekly = items.filter(isWeekly);
  const weeklyTotal = data.items.filter(isWeekly).length;
  $("#tab-weekly").textContent = terms.length ? `Viikkokisat (${weekly.length}/${weeklyTotal})` : `Viikkokisat (${weeklyTotal})`;
  $("#weekly-list").innerHTML =
    '<li class="empty list-note">Kilpailut, joiden nimessä on viikkokisa, viikkokilpailu, viikkarit, vk-kisat tai weekly.</li>' +
    (weekly.length ? weekly.map(compItemHtml).join("") : `<li class="empty">${terms.length ? "Ei hakutuloksia." : "Ei viikkokisoja näillä suodattimilla."}</li>`);
}
$("#list-search").addEventListener("input", debounce(renderLists, 120));

// ---------------------------------------------------------------- series view
function renderSeries(series, searching = false) {
  const ul = $("#series-list");
  if (!series.length) {
    ul.innerHTML = `<li class="empty">${searching ? "Ei hakutuloksia." : "Ei tuloksia. Kokeile muuttaa suodattimia."}</li>`;
    return;
  }
  const byId = new Map(state.items.map((c) => [c.id, c]));
  ul.innerHTML = series
    .map((s) => {
      const venues = s.venues.slice(0, 3).join(", ") + (s.venues.length > 3 ? ` +${s.venues.length - 3}` : "");
      const range = s.first_date === s.last_date ? fmtDate(s.first_date) : `${fmtDate(s.first_date)} – ${fmtDate(s.last_date)}`;
      const events = s.event_ids
        .map((id) => byId.get(id))
        .filter(Boolean)
        .map(
          (c) => `<li data-id="${esc(c.id)}" tabindex="0"><span class="dot ${REG_CLASS[c.registration_status]}"></span>
            <b>${esc(dateText(c))}</b> ${esc(c.name.split(" → ").slice(1).join(" → ") || c.name)}
            <span class="muted">· ${esc((c.course_name || "paikka ei tiedossa").split(" → ")[0])}${
              c.distance_km != null ? ` · ${distanceShort(c)}` : c.lat == null ? " · 📍?" : ""
            }</span><div class="li-details" hidden></div></li>`,
        )
        .join("");
      return `
      <li class="series-card" data-series="${esc(s.name)}">
        <div class="li-top">
          <span class="li-name">${esc(s.name)}</span>
          <span class="li-dist">${s.nearest_km != null ? `lähin ${state.distanceKind === "driving" ? "🚗 " : ""}${s.nearest_km} km` : ""}</span>
        </div>
        <div class="li-meta">${s.count} osakilpailua · ${esc(range)}${venues ? " · " + esc(venues) : ""}</div>
        <div class="li-meta">Seuraava: ${esc(fmtDate(s.next.date_start))}
          <span class="badge ${REG_CLASS[s.next.registration_status]}">${esc(regLabel(byId.get(s.next.id) ?? s.next))}</span>
          ${s.unlocated ? `<span class="badge loc-badge">${s.unlocated} × 📍?</span>` : ""}
        </div>
        <div class="series-actions">
          <button type="button" data-act="toggle">Osakilpailut ▾</button>
          <button type="button" data-act="map">Näytä kartalla</button>
          ${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">Metrix ↗</a>` : ""}
        </div>
        <ol class="series-events comp-list" hidden>${events}</ol>
      </li>`;
    })
    .join("");
}

function setSeries(name) {
  state.series = name;
  state.fitNext = true;
  loadCompetitions();
}

$("#series-list").addEventListener("click", (e) => {
  if (e.target.closest(".li-details a, .li-details button")) return;
  const ev = e.target.closest(".series-events li[data-id]");
  if (ev) {
    openCompetition(ev);
    return;
  }
  const btn = e.target.closest("button[data-act]");
  if (!btn) return;
  const card = btn.closest(".series-card");
  if (btn.dataset.act === "toggle") {
    const ol = card.querySelector(".series-events");
    ol.hidden = !ol.hidden;
    btn.textContent = ol.hidden ? "Osakilpailut ▾" : "Osakilpailut ▴";
  } else if (btn.dataset.act === "map") {
    setSeries(card.dataset.series);
  }
});
$("#series-chip-clear").addEventListener("click", () => {
  state.series = null;
  state.fitNext = true;
  loadCompetitions();
});
// "Näytä sarjan osakilpailut" in the venue panel and inline details.
document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-series]");
  if (!b) return;
  closeVenuePanel();
  setSeries(b.dataset.series);
  showTab("comps");
});

const TABS = { comps: "#comp-list", series: "#series-list", weekly: "#weekly-list" };
function showTab(which) {
  if (!Object.prototype.hasOwnProperty.call(TABS, which)) which = "comps";
  for (const [name, sel] of Object.entries(TABS)) {
    $(sel).hidden = name !== which;
    $("#tab-" + name).classList.toggle("active", name === which);
  }
  try {
    localStorage.setItem("resultsTab", which);
  } catch {}
}
for (const name of Object.keys(TABS)) $("#tab-" + name).addEventListener("click", () => showTab(name));
{
  // ?tab=series|weekly deep link, otherwise the last used tab.
  let tab = new URLSearchParams(location.search).get("tab");
  try {
    tab = tab || localStorage.getItem("resultsTab");
  } catch {}
  if (tab) showTab(tab);
}

// Open a competition: show its venue panel, or details inline if it has no location.
function openCompetition(li) {
  const id = +li.dataset.id;
  if (state.venueOf.has(id)) {
    focusCompetition(id);
    return;
  }
  const box = li.querySelector(".li-details");
  if (!box) return;
  if (box.hidden) {
    const c = state.items.find((x) => x.id === id);
    if (c) box.innerHTML = detailsHtml(c);
  }
  box.hidden = !box.hidden;
}

// Opened from a list or a deep link: the panel takes the left half (the list stays
// visible) and the map moves so that the venue sits in the uncovered part.
function focusCompetition(id) {
  const v = state.venueOf.get(id);
  if (v) openVenue(v, { selectedId: id, recenter: true });
}

// ---------------------------------------------------------------- venue panel
const panelEl = $("#venue-panel");
// Where the panel covers the whole window, it shows one level at a time (static/panel-nav.js).
const fullWidthQuery = window.matchMedia("(max-width: 1000px)");
const panelIsFullWidth = () => fullWidthQuery.matches;
const panelVenue = () => state.venues.find((v) => v.key === state.panel?.key);

// Fit-bounds padding that keeps the content out from under the open panel.
function viewPadding(pad) {
  const out = { paddingTopLeft: [pad, pad], paddingBottomRight: [pad, pad] };
  if (!state.panel || panelIsFullWidth()) return out;
  const m = map.getContainer().getBoundingClientRect();
  const half = window.innerWidth / 2;
  if (state.panel.side === "left") out.paddingTopLeft = [Math.max(0, half - m.left) + pad, pad];
  else out.paddingBottomRight = [Math.max(0, m.right - half) + pad, pad];
  return out;
}

// The panel opens on the half of the screen where the clicked marker is not, so the
// map does not have to move.
function panelSideFor(latlng) {
  const m = map.getContainer().getBoundingClientRect();
  return m.left + map.latLngToContainerPoint(latlng).x > window.innerWidth / 2 ? "left" : "right";
}

function centerInVisibleMap(latlng) {
  const zoom = Math.max(map.getZoom(), LABEL_MIN_ZOOM);
  const pad = viewPadding(0);
  const shift = (pad.paddingTopLeft[0] - pad.paddingBottomRight[0]) / 2;
  const target = map.project(latlng, zoom).subtract([shift, 0]);
  map.setView(map.unproject(target, zoom), zoom);
}

// `selectedId`: a competition opened from the results or a link, which shows at once.
function openVenue(venue, { selectedId = null, recenter = false } = {}) {
  const nav = selectedId == null ? PanelNav.start(venue) : PanelNav.startAt(venue, selectedId);
  showPanel(venue, nav, { selectedId, recenter });
}

// `depth`: the panel's entries in the browser history so far (see syncHistory).
function showPanel(venue, nav, { selectedId = null, recenter = false, depth = state.panel?.depth ?? 0 }) {
  const latlng = L.latLng(venue.lat, venue.lng);
  const side = recenter ? "left" : panelSideFor(latlng);
  state.panel = {
    key: venue.key,
    selectedId: selectedId ?? venue.items[0].id, // shown beside the list on a wide screen
    picked: selectedId, // the competition last opened, marked in the lists of a narrow screen
    side,
    nav,
    scroll: new Map(), // where each list of a narrow screen was scrolled, by course, for Back
    depth,
    drawn: null, // the level of a narrow screen drawn last (see renderPanelLevel)
  };
  panelEl.dataset.side = side;
  panelEl.hidden = false;
  renderVenuePanel(venue);
  if (recenter) centerInVisibleMap(latlng);
  drawMarkers(); // highlights the venue and keeps it out of clusters
  showRoute(venue.items[0].id);
  syncHistory();
}

// Closes the panel, and its entries in the browser history go with it.
function closeVenuePanel() {
  if (!state.panel) return;
  const { depth } = state.panel;
  hidePanel();
  if (depth) history.go(-depth);
}

function hidePanel() {
  state.panel = null;
  panelEl.hidden = true;
  clearRoute();
  drawMarkers();
}

const fmtDayShort = (iso) => new Date(iso + "T00:00:00").toLocaleDateString("fi-FI", { weekday: "short", day: "numeric", month: "numeric" });
const fmtDayLong = (iso) =>
  new Date(iso + "T00:00:00").toLocaleDateString("fi-FI", { weekday: "short", day: "numeric", month: "numeric", year: "numeric" });
const hasTime = (c) => c.start_time && c.start_time !== "00:00";
const isMultiDay = (c) => c.date_end && c.date_end !== c.date_start;
// "Series → Event" split into its parts.
function nameParts(c) {
  if (!c.name) return { series: "", title: UNNAMED };
  const i = c.name.indexOf(" → ");
  return c.parent_name && i >= 0 ? { series: c.name.slice(0, i), title: c.name.slice(i + 3) } : { series: "", title: c.name };
}

function fact(label, main, sub = "", cls = "") {
  return `<div class="fact"><dt>${label}</dt><dd class="${cls}">${main}${sub ? `<small>${sub}</small>` : ""}</dd></div>`;
}

function panelFactsHtml(c) {
  const out = [];
  out.push(
    isMultiDay(c)
      ? fact("Ajankohta", `${esc(fmtDayShort(c.date_start))} – ${esc(fmtDayLong(c.date_end))}`, c.duration_days ? `${c.duration_days} päivää` : "")
      : fact("Ajankohta", esc(fmtDayLong(c.date_start)), hasTime(c) ? `klo ${esc(c.start_time)}` : ""),
  );
  out.push(fact("Ilmoittautuminen", esc(regLabel(c)), esc(regWhen(c)), REG_CLASS[c.registration_status] ?? ""));
  const players = playersText(c);
  if (players) out.push(fact("Ilmoittautuneet", esc(players), "paikkamäärä näkyy Metrixissä"));
  if (c.distance_km == null) out.push(fact("Etäisyys", "Ei tiedossa", "aseta oma sijainti"));
  else if (c.distance_kind === "driving")
    out.push(fact("Etäisyys", `${c.distance_km} km`, `noin ${esc(fmtDuration(c.drive_minutes))} ajaen · linnuntietä ${c.straight_km} km`));
  else out.push(fact("Etäisyys", `${c.distance_km} km`, "linnuntietä"));
  out.push(fact("Rata", esc(c.course_name || "Ei tiedossa"), "", (c.course_name || "").length > 26 ? "long" : ""));
  return out.join("");
}

function panelDetailHtml(c) {
  const { series, title } = nameParts(c);
  return `
    ${series ? `<p class="vp-series">${esc(series)}</p>` : ""}
    <h3>${esc(title)}</h3>
    <div class="vp-badges">
      <span class="badge ${REG_CLASS[c.registration_status]}">${esc(regLabel(c))}</span>
      ${c.pdga_tier ? `<span class="badge">PDGA ${esc(c.pdga_tier)}</span>` : ""}
    </div>
    <dl class="vp-facts">${panelFactsHtml(c)}</dl>
    ${c.comment ? `<section class="vp-section"><h4>Lisätiedot</h4><p class="vp-comment">${esc(c.comment)}</p></section>` : ""}
    ${locationNote(c)}
    ${c.coords_suspicious ? '<p class="warn">⚠ Radan koordinaatit ovat Metrixissä Suomen ulkopuolella – sijainti ja etäisyys ovat todennäköisesti väärin.</p>' : ""}
    <div class="vp-actions">
      <a class="vp-btn primary" href="${esc(c.url)}" target="_blank" rel="noopener">Avaa Metrixissä ↗</a>
      ${c.distance_kind === "driving" ? '<button type="button" class="vp-btn" data-fit-route>Näytä reitti kartalla</button>' : ""}
      ${c.parent_name ? `<button type="button" class="vp-btn" data-series="${esc(c.parent_name)}">Näytä sarjan osakilpailut</button>` : ""}
    </div>`;
}

// A course of a venue with several, in its own colour. style.css has COURSE_COLOURS of them (.crs).
const COURSE_COLOURS = 6;
function courseChipHtml(k, count) {
  return `<span class="crs" data-slot="${k.slot % COURSE_COLOURS}" title="${esc(k.name)}"><span class="crs-name">${esc(k.label)}</span>${
    count ? `<b>${count}</b>` : ""
  }</span>`;
}

// `course` is the competition's course when its venue has several.
function panelRowHtml(c, active, course = null) {
  const { series, title } = nameParts(c);
  const when = isMultiDay(c) ? `${fmtDayShort(c.date_start)} – ${fmtDayShort(c.date_end)}` : `${fmtDayShort(c.date_start)}${hasTime(c) ? ` klo ${c.start_time}` : ""}`;
  return `<li data-id="${esc(c.id)}" data-st="${esc(c.registration_status)}" tabindex="0" class="${active ? "active" : ""}">
      <span class="vp-row-date">${esc(when)}</span>
      <span class="vp-row-name">${esc(title)}</span>
      ${course ? courseChipHtml(course) : ""}
      ${series ? `<span class="vp-row-series">${esc(series)}</span>` : ""}
      <span class="vp-row-status">${esc(regLabel(c))}</span>
    </li>`;
}

// "8 kilpailua · 5 rataa · 120 km · likimääräinen sijainti"
function venueSubHtml(venue) {
  const sub = [nComps(venue.items.length), venue.courseCount > 1 ? nCourses(venue.courseCount) : "", distanceShort(venue.items[0])];
  const approx = venue.approx ? ' · <span title="Sijainti päätelty radan nimestä">likimääräinen sijainti</span>' : "";
  return sub.filter(Boolean).map(esc).join(" · ") + approx;
}
const CLOSE_BTN = '<button type="button" class="vp-close" data-close aria-label="Sulje" title="Sulje (Esc)">✕</button>';

function renderVenuePanel(venue) {
  const stepwise = panelIsFullWidth();
  panelEl.classList.toggle("levels", stepwise);
  if (stepwise) return renderPanelLevel(venue);
  state.panel.drawn = null;
  const items = venue.items;
  const sel = items.find((c) => c.id === state.panel.selectedId) || items[0];
  state.panel.selectedId = sel.id;
  // The chips tell the courses apart, and from them the competitions on an unknown course.
  const courses = venue.courses.length > 1 ? venue.courses : [];
  const many = items.length > 1;
  const courseOf = (c) => (courses.length ? Venues.courseOf(venue, c) : null);
  panelEl.innerHTML = `
    <header class="vp-head">
      <div>
        <h2>${esc(venue.name)}</h2>
        <p class="vp-sub">${venueSubHtml(venue)}</p>
        ${courses.length ? `<ul class="vp-courses">${courses.map((k) => `<li>${courseChipHtml(k, k.count)}</li>`).join("")}</ul>` : ""}
      </div>
      ${CLOSE_BTN}
    </header>
    <div class="vp-body${many ? "" : " single"}">
      ${many ? `<ol class="vp-list">${items.map((c) => panelRowHtml(c, c.id === sel.id, courseOf(c))).join("")}</ol>` : ""}
      <article class="vp-detail">${panelDetailHtml(sel)}</article>
    </div>`;
  panelEl.querySelector(".vp-list li.active")?.scrollIntoView({ block: "nearest" });
}

// "3 kilpailua · seuraava la 20.12." or, for one, "1 kilpailu · la 20.12."
const countAndNext = (n, next) => `${nComps(n)} · ${n > 1 ? "seuraava " : ""}${fmtDayShort(next.date_start)}`;
const courseDotHtml = (k) => `<span class="vp-dot" data-slot="${k.slot % COURSE_COLOURS}"></span>`;

// The choice of a course: all of the venue's competitions first, then its courses, busiest first.
function courseChoicesHtml(venue) {
  // attrsHtml, dotHtml and nameHtml are HTML, escaped by the caller.
  const row = (attrsHtml, dotHtml, nameHtml, count, next) => `<li><button type="button" class="vp-choice" ${attrsHtml}>${dotHtml}
      <span class="vp-choice-name">${nameHtml}</span>
      <span class="vp-choice-meta">${esc(countAndNext(count, next))}</span>
    </button></li>`;
  const all = row("data-all", '<span class="vp-dot vp-dot-all"></span>', "Kaikki kilpailut", venue.items.length, venue.items[0]);
  const courses = PanelNav.courseRows(venue).map((k) => row(`data-course="${esc(k.name)}"`, courseDotHtml(k), esc(k.label), k.count, k.next));
  return all + courses.join("");
}

// A narrow screen: the top level of state.panel.nav, with Back to the level below it.
function renderPanelLevel(venue) {
  const { nav } = state.panel;
  const top = nav[nav.length - 1];
  const below = nav[nav.length - 2];
  if (top.level === "detail") state.panel.selectedId = state.panel.picked = top.id;
  const backRow = below
    ? `<div class="vp-nav"><button type="button" class="vp-back" data-back>‹ ${below.level === "courses" ? "Radat" : "Kilpailut"}</button>${CLOSE_BTN}</div>`
    : "";
  // titleHtml and subHtml are HTML, escaped by the caller.
  const head = (titleHtml, subHtml, cls = "") => `${backRow}
    <header class="vp-head${cls}">
      <div><h2 tabindex="-1">${titleHtml}</h2>${subHtml ? `<p class="vp-sub">${subHtml}</p>` : ""}</div>
      ${below ? "" : CLOSE_BTN}
    </header>`;
  let html;
  if (top.level === "courses") {
    html = `${head(esc(venue.name), venueSubHtml(venue))}<div class="vp-body"><ul class="vp-choices">${courseChoicesHtml(venue)}</ul></div>`;
  } else if (top.level === "list") {
    const items = PanelNav.listItems(venue, top.course);
    // A list of all of the competitions tells their courses apart with the chips, as on a wide screen.
    const chips = top.course === PanelNav.ALL && venue.courses.length > 1;
    const rows = items.map((c) => panelRowHtml(c, c.id === state.panel.picked, chips ? Venues.courseOf(venue, c) : null));
    let titleHtml = esc(venue.name);
    let subHtml = venueSubHtml(venue);
    if (below) {
      const course = venue.courses.find((k) => k.name === top.course);
      titleHtml = course ? courseDotHtml(course) + esc(course.label) : "Kaikki kilpailut";
      subHtml = `${esc(venue.name)} · ${nComps(items.length)}`;
    }
    html = `${head(titleHtml, subHtml)}<div class="vp-body"><ol class="vp-list">${rows.join("")}</ol></div>`;
  } else {
    const c = venue.items.find((x) => x.id === top.id);
    html = `${head(esc(venue.name), "", " vp-head-line")}<div class="vp-body"><article class="vp-detail">${panelDetailHtml(c)}</article></div>`;
  }
  // New data draws the same level again: it keeps its scroll position and the focus.
  const drawn = JSON.stringify(top);
  if (state.panel.drawn === drawn) return redrawInPlace(html);
  state.panel.drawn = drawn;
  panelEl.innerHTML = html;
  const list = panelEl.querySelector(".vp-list");
  if (list) {
    list.scrollTop = state.panel.scroll.get(top.course) ?? 0;
    list.querySelector("li.active")?.scrollIntoView({ block: "nearest" });
  }
  panelEl.querySelector(".vp-head h2").focus({ preventScroll: true });
}

// The level shown, drawn anew: what was scrolled stays scrolled, and the focus stays on the
// same row or button (or, if that is gone, in the panel).
function redrawInPlace(html) {
  const scrolled = panelEl.querySelector(".vp-body > *")?.scrollTop ?? 0;
  const focused = panelEl.contains(document.activeElement) ? focusSelector(document.activeElement) : null;
  panelEl.innerHTML = html;
  panelEl.querySelector(".vp-body > *").scrollTop = scrolled;
  if (focused) (panelEl.querySelector(focused) ?? panelEl.querySelector(".vp-head h2")).focus({ preventScroll: true });
}

// A selector that finds a focused element of the panel again after the panel is drawn anew.
function focusSelector(el) {
  const attr = ["data-id", "data-course", "data-all", "data-back", "data-close", "data-series"].find((a) => el.hasAttribute(a));
  return attr ? `[${attr}="${CSS.escape(el.getAttribute(attr))}"]` : ".vp-head h2";
}

// One level forward or back on a narrow screen. A list being left keeps its scroll position.
function goTo(venue, nav) {
  const top = state.panel.nav[state.panel.nav.length - 1];
  const list = panelEl.querySelector(".vp-list");
  if (list && top.level === "list") state.panel.scroll.set(top.course, list.scrollTop);
  state.panel.nav = nav;
  renderVenuePanel(venue);
  syncHistory();
}

function panelBack() {
  const nav = PanelNav.back(state.panel.nav);
  if (!nav.length) return closeVenuePanel();
  goTo(panelVenue(), nav);
}

// A competition picked in the panel's list: on a narrow screen it opens on a level of its own.
function pickInPanel(id) {
  const venue = panelVenue();
  if (!venue) return;
  state.panel.picked = id;
  if (panelIsFullWidth()) return goTo(venue, PanelNav.pick(state.panel.nav, id));
  // A wide screen shows it beside the list. Should the window narrow, the panel opens on it.
  state.panel.nav = PanelNav.startAt(venue, id);
  selectInPanel(id);
}

function selectInPanel(id) {
  const c = panelVenue()?.items.find((x) => x.id === id);
  if (!c) return;
  state.panel.selectedId = id;
  panelEl.querySelectorAll(".vp-list li").forEach((li) => li.classList.toggle("active", +li.dataset.id === id));
  const detail = panelEl.querySelector(".vp-detail");
  detail.innerHTML = panelDetailHtml(c);
  detail.scrollTop = 0;
}
panelEl.addEventListener("click", (e) => {
  if (e.target.closest("[data-close]")) return closeVenuePanel();
  if (e.target.closest("[data-back]")) return panelBack();
  const venue = panelVenue();
  if (!venue) return;
  if (e.target.closest("[data-all]")) return goTo(venue, PanelNav.chooseAll(state.panel.nav));
  const course = e.target.closest("[data-course]");
  if (course) return goTo(venue, PanelNav.chooseCourse(venue, state.panel.nav, course.dataset.course));
  const li = e.target.closest(".vp-list li[data-id]");
  if (li) pickInPanel(+li.dataset.id);
});
panelEl.addEventListener("keydown", (e) => {
  const li = e.target.closest(".vp-list li[data-id]");
  if (!li) return;
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    pickInPanel(+li.dataset.id);
  } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const next = e.key === "ArrowDown" ? li.nextElementSibling : li.previousElementSibling;
    if (next) {
      next.focus();
      // A wide screen shows the competition beside the list. A narrow one opens it on Enter.
      if (!panelIsFullWidth()) pickInPanel(+next.dataset.id);
    }
  }
});
// Crossing the width at which the panel covers the window switches between levels and the split view.
fullWidthQuery.addEventListener("change", () => {
  const venue = panelVenue();
  if (!venue) return;
  renderVenuePanel(venue);
  syncHistory();
});

// ---------------------------------------------------------------- venue panel in the browser history
// On a narrow screen each level of the panel is an entry in the browser history, so the phone's
// Back goes one level back and, from the first level, closes the panel; only then does it leave
// the page. The address stays the same.
// The page changes first and the history follows it (syncHistory), also on "‹" and ✕. A popstate
// is then either the browser's own Back or Forward, which the page follows, or the echo of the
// page's own history.go, which finds the panel at the entry's depth already.
// An entry keeps its levels and the venue's competitions, to open the panel again on Forward or
// a reload.
function historyEntry(depth) {
  return { fgPanel: { depth, nav: state.panel.nav.slice(0, depth), ids: panelVenue().items.map((c) => c.id) } };
}

// One entry for each level on a narrow screen. A wide screen leaves the history as it is.
function syncHistory() {
  if (!state.panel || !panelIsFullWidth()) return;
  const levels = state.panel.nav.length;
  const { depth } = state.panel;
  if (levels > depth) for (let k = depth + 1; k <= levels; k++) history.pushState(historyEntry(k), "");
  else if (levels < depth) history.go(levels - depth);
  else history.replaceState(historyEntry(levels), "");
  state.panel.depth = levels;
}

// The panel as an entry of the history left it: Forward to a closed panel, or a reload, which
// centres the map on the venue as a link does.
function reopenFrom(entry, { recenter = false } = {}) {
  const top = entry.nav[entry.nav.length - 1];
  const venue = Venues.stillShowing(state.venues, entry.ids, top?.level === "detail" ? top.id : null);
  // Its competitions are no longer in the results: its entries are left behind, as a closed panel's are.
  if (!venue) return history.go(-entry.depth);
  const nav = PanelNav.keep(venue, entry.nav);
  const last = nav[nav.length - 1];
  showPanel(venue, nav, { selectedId: last.level === "detail" ? last.id : null, recenter, depth: entry.depth });
}

window.addEventListener("popstate", (e) => {
  const entry = e.state?.fgPanel ?? null;
  if (!state.panel) {
    if (entry) reopenFrom(entry);
    return;
  }
  const depth = entry ? entry.depth : 0;
  const { nav } = state.panel;
  state.panel.depth = depth;
  if (depth === 0) return hidePanel();
  if (depth === nav.length) return syncHistory(); // the entry gets what the panel shows now
  const venue = panelVenue();
  if (!venue) return;
  // Back keeps the levels below as they are, Forward takes them from the entry.
  goTo(venue, depth < nav.length ? nav.slice(0, depth) : PanelNav.keep(venue, entry.nav));
});

// ---------------------------------------------------------------- driving route
const routeLayer = L.layerGroup().addTo(map);
let routeLine = null;
let routeSeq = 0;
function clearRoute() {
  routeSeq++;
  routeLayer.clearLayers();
  routeLine = null;
}
async function showRoute(competitionId) {
  clearRoute();
  if (!state.home || state.distanceKind !== "driving") return;
  const seq = routeSeq;
  try {
    const r = await api("/api/route?competition_id=" + competitionId);
    if (seq !== routeSeq) return;
    L.polyline(r.coords, { className: "route-casing", weight: 8, interactive: false }).addTo(routeLayer);
    routeLine = L.polyline(r.coords, { className: "route-line", weight: 4, interactive: false }).addTo(routeLayer);
  } catch {
    /* route not available: the panel still shows the distance */
  }
}
document.addEventListener("click", (e) => {
  if (e.target.closest("button[data-fit-route]") && routeLine) map.fitBounds(routeLine.getBounds(), viewPadding(40));
});
if (!STATIC_SITE) map.attributionControl.addAttribution('reititys <a href="https://project-osrm.org/">OSRM</a>');
for (const sel of ["#comp-list", "#series-list", "#weekly-list"]) {
  $(sel).addEventListener("keydown", (e) => {
    const li = e.target.closest("li[data-id]");
    if (li && e.key === "Enter") openCompetition(li);
  });
}
for (const sel of ["#comp-list", "#weekly-list"]) {
  $(sel).addEventListener("click", (e) => {
    if (e.target.closest(".li-details a, .li-details button")) return;
    const li = e.target.closest("li[data-id]");
    if (li) openCompetition(li);
  });
}

let loadSeq = 0;
async function loadCompetitions() {
  const seq = ++loadSeq;
  updateFilterIndicators();
  try {
    const data = await api("/api/competitions?" + readFilters().toString());
    if (seq === loadSeq) render(data);
  } catch (e) {
    $("#result-summary").textContent = "Kilpailujen lataus epäonnistui.";
  }
}

// ---------------------------------------------------------------- status / refresh
async function refreshStatus() {
  const s = await api("/api/status");
  state.window = s.window;
  const el = $("#status-text");
  const btn = $("#refresh-btn");
  if (s.sync.running) {
    el.textContent = s.sync.total
      ? `Päivitetään… ${s.sync.done}/${s.sync.total}`
      : "Päivitetään…";
    btn.disabled = true;
    if (!state.pollTimer) state.pollTimer = setInterval(refreshStatus, 3000);
  } else {
    btn.disabled = false;
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    const failed = s.last_run && s.last_run.status === "error";
    el.textContent = s.last_success_at
      ? `Päivitetty ${fmtDateTime(s.last_success_at)}${failed ? " · viimeisin päivitys epäonnistui" : ""}${s.stale ? " · tiedot voivat olla vanhentuneet" : ""}`
      : failed
        ? "Päivitys epäonnistui – yritä uudelleen"
        : "Ei dataa vielä";
    if (s.last_success_at && s.last_success_at !== state.lastSuccess) {
      state.lastSuccess = s.last_success_at;
      // init() does the first load itself. After that, new data (or the first data
      // after a failed first load) is loaded here.
      if (state.initialized) {
        applyWindow(s.window);
        loadCompetitions();
      }
    }
  }
  return s;
}

$("#refresh-btn").addEventListener("click", async () => {
  const r = await api("/api/refresh", { method: "POST" });
  if (!r.started && r.reason === "cooldown") {
    $("#status-text").textContent = `Päivitetty juuri, yritä uudelleen ${Math.ceil(r.retry_after_s / 60)} min päästä`;
    return;
  }
  setTimeout(refreshStatus, 500);
});

// ---------------------------------------------------------------- date presets
const datePresetEl = $("#f-date-preset");
let datePresetsShown = ""; // the presets the menu was last built from

// Today's presets (static/date-presets.js); "Kaikki" covers the fetched window.
function datePresets() {
  const t = new Date();
  return DatePresets.list(new Date(t.getFullYear(), t.getMonth(), t.getDate()), state.window);
}

// The menu shows the preset the date fields match, or "Oma aikaväli". Its labels follow the day.
function syncDatePreset() {
  const presets = datePresets();
  const chosen = datePresetEl.value; // read before a rebuild resets it
  const shown = JSON.stringify(presets);
  if (shown !== datePresetsShown) {
    datePresetEl.innerHTML =
      presets.map((p) => `<option value="${p.id}">${esc(p.label)}</option>`).join("") +
      '<option value="custom" disabled hidden>Oma aikaväli</option>';
    datePresetsShown = shown;
  }
  const fields = { from: $("#f-date-from").value, to: $("#f-date-to").value, weekends: $("#f-weekends").checked };
  const match = DatePresets.matching(presets, fields, chosen);
  datePresetEl.value = match ? match.id : "custom";
}

datePresetEl.addEventListener("change", () => {
  const p = datePresets().find((x) => x.id === datePresetEl.value);
  if (!p) return;
  $("#f-date-from").value = p.from;
  $("#f-date-to").value = p.to;
  $("#f-weekends").checked = p.weekends;
  loadCompetitions();
});

// The labels name days, so they follow the date while the page stays open: when it is shown again,
// and at midnight. Dates already picked stay as they are; if they no longer match a preset, the
// menu reads "Oma aikaväli".
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) syncDatePreset();
});
(function atMidnight() {
  const now = new Date();
  const next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, 0, 0, 5);
  setTimeout(() => {
    syncDatePreset();
    atMidnight();
  }, next - now);
})();

// ---------------------------------------------------------------- collapsible sections
const SECTION_STORE = "filterSections";
function loadSectionState() {
  let saved = {};
  try {
    saved = JSON.parse(localStorage.getItem(SECTION_STORE) || "{}");
  } catch {}
  // On a phone the filters sit between the map and the list: start with them folded.
  const narrow = window.matchMedia("(max-width: 700px)").matches;
  document.querySelectorAll("details.fsec").forEach((d) => {
    if (d.dataset.key in saved) d.open = !!saved[d.dataset.key];
    else if (narrow) d.open = false;
  });
}
function saveSectionState() {
  const out = {};
  document.querySelectorAll("details.fsec").forEach((d) => (out[d.dataset.key] = d.open));
  try {
    localStorage.setItem(SECTION_STORE, JSON.stringify(out));
  } catch {}
}
document.querySelectorAll("details.fsec").forEach((d) => d.addEventListener("toggle", saveSectionState));
$("#sections-open").addEventListener("click", () => document.querySelectorAll("details.fsec").forEach((d) => (d.open = true)));
$("#sections-close").addEventListener("click", () => document.querySelectorAll("details.fsec").forEach((d) => (d.open = false)));
loadSectionState();

// A dot on a section header tells that its filter is active (useful when collapsed).
function updateFilterIndicators() {
  const w = state.window || {};
  const active = {
    dates: $("#f-date-from").value !== (w.from ?? "") || $("#f-date-to").value !== (w.to ?? "") || $("#f-weekends").checked,
    home: !!state.home && +$("#f-max-km").value < MAX_KM_NO_LIMIT,
    registration: document.querySelector("input[name=f-reg]:checked").value !== "any",
    duration: !!($("#f-min-days").value || $("#f-max-days").value),
  };
  document.querySelectorAll("details.fsec").forEach((d) => d.classList.toggle("is-active", !!active[d.dataset.key]));
  syncDatePreset();
}

// ---------------------------------------------------------------- init
// Limits of the date inputs follow the fetched window.
function applyWindow(w) {
  $("#f-date-to").max = w.to;
  $("#f-date-from").min = w.from;
}
(async function init() {
  // Polled every minute from the start; while a sync runs, refreshStatus polls faster itself.
  setInterval(() => refreshStatus().catch(() => {}), 60000);
  try {
    const s = await refreshStatus();
    state.lastSuccess = s.last_success_at;
    state.home = await api("/api/home");
    renderHome();
    resetFilters();
    applyWindow(s.window);
    state.initialized = true;
    // Deep links: ?q=<search text> and ?open=<competition id>
    const params = new URLSearchParams(location.search);
    if (params.get("q")) $("#list-search").value = params.get("q");
    await loadCompetitions();
    // A reload keeps an open venue panel as it was (see syncHistory). Otherwise ?open= opens one.
    if (history.state?.fgPanel) reopenFrom(history.state.fgPanel, { recenter: true });
    else if (params.get("open")) focusCompetition(+params.get("open"));
  } catch (e) {
    console.error(e);
    $("#status-text").textContent = "Sivun lataus epäonnistui – lataa sivu uudelleen";
  }
})();

// ---------------------------------------------------------------- legend
const legend = L.control({ position: "bottomleft" });
function legendHtml() {
  if (!isDiscTheme())
    return `
    <summary>Selite</summary>
    <div><span class="pin st-open"></span>Ilmoittautuminen auki</div>
    <div><span class="pin st-soon"></span>Ei vielä auki</div>
    <div><span class="pin st-closed"></span>Sulkeutunut</div>
    <div><span class="pin st-none"></span>Ei ilmoittautumisaikaa / ei tiedossa</div>
    <div><span class="pin pin-approx st-none"></span>Likimääräinen sijainti (katkoviiva)</div>
    <div class="muted">Numero = kilpailuja radalla tai alueella</div>`;
  const one = (spec) => `<span class="lg-icon">${basketSvg({ status: "unknown", count: null, ...spec }).svg}</span>`;
  return `
    <summary>Selite</summary>
    <div class="lg">${one({ status: "open" })}Ilmoittautuminen auki</div>
    <div class="lg">${one({ status: "not_yet_open" })}Ei vielä auki</div>
    <div class="lg">${one({ status: "closed" })}Sulkeutunut</div>
    <div class="lg">${one({})}Ei ilmoittautumisaikaa / ei tiedossa</div>
    <div class="lg">${one({ approx: true })}Likimääräinen sijainti</div>
    <div class="lg">${one({ status: "open", count: 3 })}Luku = radan kilpailut</div>
    <div class="lg">${one({ status: "open", count: 12, cluster: true })}Useita ratoja – lähennä</div>`;
}
let legendEl = null;
legend.onAdd = () => {
  const d = (legendEl = L.DomUtil.create("details", "legend"));
  d.open = window.matchMedia("(min-width: 1001px)").matches;
  d.innerHTML = legendHtml();
  L.DomEvent.disableClickPropagation(d);
  return d;
};
legend.addTo(map);

// ---------------------------------------------------------------- look (theme) toggle
// The disc theme has no top bar: its status block lives at the top of the left panel.
function applyTheme() {
  const disc = isDiscTheme();
  const status = document.querySelector(".status");
  (disc ? $("#status-slot") : document.querySelector(".topbar")).appendChild(status);
  $("#theme-toggle").textContent = disc ? "Perinteinen ulkoasu" : "Uusi ulkoasu";
  $("#theme-toggle").hidden = STATIC_SITE; // the static site has only the new look
  $("#about-btn").hidden = !STATIC_SITE;
  if (legendEl) legendEl.innerHTML = legendHtml();
  map.invalidateSize();
  if (state.data) render(state.data);
}
$("#theme-toggle").addEventListener("click", () => {
  const next = isDiscTheme() ? "classic" : "disc";
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem("theme", next);
  } catch {}
  applyTheme();
});
applyTheme();
$("#about-btn").addEventListener("click", () => $("#about").showModal());
// A click on the backdrop closes the dialog. The backdrop reports the dialog as its
// target, and so do clicks on the dialog's padding, so the position decides.
$("#about").addEventListener("click", (e) => {
  const dlg = e.currentTarget;
  if (e.target !== dlg) return;
  const r = dlg.getBoundingClientRect();
  const outside = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  if (outside) dlg.close();
});
