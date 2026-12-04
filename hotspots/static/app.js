/* Hotspot Explorer page. No build step: plain script, Leaflet from vendor/.
   Sections: helpers, state, area drawing, getting data, map drawing, timeline, panel, wiring. */
"use strict";

// ---------- helpers ----------
const $ = (s, root = document) => root.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null) e.append(k);
  return e;
};
const DAY = 864e5;
const toNum = (iso) => Math.round(Date.parse(iso + "T00:00:00Z") / DAY);
const toIso = (n) => new Date(n * DAY).toISOString().slice(0, 10);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const nice = (n) => { const d = new Date(n * DAY); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`; };
const num = (v) => (v >= 1e6 ? (v / 1e6).toFixed(v >= 1e7 ? 0 : 1) + " M" : Math.round(v).toLocaleString("en-US"));
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const hhmm = (min) => { const m = ((Math.round(min) % 1440) + 1440) % 1440; return String(Math.floor(m / 60)).padStart(2, "0") + ":" + String(m % 60).padStart(2, "0"); };
const duration = (s) => (s < 90 ? `${Math.max(1, Math.round(s))} seconds` : s < 5400 ? `${Math.round(s / 60)} minutes` : `${(s / 3600).toFixed(1)} hours`);

const SAT_COLOR = {};            // satellite id -> its sensor's colour
const GROUPS = ["VIIRS", "MODIS"];
const GROUP = {                  // filled in start(): colour, outline, label, tip
  VIIRS: { label: "VIIRS", pixel: "375 m pixels" },
  MODIS: { label: "MODIS", pixel: "1 km pixels" },
};
const CONF = ["low", "nominal", "high"];

// ---------- tooltip ----------
const tip = $("#tip");
function showTip(html, x, y) {
  tip.innerHTML = html;
  tip.hidden = false;
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.max(6, Math.min(x + 12, innerWidth - r.width - 6)) + "px";
  tip.style.top = (y + 16 + r.height > innerHeight ? y - r.height - 10 : y + 16) + "px";
}
const hideTip = () => { tip.hidden = true; };
document.addEventListener("mouseover", (e) => {
  const t = e.target.closest("[data-tip]");
  if (!t) return;
  const r = t.getBoundingClientRect();
  showTip(t.dataset.tip, r.left, r.bottom - 8);
});
document.addEventListener("mouseout", (e) => { if (e.target.closest("[data-tip]")) hideTip(); });

// ---------- state ----------
const S = {
  meta: null, start: 0, end: 0, sats: new Set(["N20", "N21", "SNPP"]),
  area: null,            // [[lat, lng], ...] of the drawn polygon
  areaName: null,        // set when the area on the map is a saved one
  example: false,        // the built-in example is showing: read from the package, no download
  hex: null,             // {lat, lon, km}: the place looked at closely (km = centre to corner)
  hexResult: null,       // the reply of /api/compare for it
  hexRef: "whole",       // what the hexagon's chart compares with: whole | near | usual
  cloud: false,          // show the cloud strip
  cloudData: null,       // {key, t0, days, day: [...], night: [...], cells}
  saved: [],             // [{name, points}] from the server
  data: null, frame: 0, trail: 1, speed: 8, playing: false,
  live: null, liveOn: false,   // the world's last 24 hours
  photo: false,                // NASA's image of the selected day under the dots
  photoOpacity: 0.8,
  base: "Grey map, dark",
};
let map, dots, areaLayer = null;
const sat = (id) => S.meta.satellites.find((s) => s.id === id);

function save() {
  try {
    localStorage.setItem("hotspots-state", JSON.stringify({ area: S.area, areaName: S.areaName, hex: S.hex, hexRef: S.hexRef, cloud: S.cloud, example: S.example, start: S.start, end: S.end, sats: [...S.sats], trail: S.trail, base: S.base, liveOn: S.liveOn, photo: S.photo, photoOpacity: S.photoOpacity }));
  } catch (e) { /* no storage */ }
}
function restore() {
  try {
    const o = JSON.parse(localStorage.getItem("hotspots-state") || "null");
    if (!o) return;
    if (Array.isArray(o.area) && o.area.length >= 3) { S.area = o.area; S.areaName = typeof o.areaName === "string" ? o.areaName : null; }
    S.liveOn = o.liveOn === true; S.photo = o.photo === true; S.cloud = o.cloud === true;
    if (S.area && o.hex && [o.hex.lat, o.hex.lon, o.hex.km].every(Number.isFinite)) S.hex = o.hex;
    if (["whole", "near", "usual"].includes(o.hexRef)) S.hexRef = o.hexRef;
    S.example = o.example === true && !!S.area && !!S.meta.example;
    if (Array.isArray(o.sats)) S.sats = new Set(o.sats.filter((s) => sat(s)));
    if (o.start && o.end && o.start <= o.end) { S.start = o.start; S.end = Math.min(o.end, toNum(S.meta.today)); }
    if ([0, 1, 3, 7, 30].includes(o.trail)) S.trail = o.trail;
    if (typeof o.base === "string") S.base = o.base;
    if (o.photoOpacity >= 0.2 && o.photoOpacity <= 1) S.photoOpacity = o.photoOpacity;
  } catch (e) { /* ignore a bad saved state */ }
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).error || msg; } catch (e) { /* not JSON */ }
    throw new Error(msg);
  }
  return res;
}
function setStatus(text, cls = "") {
  const s = $("#status");
  s.textContent = text;
  s.className = "pill " + cls;
}

// ---------- the area ----------
const geometry = () => ({ type: "Polygon", coordinates: [[...S.area, S.area[0]].map(([lat, lng]) => [lng, lat])] });
function areaKm2(pts) {
  const lat0 = pts.reduce((a, p) => a + p[0], 0) / pts.length, kx = 111.32 * Math.cos(lat0 * Math.PI / 180), ky = 110.57;
  let s = 0;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i], b = pts[(i + 1) % pts.length];
    s += a[1] * kx * b[0] * ky - b[1] * kx * a[0] * ky;
  }
  return Math.abs(s) / 2;
}
function showArea() {
  if (areaLayer) { map.removeLayer(areaLayer); areaLayer = null; }
  const has = !!S.area;
  $("#zoom-area").hidden = $("#clear-area").hidden = !has;
  $("#go").disabled = !has;
  if (!draw.active) $("#draw").textContent = has ? "Redraw" : "Draw area";
  showSaved();
  $("#example-row").hidden = has || !S.meta.example;
  if (!has) {
    $("#area-info").textContent = "No area yet. Zoom to the place you care about, then draw around it.";
    return;
  }
  areaLayer = L.polygon(S.area, { color: "#ffffff", weight: 1.6, opacity: 0.9, fillColor: "#ffffff", fillOpacity: 0.04, interactive: false }).addTo(map);
  const km2 = areaKm2(S.area);
  $("#area-info").textContent = `${num(km2)} km² (about ${num(Math.sqrt(km2))} km across).`;
}
function showSaved() {
  const sel = $("#saved");
  if (!S.saved.some((a) => a.name === S.areaName)) S.areaName = null;
  sel.replaceChildren(el("option", { value: "", text: "Saved areas…" }), ...S.saved.map((a) => el("option", { value: a.name, text: a.name })));
  sel.value = S.areaName || "";
  $("#saved-row").hidden = !S.saved.length;
  $("#delete-saved").hidden = !S.areaName;
  $("#save-row").hidden = !S.area || !!S.areaName;
}
async function saveArea() {
  const input = $("#area-name"), name = input.value.trim();
  if (!name) return input.focus();
  try {
    S.saved = (await (await api("/api/areas", { name, points: S.area })).json()).areas;
    S.areaName = (S.saved.find((a) => a.name.toLowerCase() === name.toLowerCase()) || {}).name || null;
    input.value = "";
    showSaved();
    save();
  } catch (e) { setStatus(e.message, "error"); }
}
async function deleteSaved() {
  try {
    S.saved = (await (await api("/api/areas/delete", { name: S.areaName })).json()).areas;
    showSaved();
    save();
  } catch (e) { setStatus(e.message, "error"); }
}
function showExample() {
  const ex = S.meta.example;
  setDrawing(false);
  setArea(ex.points);
  S.example = true;
  S.start = toNum(ex.start); S.end = toNum(ex.end); S.trail = 1;
  for (const s of S.meta.satellites) S.sats.add(s.id);
  syncSensors();
  syncInputs();
  save();
  map.fitBounds(areaLayer.getBounds(), { padding: [30, 30] });
  $("#area-info").textContent = ex.note;
  loadPoints();
}
function setArea(pts, name = null) {
  S.area = pts;
  S.areaName = name;
  S.example = false;
  S.data = null;
  S.hex = null; S.hexResult = null; S.cloudData = null;
  $("#plan").hidden = true;
  showArea();
  showHex();
  save();
  drawAll();
  setStatus(pts ? "Pick dates, then press Show detections" : "Draw an area to begin");
}

const draw = { active: false, pts: [], line: null, guide: null };
function setDrawing(on) {
  draw.active = on;
  draw.pts = [];
  draw.line.setLatLngs([]); draw.guide.setLatLngs([]);
  if (on) { setPicking(false); map.doubleClickZoom.disable(); } else map.doubleClickZoom.enable();
  map.getContainer().style.cursor = on ? "crosshair" : "";
  $("#draw").textContent = on ? "Drawing: double-click to finish" : S.area ? "Redraw" : "Draw area";
  $("#draw").setAttribute("aria-pressed", String(on));
  if (on) setStatus("Click to add corners. Double-click, or click the first corner, to finish. Esc cancels.");
}
function finishDrawing() {
  const pts = draw.pts.map((p) => [+p.lat.toFixed(5), +p.lng.toFixed(5)]);
  setDrawing(false);
  if (pts.length < 3) return setStatus("An area needs at least three corners");
  if (pts.some((p) => p[1] < -180 || p[1] > 180)) return setStatus("Draw the area on one side of the date line (180°)", "error");
  setArea(pts);
}

// ---------- one place looked at closely: a hexagon ----------
/* The hexagon is drawn here the way analysis.py lays out its grid (sinusoidal projection
   centred on the chosen point), so the outline on the map is the cell that is counted. */
const KM_DEG = 111.195, HEX_MIN = 1, HEX_MAX = 60;
let hexLayer = null, nearLayer = null, picking = false;
function hexOutline(h) {
  const out = [];
  for (let k = 0; k < 6; k++) {
    const a = (30 + 60 * k) * Math.PI / 180, lat = h.lat + h.km * Math.sin(a) / KM_DEG;
    out.push([lat, h.lon + h.km * Math.cos(a) / (KM_DEG * Math.cos(lat * Math.PI / 180))]);
  }
  return out;
}
const sliderToKm = (v) => { const km = HEX_MIN * (HEX_MAX / HEX_MIN) ** (v / 100); return km < 10 ? Math.round(km * 10) / 10 : Math.round(km); };
const kmToSlider = (km) => Math.round(100 * Math.log(km / HEX_MIN) / Math.log(HEX_MAX / HEX_MIN));
const hexKm2 = (km) => 1.5 * Math.sqrt(3) * km * km;
const hexSize = (km) => `${+(2 * km).toFixed(1)} km across · ${num(hexKm2(km))} km²`;
function setPicking(on) {
  picking = on;
  if (on && draw.active) setDrawing(false);
  map.getContainer().style.cursor = on ? "crosshair" : "";
  $("#pick-hex").setAttribute("aria-pressed", String(on));
  $("#pick-hex").textContent = on ? "Click a place on the map" : S.hex ? "Move it" : "Pick a place";
  if (on) setStatus("Click a place inside the area. Esc cancels.");
}
const READINGS = [["whole", "whole", "Against the whole area"], ["around", "near", "Against its immediate surroundings"], ["season", "usual", "Against its own season"]];
function showHex() {
  for (const l of [hexLayer, nearLayer]) if (l) map.removeLayer(l);
  hexLayer = nearLayer = null;
  const r = S.hex ? S.hexResult : null;
  if (S.hex) {
    if (r && r.near && r.near.length) nearLayer = L.polygon(r.near.map((p) => [p]), { color: css("--sub"), weight: 1.2, opacity: 0.8, dashArray: "3 4", fillOpacity: 0, interactive: false }).addTo(map);
    hexLayer = L.polygon(hexOutline(S.hex), { color: css("--sub"), weight: 2.2, fillOpacity: 0, interactive: false }).addTo(map);
  }
  const ready = !!(S.data && S.data.days);
  $("#pick-hex").disabled = !ready && !S.hex;
  if (!picking) $("#pick-hex").textContent = S.hex ? "Move it" : "Pick a place";
  $("#clear-hex").hidden = !S.hex;
  $("#hex-size").hidden = !S.hex;
  if (S.hex) { $("#hex-km").value = String(kmToSlider(S.hex.km)); $("#hex-km-text").textContent = hexSize(S.hex.km); }
  $("#sub-hint").hidden = ready || !!S.hex;
  const box = $("#sub-result");
  box.hidden = !r;
  if (!r) return;
  if (r.error) return box.replaceChildren(el("p", {}, el("b", { text: "Could not compare" }), r.error));
  const blocks = READINGS.filter(([key]) => r[key]).map(([key, ref, title]) => {
    const b = el("div", { class: "reading" + (S.hexRef === ref ? " on" : ""), "data-tip": "Click to show this comparison on the chart" },
      el("div", { class: "kicker", text: title }), el("b", { text: r[key].headline }), el("p", { text: r[key].detail }));
    b.addEventListener("click", () => setHexRef(ref));
    return b;
  });
  box.replaceChildren(...blocks, ...(r.nasa_note ? [el("p", { text: r.nasa_note })] : []),
    el("p", { class: "muted", text: `The area is cut into ${num(r.patches + 1)} hexagons of ${hexSize(r.hex.km)}; the dashed ones on the map are its immediate surroundings. ${r.caveats.join(" ")}` }));
}
function setHexRef(ref) {
  S.hexRef = ref;
  $("#hex-ref").value = ref;
  save();
  showHex();
  drawHex();
}
function setHex(h) {
  S.hex = h;
  S.hexResult = null;
  save();
  showHex();
  drawAll();
  if (h) runCompare();
}
function defaultKm() {                                      // a size that cuts the area into about 2,000 hexagons
  const km = Math.sqrt(areaKm2(S.area) / 5200);
  return sliderToKm(kmToSlider(Math.max(HEX_MIN, Math.min(30, km))));
}
let compareTurn = 0, compareTimer = null;
async function runCompare() {
  if (!S.hex || !S.area || !S.data) return;
  const turn = ++compareTurn;
  if (!S.hexResult) { $("#sub-result").hidden = false; $("#sub-result").replaceChildren(el("p", { text: "Comparing with the other hexagons" })); }
  let r;
  try { r = await (await api("/api/compare", { ...request(), hex: S.hex })).json(); } catch (e) { r = { error: e.message }; }
  if (turn !== compareTurn) return;
  S.hexResult = r;
  showHex();
  drawAll();
}

// the hexagon's own chart: active days per period against the chosen comparison
const HEX_KEYS = {
  whole: "line: the typical hexagon in the area · band: up to the busiest 5% · bright bars stand out",
  near: "line: average of the hexagons around it · bright bars stand out",
  usual: "line: the same month in other years · band: up to their highest · bright bars are unusual",
};
function hexOpts() {
  const r = S.hex ? S.hexResult : null, d = S.data;
  if (!r || !r.periods || !r.periods.length || !d || !d.days || r.days !== d.days) return null;
  const ref = S.hexRef;
  const rows = r.periods.map((p, j) => {
    const a = Math.max(0, toNum(p.start) - d.t0), b = j + 1 < r.periods.length ? toNum(r.periods[j + 1].start) - d.t0 : d.days;
    const line = ref === "whole" ? p.median : ref === "near" ? p.near : p.usual;
    const top = ref === "whole" ? p.p95 : ref === "usual" ? p.usual_hi : null;
    const flag = ref === "whole" ? p.stands_out : ref === "near" ? p.stands_near : p.unusual;
    return { ...p, a, b, line, top, flag };
  });
  return { r, rows, ref, days: d.days, t0: d.t0 };
}
function drawHex() {
  const c = $("#hexline"), o = hexOpts();
  $("#hexbar").hidden = c.hidden = !o;
  if (!o) { c._rows = null; return; }
  $("#hex-title").textContent = `This hexagon: active days per ${o.r.period}`;
  $("#hex-ref").value = o.ref;
  const missing = o.rows.every((p) => p.line == null);
  $("#hex-key").textContent = missing ? (o.ref === "usual" ? "needs two more years of the same month" : "not available here") : HEX_KEYS[o.ref];
  const [g, W, H] = sizeCanvas(c);
  g.clearRect(0, 0, W, H);
  const padL = 40, padR = 6, padT = 5, padB = 3, pw = W - padL - padR, ph = H - padT - padB;
  const x = (day) => padL + day / o.days * pw, max = Math.max(1, ...o.rows.map((p) => Math.max(p.sub, p.line || 0, p.top || 0)));
  const y = (v) => padT + ph * (1 - v / max);
  c._rows = { rows: o.rows, padL, pw, days: o.days };
  g.font = "11px system-ui, sans-serif"; g.textBaseline = "middle"; g.textAlign = "right";
  g.strokeStyle = css("--grid"); g.lineWidth = 1; g.fillStyle = css("--muted");
  g.beginPath(); g.moveTo(padL, y(max) + 0.5); g.lineTo(W - padR, y(max) + 0.5); g.stroke();
  g.fillText(num(max), padL - 6, y(max) + 3);
  g.fillStyle = "rgba(240,239,236,0.15)";                    // band: from the line up to the top
  for (const p of o.rows) if (p.top != null && p.line != null) g.fillRect(x(p.a), y(p.top), x(p.b) - x(p.a), Math.max(1, y(p.line) - y(p.top)));
  for (const p of o.rows) {
    if (!p.sub) continue;
    const w = x(p.b) - x(p.a), gap = w >= 4 ? 1 : 0;
    g.globalAlpha = p.flag ? 1 : 0.45;
    g.fillStyle = css("--sub");
    g.fillRect(x(p.a), y(p.sub), Math.max(1, w - gap), Math.max(1, y(0) - y(p.sub)));
  }
  g.globalAlpha = 1;
  g.strokeStyle = "#f0efec"; g.lineWidth = 1.4;
  g.beginPath();
  let pen = false;
  for (const p of o.rows) {
    if (p.line == null) { pen = false; continue; }
    if (pen) g.lineTo(x(p.a), y(p.line)); else g.moveTo(x(p.a), y(p.line));
    g.lineTo(x(p.b), y(p.line));
    pen = true;
  }
  g.stroke();
  g.lineWidth = 1;
  g.strokeStyle = css("--axis");
  g.beginPath(); g.moveTo(padL, y(0) + 0.5); g.lineTo(W - padR, y(0) + 0.5); g.stroke();
  const [, hi] = windowFrames();
  g.fillStyle = "#f0efec"; g.fillRect(x(hi + 1) - 1, padT, 1.5, ph);
}
function hexRowAt(e) {
  const c = $("#hexline"), k = c._rows;
  if (!k) return null;
  const day = (e.clientX - c.getBoundingClientRect().left - k.padL) / k.pw * k.days;
  return k.rows.find((p) => day >= p.a && day < p.b) || null;
}
function hexTip(p, e) {
  const d = S.data, r = S.hexResult, one = (v) => (v == null ? "–" : (+v.toFixed(1)).toLocaleString("en-US"));
  const row = (label, value, on) => `<div class="trow${on ? "" : " part"}"><span>${label}</span><span>${value}</span></div>`;
  let html = `<b>${nice(d.t0 + p.a)} – ${nice(d.t0 + p.b - 1)}</b>`;
  html += `<div class="trow"><span class="swatch" style="background:${css("--sub")}"></span><span>This hexagon, active days</span><span>${p.sub}</span></div>`;
  html += row(`Typical hexagon in the area (busiest 5%: ${one(p.p95)})`, one(p.median), S.hexRef === "whole");
  if (p.near != null) html += row(`Average of the ${r.near_hexagons} around it`, one(p.near), S.hexRef === "near");
  if (p.usual != null) html += row(`Same month, other years (highest: ${one(p.usual_hi)})`, one(p.usual), S.hexRef === "usual");
  const words = [p.stands_out && "stands out in the area", p.stands_near && "stands out from its surroundings", p.unusual && "unusual for the time of year"].filter(Boolean);
  if (words.length) html += `<div class="trow"><span>${words.join(" · ")}</span><span></span></div>`;
  if (p.cloud != null) html += `<span class="dim">Cloud over the area at pass times: ${pct(p.cloud)}</span>`;
  showTip(html, e.clientX, e.clientY);
}

// ---------- cloud ----------
const cloudKey = () => JSON.stringify([S.area, S.start, S.end]);
let cloudTurn = 0;
async function loadCloud() {
  if (!S.cloud || !S.area || !S.data || !S.data.days) return;
  if (S.cloudData && S.cloudData.key === cloudKey()) return drawAll();
  const turn = ++cloudTurn, key = cloudKey(), note = $("#cloud-info");
  note.textContent = "Getting cloud for this area. The first time takes up to a minute for long ranges.";
  try {
    const r = await (await api("/api/cloud", request())).json();
    if (turn !== cloudTurn) return;
    S.cloudData = { ...r, key, t0: toNum(r.start) };
    note.textContent = `Estimated at ${r.cells} point${r.cells === 1 ? "" : "s"} in the area from a weather model (Open-Meteo). Bright = cloudy.`;
    runCompare();                                           // the season reading can now say whether cloud explains it
  } catch (e) {
    if (turn !== cloudTurn) return;
    S.cloudData = null;
    note.textContent = e.message;
  }
  drawAll();
}
function setCloud(on) {
  S.cloud = on;
  save();
  if (!on) { $("#cloud-info").textContent = ""; return drawAll(); }
  loadCloud();
}
const pct = (v) => (v == null ? "unknown" : Math.round(v * 100) + "%");
function cloudBins(d) {                                     // per chart bin: mean share at the day and night pass
  const c = S.cloud ? S.cloudData : null;
  if (!c || c.t0 !== d.t0 || c.days !== d.days) return null;
  const out = [];
  for (let b = 0; b < d.bins; b++) {
    let sd = 0, nd = 0, sn = 0, nn = 0;
    for (let i = b * d.bin; i < Math.min(d.days, (b + 1) * d.bin); i++) {
      if (c.day[i] != null) { sd += c.day[i]; nd++; }
      if (c.night[i] != null) { sn += c.night[i]; nn++; }
    }
    out.push({ day: nd ? sd / nd : null, night: nn ? sn / nn : null });
  }
  return out;
}

function wireDrawing() {
  draw.line = L.polyline([], { color: "#ffffff", weight: 1.6, interactive: false }).addTo(map);
  draw.guide = L.polyline([], { color: "#ffffff", weight: 1, opacity: 0.6, dashArray: "4 4", interactive: false }).addTo(map);
  map.on("click", (e) => {
    if (picking) {
      setPicking(false);
      return setHex({ lat: +e.latlng.lat.toFixed(5), lon: +e.latlng.lng.toFixed(5), km: S.hex ? S.hex.km : defaultKm() });
    }
    if (!draw.active) return;
    const cp = e.containerPoint;
    if (draw.pts.length >= 3 && map.latLngToContainerPoint(draw.pts[0]).distanceTo(cp) < 10) return finishDrawing();
    const last = draw.pts[draw.pts.length - 1];
    if (last && map.latLngToContainerPoint(last).distanceTo(cp) < 4) return;   // second click of a double-click
    draw.pts.push(e.latlng);
    draw.line.setLatLngs(draw.pts);
  });
  map.on("dblclick", (e) => { if (draw.active) { L.DomEvent.stop(e); finishDrawing(); } });
  map.on("mousemove", (e) => {
    if (!draw.active || !draw.pts.length) return;
    const guide = [draw.pts[draw.pts.length - 1], e.latlng];
    if (draw.pts.length >= 2) guide.push(draw.pts[0]);
    draw.guide.setLatLngs(guide);
  });
  $("#draw").addEventListener("click", () => setDrawing(!draw.active));
  $("#clear-area").addEventListener("click", () => { setDrawing(false); setArea(null); });
  $("#pick-hex").addEventListener("click", () => setPicking(!picking));
  $("#clear-hex").addEventListener("click", () => { setPicking(false); setHex(null); });
  $("#hex-km").addEventListener("input", (e) => {           // the outline follows the slider; the comparison follows shortly after
    if (!S.hex) return;
    S.hex = { ...S.hex, km: sliderToKm(+e.target.value) };
    $("#hex-km-text").textContent = hexSize(S.hex.km);
    if (hexLayer) hexLayer.setLatLngs(hexOutline(S.hex));
    if (nearLayer) { map.removeLayer(nearLayer); nearLayer = null; }
    save();
    clearTimeout(compareTimer);
    compareTimer = setTimeout(runCompare, 350);
  });
  $("#hex-ref").addEventListener("change", (e) => setHexRef(e.target.value));
  const hl = $("#hexline");
  hl.addEventListener("mousemove", (e) => { const p = hexRowAt(e); if (p) hexTip(p, e); else hideTip(); });
  hl.addEventListener("mouseleave", hideTip);
  hl.addEventListener("click", (e) => { const p = hexRowAt(e); if (p) { play(false); seek(p.a); } });
  $("#save-area").addEventListener("click", saveArea);
  $("#area-name").addEventListener("keydown", (e) => { if (e.key === "Enter") saveArea(); });
  $("#delete-saved").addEventListener("click", deleteSaved);
  $("#saved").addEventListener("change", (e) => {
    const a = S.saved.find((x) => x.name === e.target.value);
    if (!a) { S.areaName = null; showSaved(); return save(); }
    setDrawing(false);
    setArea(a.points, a.name);
    map.fitBounds(areaLayer.getBounds(), { padding: [30, 30] });
  });
  $("#zoom-area").addEventListener("click", () => areaLayer && map.fitBounds(areaLayer.getBounds(), { padding: [30, 30] }));
}

// ---------- getting data ----------
const request = () => ({ geometry: geometry(), start: toIso(S.start), end: toIso(S.end), satellites: [...S.sats], example: S.example });
const AUTO_SECONDS = 60;       // shorter downloads start without asking
let pollTimer = null;

async function go() {
  if (!S.area) return;
  $("#plan").hidden = true;
  if (S.example) return loadPoints();
  setStatus("Checking what is already on this computer", "busy");
  try {
    const p = await (await api("/api/plan", request())).json();
    if (p.to_fetch === 0) return loadPoints();
    if (p.too_big) {
      setStatus("That is too much to download in one go", "error");
      return showPlan(`This area and date range needs ${num(p.to_fetch)} downloads (about ${duration(p.seconds)}). Draw a smaller area or pick fewer years.`);
    }
    if (p.seconds <= AUTO_SECONDS) return download();
    setStatus("Ready to download");
    showPlan(`${num(p.held)} of ${num(p.units)} pieces are already on this computer. The other ${num(p.to_fetch)} need downloading: about ${duration(p.seconds)}. They are kept, so this happens once.`,
      el("button", { class: "primary", text: "Download", onclick: download }));
  } catch (e) {
    setStatus(e.message, "error");
  }
}
function showPlan(text, ...buttons) {
  const box = $("#plan");
  box.replaceChildren(el("div", { text }), buttons.length ? el("div", { class: "row" }, buttons) : null);
  box.hidden = false;
}
async function download() {
  $("#plan").hidden = true;
  try {
    const st = await (await api("/api/fetch", request())).json();
    if (st.refused) setStatus(st.refused, "error");
    watchJob();
  } catch (e) {
    setStatus(e.message, "error");
  }
}
function watchJob() {
  clearInterval(pollTimer);
  const tick = async () => {
    let st;
    try { st = await (await api("/api/job")).json(); } catch (e) { return; }
    const running = st.state === "running";
    $("#progress").hidden = !running;
    $("#go").disabled = running || !S.area;
    if (running) {
      $("#bar i").style.width = (st.total ? 100 * st.done / st.total : 0) + "%";
      $("#progress-text").textContent = `${st.done} of ${st.total} · ${st.message}`;
      setStatus("Downloading detections", "busy");
      return;
    }
    clearInterval(pollTimer);
    if (st.state === "idle") return;
    if (st.errors.length) showPlan(`${st.message} ${st.errors.length} could not be downloaded: ${st.errors[0]}${st.errors.length > 1 ? " (and more)" : ""}. Press Show detections to try those again.`);
    if (st.state === "cancelled") return setStatus(st.message);
    if (S.area) loadPoints();
  };
  pollTimer = setInterval(tick, 1000);
  tick();
}

const TYPES = { float32: Float32Array, uint16: Uint16Array, uint8: Uint8Array, int32: Int32Array };
let pointsAbort = null;
async function loadPoints() {
  pointsAbort?.abort();
  pointsAbort = new AbortController();
  const keepDay = S.data ? S.data.t0 + S.frame : null;
  setStatus("Loading detections", "busy");
  try {
    const res = await fetch("/api/points", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(request()), signal: pointsAbort.signal });
    if (!res.ok) throw new Error((await res.json()).error || res.statusText);
    const d = unpack(await res.arrayBuffer());
    S.data = d;
    S.frame = keepDay != null && keepDay >= d.t0 && keepDay < d.t0 + d.days ? keepDay - d.t0 : busiestRecent(d);
    S.hexResult = null;
    describe();
    showHex();
    drawAll();
    loadCloud();
    runCompare();
  } catch (e) {
    if (e.name !== "AbortError") setStatus("Could not load detections: " + e.message, "error");
  }
}

function unpack(buf) {                                      // see pack() in server.py
  const hl = new DataView(buf).getUint32(0, true);
  const d = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hl)));
  let off = 4 + hl;
  for (const a of d.arrays) {
    const T = TYPES[a.dtype];
    d[a.name] = new T(buf.slice(off, off + a.length * T.BYTES_PER_ELEMENT));
    off += a.length * T.BYTES_PER_ELEMENT;
  }
  prepare(d);
  return d;
}
async function loadLive() {
  const note = $("#live-info");
  note.textContent = "Downloading the last 24 hours (about 8 MB)";
  try {
    const d = unpack(await (await api("/api/last24")).arrayBuffer());
    d.loaded = Date.now();
    d.present = new Set(Array.from(new Set(d.s || []), (k) => d.satellites[k]));
    S.live = d;
    const t = d.fetched ? new Date(d.fetched) : null;
    note.textContent = `${num(d.total)} detections worldwide` + (t ? `, fetched from NASA at ${hhmm(t.getUTCHours() * 60 + t.getUTCMinutes())} UTC` : "") + ". Provisional data.";
  } catch (e) {
    S.live = null; S.liveOn = false; $("#live").checked = false;
    note.textContent = e.message;
  }
  describe();
  drawAll();
}
function setLive(on) {
  S.liveOn = on;
  save();
  if (!on) $("#live-info").textContent = "";
  if (on && (!S.live || Date.now() - S.live.loaded > 36e5)) return loadLive();
  if (on) $("#live-info").textContent = `${num(S.live.total)} detections worldwide. Provisional data.`;
  describe();
  drawAll();
}

function prepare(d) {
  d.t0 = toNum(d.start);
  const n = d.lat ? d.lat.length : 0;
  d.mx = new Float64Array(n);
  d.my = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    d.mx[i] = (d.lon[i] + 180) / 360;
    const s = Math.sin(d.lat[i] * Math.PI / 180);
    d.my[i] = 0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI);
  }
  d.off = new Uint32Array(d.days + 1);                    // rows are sorted by day
  if (n) {
    let f = 0;
    for (let i = 0; i < n; i++) { while (f < d.f[i]) d.off[++f] = i; }
    while (f < d.days) d.off[++f] = n;
  }
  // the chart: days are grouped when there are more of them than there is room for
  d.bin = Math.max(1, Math.ceil(d.days / 900));
  d.bins = Math.ceil(d.days / d.bin);
  d.binned = {};
  for (const s of d.satellites) {
    const out = new Array(d.bins).fill(0), src = (d.daily || {})[s] || [];
    for (let i = 0; i < src.length; i++) out[Math.floor(i / d.bin)] += src[i];
    d.binned[s] = out;
  }
  d.groups = GROUPS.filter((gp) => d.satellites.some((x) => sat(x).sensor === gp));
  d.grouped = {};
  for (const gp of d.groups) {
    d.grouped[gp] = new Array(d.bins).fill(0);
    for (const x of d.satellites) if (sat(x).sensor === gp) d.binned[x].forEach((v, i) => { d.grouped[gp][i] += v; });
  }
}
function busiestRecent(d) {                                 // open on the latest day that has detections
  for (let f = d.days - 1; f >= 0; f--) if (d.off && d.off[f + 1] > d.off[f]) return f;
  return d.days - 1;
}

function describe() {
  const d = S.data, lg = $("#legend");
  const live = S.liveOn && S.live && S.live.lat ? S.live : null;
  lg.replaceChildren();
  const shown = new Set(live ? live.satellites.filter((s) => S.sats.has(s) && live.present.has(s)) : []);
  if (!d) {
    if (live) setStatus(S.area ? "Pick dates, then press Show detections" : "Showing the last 24 hours. Draw an area to look further back.");
  } else if (d.mode === "too_big") {
    setStatus(`${num(d.total)} detections is more than the page can show at once (limit ${num(S.meta.max_points)}): shorten the dates or draw a smaller area`, "error");
  } else if (d.mode === "empty") {
    setStatus(S.sats.size ? "No detections in this area for these dates and satellites" : "Tick at least one satellite");
  } else {
    const behind = d.data_to && toNum(d.data_to.slice(0, 10)) < d.t0 + d.days - 1;
    setStatus(`${num(d.total)} detections in the area · each dot is one hot pixel`
      + (d.provisional ? ` · ${num(d.provisional)} provisional` : "")
      + (behind ? ` · data reaches ${nice(toNum(d.data_to.slice(0, 10)))}` : ""));
    for (const s of d.satellites) shown.add(s);
  }
  for (const gp of GROUPS) {
    if (!S.meta.satellites.some((x) => x.sensor === gp && shown.has(x.id))) continue;
    lg.append(el("div", { class: "row" }, el("span", { class: "swatch " + gp.toLowerCase(), style: `background:${GROUP[gp].color}` }), `${GROUP[gp].label} · ${GROUP[gp].pixel}`));
  }
  if (d && d.mode === "points") {
    if (d.low_confidence) lg.append(el("div", { class: "row" }, el("span", { class: "swatch faint", style: "background:#f0efec" }), "faint = low confidence"));
  }
  lg.hidden = !lg.children.length;
}

// ---------- time ----------
function windowFrames() {                                  // days on the map: [lo, hi]
  const d = S.data, n = S.trail === 0 ? d.days : S.trail;
  return S.trail === 0 ? [0, d.days - 1] : [Math.max(0, S.frame - n + 1), S.frame];
}
function seek(f) {
  if (!S.data || !S.data.days) return;
  S.frame = Math.max(0, Math.min(S.data.days - 1, f));
  drawAll();
}
let playTimer = null;
function play(on) {
  S.playing = on && !!S.data;
  $("#play").textContent = S.playing ? "Pause" : "Play";
  clearInterval(playTimer);
  if (!S.playing) return syncPhoto();
  if (S.frame >= S.data.days - 1) S.frame = 0;
  playTimer = setInterval(() => {
    if (!S.data || S.frame >= S.data.days - 1) return play(false);
    S.frame++;
    drawAll();
  }, 1000 / S.speed);
}

// ---------- map drawing ----------
function drawAll() {
  drawMap();
  drawTimeline();
  drawHex();
  syncPhoto();
  const d = S.data, ok = d && d.days;
  $("#day").disabled = !ok;
  if (!ok) { $("#clock").textContent = ""; $("#cloud-now").textContent = ""; return; }
  const [lo, hi] = windowFrames();
  const c = S.cloud && S.cloudData && S.cloudData.t0 === d.t0 && lo === hi ? S.cloudData : null;
  $("#cloud-now").textContent = c ? `cloud over the area: ${pct(c.day[hi])} at the day pass, ${pct(c.night[hi])} at night` : "";
  $("#clock").textContent = lo === hi ? nice(d.t0 + hi) : `${nice(d.t0 + lo)} – ${nice(d.t0 + hi)}`;
  $("#day").value = toIso(d.t0 + S.frame);
}
function sizeCanvas(c) {
  const r = c.getBoundingClientRect(), k = devicePixelRatio || 1;
  if (c.width !== Math.round(r.width * k) || c.height !== Math.round(r.height * k)) {
    c.width = Math.round(r.width * k); c.height = Math.round(r.height * k);
  }
  const g = c.getContext("2d");
  g.setTransform(k, 0, 0, k, 0, 0);
  return [g, r.width, r.height];
}
function projector() {
  const scale = 256 * 2 ** map.getZoom(), o = map.getPixelBounds().min;
  return { scale, ox: o.x, oy: o.y };
}
function drawMap() {
  const size = map.getSize();
  dots.style.width = size.x + "px"; dots.style.height = size.y + "px";
  const [g, W, H] = sizeCanvas(dots);
  g.clearRect(0, 0, W, H);
  const d = S.data;
  if (S.liveOn && S.live && S.live.lat) paint(g, S.live, 0, S.live.lat.length, W, H);
  if (!d || !d.lat || !d.lat.length) return;
  const [lo, hi] = windowFrames();
  paint(g, d, d.off[lo], d.off[hi + 1], W, H);
}
const KM_ROUND = 40075.017;                                // the equator, km
const FOOTPRINT_ZOOM = 10;                                 // from here on a pixel can be wider than its dot
function paint(g, d, a, b, W, H) {                          // rows a..b of one data set
  const { scale, ox, oy } = projector();
  const z = map.getZoom(), r = z >= 11 ? 5 : z >= 8 ? 4 : z >= 6 ? 3 : 2, h = r / 2;
  const big = z >= FOOTPRINT_ZOOM && d.scan;
  g.lineWidth = 1;
  for (let pass = 0; pass < 2; pass++) {                    // low confidence first and faint, the rest on top
    const alpha = pass === 0 ? 0.3 : 0.9;
    for (let s = d.satellites.length - 1; s >= 0; s--) {    // MODIS first, so the sharper VIIRS pixels sit on top
      if (!S.sats.has(d.satellites[s])) continue;
      const gp = GROUP[sat(d.satellites[s]).sensor];
      g.fillStyle = gp.color;
      g.strokeStyle = gp.line;
      const ring = gp.ring && r >= 3;                        // MODIS dots carry an outline
      g.globalAlpha = alpha;
      for (let i = a; i < b; i++) {
        if (d.s[i] !== s || ((d.flags[i] >> 1 & 3) === 0) !== (pass === 0)) continue;
        const x = d.mx[i] * scale - ox, y = d.my[i] * scale - oy;
        if (x < -40 || y < -40 || x > W + 40 || y > H + 40) continue;
        if (big && d.scan[i]) {
          // the ground the sensor pixel covered: scan km across the track, track km along it.
          // Drawn square to the map; the real pixel is turned a few degrees with the orbit.
          const k = scale / (KM_ROUND * Math.cos(d.lat[i] * Math.PI / 180));
          const w = d.scan[i] * k, t = (d.track[i] || d.scan[i]) * k;
          if (w > r + 2) {
            g.globalAlpha = alpha * 0.2;
            g.fillRect(x - w / 2, y - t / 2, w, t);
            g.globalAlpha = alpha;
            g.strokeRect(Math.round(x - w / 2) + 0.5, Math.round(y - t / 2) + 0.5, Math.round(w), Math.round(t));
            g.fillRect(x - 1, y - 1, 2, 2);
            continue;
          }
        }
        g.fillRect(x - h, y - h, r, r);
        if (ring) g.strokeRect(x - h - 0.5, y - h - 0.5, r + 1, r + 1);
      }
    }
  }
  g.globalAlpha = 1;
}
function nearestDetection(px, py) {                         // -> [data set, row] or null
  const { scale, ox, oy } = projector();
  const big = map.getZoom() >= FOOTPRINT_ZOOM;
  let best = null, bd = Infinity;
  const scan = (d, a, b) => {
    if (b - a > 400000) return;
    for (let i = a; i < b; i++) {
      const dx = d.mx[i] * scale - ox - px, dy = d.my[i] * scale - oy - py, q = dx * dx + dy * dy;
      if (q >= bd) continue;
      let hit = q < 49;                                     // near the dot, or inside the drawn pixel
      if (!hit && big && d.scan[i]) {
        const k = scale / (KM_ROUND * Math.cos(d.lat[i] * Math.PI / 180));
        hit = Math.abs(dx) <= d.scan[i] * k / 2 && Math.abs(dy) <= (d.track[i] || d.scan[i]) * k / 2;
      }
      if (hit && S.sats.has(d.satellites[d.s[i]])) { bd = q; best = [d, i]; }
    }
  };
  if (S.liveOn && S.live && S.live.lat) scan(S.live, 0, S.live.lat.length);
  const d = S.data;
  if (d && d.mode === "points") { const [lo, hi] = windowFrames(); scan(d, d.off[lo], d.off[hi + 1]); }
  return best;
}
function detectionTip(d, i) {
  const s = sat(d.satellites[d.s[i]]), fl = d.flags[i];
  const utc = d.t[i], local = utc + d.lon[i] * 4;           // minutes since the first day, 00:00 UTC
  const size = d.scan[i] ? `${Math.round(d.scan[i] * 1000)} × ${Math.round((d.track[i] || d.scan[i]) * 1000)} m pixel` : `${s.pixel} pixel`;
  return `<div class="trow"><span class="swatch" style="background:${SAT_COLOR[s.id]}"></span><b>${s.label}</b><span>${s.sensor}</span></div>`
    + `${nice(d.t0 + d.f[i])}, about ${hhmm(local)} local time <span class="dim">(${hhmm(utc)} UTC)</span><br>`
    + `${fl & 1 ? "Night" : "Day"} pass · ${size}<br>`
    + `Strength ${d.frp[i].toFixed(1)} MW · ${CONF[fl >> 1 & 3]} confidence<br>`
    + `${fl >> 3 & 1 ? "Provisional (near real time)" : "Final"} data<br>`
    + `<span class="dim">${d.lat[i].toFixed(4)}, ${d.lon[i].toFixed(4)}</span>`;
}

// ---------- timeline ----------
/* Stacked bars per bin by satellite. o: {series:{sat:[...]}, sats, t0, step, cursor:[lo,hi]|null, last} */
function drawBars(canvas, o) {
  const [g, W, H] = sizeCanvas(canvas);
  g.clearRect(0, 0, W, H);
  const padL = 40, padR = 6, padT = o.cloud ? 19 : 6, padB = 16;
  const n = o.series[o.sats[0]] ? o.series[o.sats[0]].length : 0;
  const pw = W - padL - padR, ph = H - padT - padB;
  canvas._geom = { padL, pw, n };
  if (!n) return;
  const totals = Array.from({ length: n }, (_, i) => o.sats.reduce((a, s) => a + o.series[s][i], 0));
  const max = Math.max(1, ...totals);
  const bw = pw / n;
  g.font = "11px system-ui, sans-serif";
  g.fillStyle = css("--muted");
  g.textBaseline = "middle"; g.textAlign = "right";
  g.strokeStyle = css("--grid"); g.lineWidth = 1;
  for (const v of [max, max / 2]) {
    const y = padT + ph * (1 - v / max);
    g.beginPath(); g.moveTo(padL, y + 0.5); g.lineTo(W - padR, y + 0.5); g.stroke();
    g.fillText(v >= 1e4 ? (v >= 1e6 ? (v / 1e6).toFixed(1) + "M" : Math.round(v / 1e3) + "k") : num(v), padL - 6, y);
  }
  if (o.cloud) {                                            // share of the area under cloud at pass times: bright = cloudy
    g.fillStyle = css("--muted"); g.textAlign = "right"; g.textBaseline = "middle";
    g.fillText("cloud", padL - 6, 7);
    for (let i = 0; i < n; i++) {
      const c = o.cloud[i], v = c.day != null && c.night != null ? (c.day + c.night) / 2 : c.day != null ? c.day : c.night;
      if (v == null) continue;
      const shade = Math.round(38 + 202 * v);
      g.fillStyle = `rgb(${shade},${shade},${shade})`;
      g.fillRect(padL + i * bw, 2, Math.max(1, bw - (bw >= 4 ? 1 : 0)), 10);
    }
  }
  for (const [a, b] of o.nodata || []) {                    // days with nothing downloaded: hatched, not zero
    g.fillStyle = hatch(g);
    g.fillRect(padL + a * bw, padT, (b - a + 1) * bw, ph);
  }
  if (o.cursor) {
    const x0 = padL + o.cursor[0] * bw, x1 = padL + (o.cursor[1] + 1) * bw;
    g.fillStyle = "rgba(240,239,236,0.10)"; g.fillRect(x0, padT, Math.max(1, x1 - x0), ph);
  }
  const gap = bw >= 4 ? 1 : 0;
  for (let i = 0; i < n; i++) {
    let y = padT + ph;
    for (const s of o.sats) {
      const v = o.series[s][i];
      if (!v) continue;
      const h = Math.max(1, v / max * ph);
      g.fillStyle = o.color[s];
      g.fillRect(padL + i * bw, y - h, Math.max(1, bw - gap), h);
      y -= h;
    }
  }
  g.save();                                                 // a satellite starting or ending changes the counts
  g.setLineDash([3, 3]); g.strokeStyle = css("--mark"); g.fillStyle = css("--mark"); g.font = "10.5px system-ui, sans-serif";
  g.textBaseline = "top";
  let row = 0;
  for (const m of o.marks || []) {
    const x = Math.round(padL + m.bin * bw) + 0.5, left = x > W - 130;
    g.beginPath(); g.moveTo(x, padT); g.lineTo(x, padT + ph); g.stroke();
    g.textAlign = left ? "right" : "left";
    g.fillText(m.label, x + (left ? -4 : 4), padT + 1 + 12 * (row++ % 2));
  }
  g.restore();
  if (o.cursor) { g.fillStyle = "#f0efec"; g.fillRect(padL + (o.cursor[1] + 1) * bw - 1, padT, 1.5, ph); }
  g.fillStyle = css("--muted"); g.textBaseline = "alphabetic";
  const ticks = Math.max(2, Math.min(7, Math.floor(pw / 110)));
  for (let k = 0; k < ticks; k++) {
    const i = Math.round(k * (n - 1) / (ticks - 1));
    g.textAlign = k === 0 ? "left" : k === ticks - 1 ? "right" : "center";
    g.fillText(nice(o.t0 + i * o.step), padL + (i + 0.5) * bw, H - 3);
  }
  g.strokeStyle = css("--axis");
  g.beginPath(); g.moveTo(padL, padT + ph + 0.5); g.lineTo(W - padR, padT + ph + 0.5); g.stroke();
}
let hatchTile = null;
function hatch(g) {
  if (!hatchTile) {
    hatchTile = el("canvas", { width: 6, height: 6 });
    const h = hatchTile.getContext("2d");
    h.strokeStyle = "rgba(240,239,236,0.28)"; h.lineWidth = 1;
    h.beginPath(); h.moveTo(-1, 7); h.lineTo(7, -1); h.stroke();
  }
  return g.createPattern(hatchTile, "repeat");
}
function barAt(canvas, e) {
  const g = canvas._geom, r = canvas.getBoundingClientRect();
  if (!g || !g.n) return -1;
  return Math.max(0, Math.min(g.n - 1, Math.floor((e.clientX - r.left - g.padL) / g.pw * g.n)));
}
function barTip(o, i, e) {
  const d0 = o.t0 + i * o.step, d1 = Math.min(o.last, d0 + o.step - 1);
  let html = `<b>${d0 === d1 ? nice(d0) : nice(d0) + " – " + nice(d1)}</b>`, total = 0;
  for (const gp of o.sats) {
    total += o.series[gp][i];
    html += `<div class="trow"><span class="swatch ${gp.toLowerCase()}" style="background:${o.color[gp]}"></span><span>${GROUP[gp].label}</span><span>${o.series[gp][i].toLocaleString("en-US")}</span></div>`;
    if (o.members[gp].length > 1) for (const x of o.members[gp]) html += `<div class="trow part"><span>${sat(x).label}</span><span>${o.raw[x][i].toLocaleString("en-US")}</span></div>`;
    const flying = o.members[gp].filter((x) => toNum(sat(x).from) <= d1 && (!sat(x).to || toNum(sat(x).to) >= d0)).length;
    if (flying < o.members[gp].length) html += `<div class="trow part dim"><span>${flying} of the ${o.members[gp].length} ticked satellites flying</span><span></span></div>`;
  }
  if (o.sats.length > 1) html += `<div class="trow"><span></span><span>All</span><span>${total.toLocaleString("en-US")}</span></div>`;
  if (o.cloud) html += `<div class="trow"><span>Cloud over the area: ${pct(o.cloud[i].day)} at the day pass, ${pct(o.cloud[i].night)} at night</span><span></span></div>`;
  html += (o.nodata || []).some(([a, b]) => i >= a && i <= b)
    ? `<span class="dim">Nothing downloaded for these days: no data, not zero</span>`
    : `<span class="dim">Nominal and high confidence only</span>`;
  showTip(html, e.clientX, e.clientY);
}
function timelineOpts() {
  const d = S.data, [lo, hi] = windowFrames(), last = d.t0 + d.days - 1;
  const nodata = (d.no_data || []).map(([a, b]) => [Math.ceil(a / d.bin), Math.floor((b + 1) / d.bin) - 1]).filter(([a, b]) => a <= b);
  const members = {}, color = {}, marks = [];
  for (const gp of d.groups) { members[gp] = d.satellites.filter((x) => sat(x).sensor === gp); color[gp] = GROUP[gp].color; }
  for (const x of d.satellites) {                            // where the number of satellites changes inside the range
    const info = sat(x);
    for (const [n, word] of [[toNum(info.from), "starts"], [info.to ? toNum(info.to) + 1 : null, "ends"]]) {
      if (n != null && n > d.t0 && n <= last) marks.push({ day: n, bin: (n - d.t0) / d.bin, label: `${info.label} ${word}` });
    }
  }
  marks.sort((a, b) => a.day - b.day);
  return { series: d.grouped, raw: d.binned, sats: d.groups, members, color, marks, t0: d.t0, step: d.bin, last, nodata,
    cloud: cloudBins(d),
    cursor: [Math.floor(lo / d.bin), Math.floor(hi / d.bin)] };
}
function drawTimeline() {
  const c = $("#timeline"), d = S.data;
  if (!d || !d.daily || !d.satellites.length) { const [g, W, H] = sizeCanvas(c); g.clearRect(0, 0, W, H); c._geom = null; return; }
  drawBars(c, timelineOpts());
}

// ---------- panel ----------
/* One tick box per sensor; its satellites are behind "choose satellites". The satellites of
   one sensor fly the same instrument and give the same product, so they are shown as one. */
function buildSensors() {
  const box = $("#sensors");
  box.replaceChildren();
  for (const gp of GROUPS) {
    const sats = S.meta.satellites.filter((x) => x.sensor === gp);
    const all = el("input", { type: "checkbox", "data-group": gp });
    all.addEventListener("change", () => {
      for (const x of sats) all.checked ? S.sats.add(x.id) : S.sats.delete(x.id);
      satsChanged();
    });
    const more = el("button", { class: "link", "aria-expanded": "false", "data-more": gp });
    const list = el("div", { class: "members", hidden: true });
    more.addEventListener("click", () => {
      list.hidden = !list.hidden;
      more.setAttribute("aria-expanded", String(!list.hidden));
      syncSensors();
    });
    for (const x of sats) {
      const cb = el("input", { type: "checkbox", "data-sat": x.id });
      cb.addEventListener("change", () => { cb.checked ? S.sats.add(x.id) : S.sats.delete(x.id); satsChanged(); });
      const span = x.to ? `${x.from.slice(0, 4)} to ${nice(toNum(x.to))}` : `since ${x.from.slice(0, 4)}`;
      list.append(el("label", { class: "check" + (x.to ? " off" : ""), "data-tip": `<b>${x.label}</b> carries the ${x.sensor} sensor.<br>Data from ${nice(toNum(x.from))}${x.to ? " until it stopped on " + nice(toNum(x.to)) : " to today"}.` }, cb,
        el("span", { class: "name", text: x.label }), el("span", { class: "sub", text: span })));
    }
    box.append(el("div", { class: "group" },
      el("label", { class: "check", "data-tip": GROUP[gp].tip }, all,
        el("span", { class: "swatch " + gp.toLowerCase(), style: `background:${GROUP[gp].color}` }),
        el("span", { class: "name", text: GROUP[gp].label }), el("span", { class: "sub", text: GROUP[gp].pixel })),
      more, list));
  }
  syncSensors();
}
function syncSensors() {                                    // tick boxes and labels from S.sats
  for (const gp of GROUPS) {
    const sats = S.meta.satellites.filter((x) => x.sensor === gp), on = sats.filter((x) => S.sats.has(x.id)).length;
    const all = $(`#sensors [data-group="${gp}"]`), more = $(`#sensors [data-more="${gp}"]`);
    all.checked = on === sats.length;
    all.indeterminate = on > 0 && on < sats.length;
    const open = more.getAttribute("aria-expanded") === "true";
    more.textContent = (on === sats.length || on === 0 ? `${sats.length} satellites` : `${on} of ${sats.length} satellites`) + (open ? " · hide" : " · choose");
    for (const x of sats) $(`#sensors [data-sat="${x.id}"]`).checked = S.sats.has(x.id);
  }
}
function satsChanged() {
  syncSensors();
  save();
  if (S.data) loadPoints(); else { describe(); drawAll(); }
}
function showTab(name, anchor) {
  for (const o of document.querySelectorAll("nav button")) o.setAttribute("aria-selected", o.dataset.tab === name);
  for (const t of document.querySelectorAll(".tab")) t.hidden = t.id !== "tab-" + name;
  if (name === "map") { map.invalidateSize(); drawAll(); } else play(false);
  if (anchor) document.getElementById(anchor)?.scrollIntoView();
}
function buildSources() {
  const word = { connected: ["Working", "ok"], needs_key: ["Needs a free key", "key"], planned: ["Not built yet", ""], off: ["Not set up", ""] };
  const card = (s, body) => el("div", { class: "card", id: "src-" + s.anchor },
    el("div", { class: "hd" }, el("b", { text: s.title }), el("span", { class: "badge " + word[s.status][1], text: word[s.status][0] })),
    el("p", { text: s.detail }), body ? el("p", {}, body) : null);
  const by = (id) => S.meta.sources.find((s) => s.id === id);
  const link = (url, text) => el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: text || url });
  $("#sources-doc").replaceChildren(
    el("h2", { text: "Where the data comes from" }),
    el("p", { class: "lead", text: "Fire detections come from NASA's FIRMS service. The tool downloads only the parts of the world you ask for, keeps them on this computer, and never downloads the same part twice." }),
    el("p", {}, "Your data folder: ", el("code", { text: S.meta.data_dir })),
    el("h3", { text: "Fire detections" }),
    el("div", { class: "cards" },
      card(by("viirs"), "History is read from a public copy of NASA's archive (the Portolan mirror on Source Cooperative). No key is needed."),
      card(by("modis"), "Same route as VIIRS. Useful for the years before 2012."),
      card(by("recent"), "The public copy can be a week behind. The days after it come straight from NASA as provisional data: with a key only your area is asked for; without one the tool downloads NASA's world files of the last 7 days (about 55 MB, shared by all areas, refreshed every 3 hours). Days that nothing covers are hatched in the chart."),
      card(by("firms_key"), ["Optional. With a key the newest days download in seconds and can reach back 30 days instead of 7. Get one at ",
        link("https://firms.modaps.eosdis.nasa.gov/api/map_key/", "firms.modaps.eosdis.nasa.gov"), ", then put it in a file named .env in the data folder as FIRMS_MAP_KEY=your key."]),
      card(by("local_archive"), "For people who already hold a bulk copy of FIRMS: point settings.toml in the data folder at it and those years are read in place.")),
    el("h3", { text: "Cloud" }),
    el("div", { class: "cards" },
      card(by("cloud"), "Tick \"Cloud when the satellites passed\" on the map. Hourly cloud cover comes from the Open-Meteo weather archive for up to 9 points in your area, read at the hours the satellites pass (about 13:30 and 01:30 local time), and is kept on this computer. It is a weather-model estimate, not the satellite's own cloud mask. Only the points' coordinates and the dates are sent to Open-Meteo.")),
    el("h3", { text: "Imagery" }),
    el("div", { class: "cards" },
      card(by("gibs"), "Tick \"Photo from space for the selected day\" on the map. Images come from NASA GIBS: NOAA-20 from 2024, S-NPP for 2016 to 2023, Terra before that. Today's image fills in during the day.")),
    el("h3", { text: "Not connected yet" }),
    el("p", { text: "These are planned. They are listed so you can see where the tool is going; nothing here works yet." }),
    el("div", { class: "cards" }, S.meta.sources.filter((s) => s.status === "planned").map((s) => card(s))),
    el("h3", { text: "Credits" }),
    el("p", {}, "Fire data: NASA FIRMS / LANCE, republished by the Portolan project. Daily images: NASA GIBS. Cloud: Open-Meteo (CC BY 4.0). Map: Sentinel-2 cloudless by EOX IT Services GmbH (contains modified Copernicus Sentinel data), free for non-commercial use; street map © OpenStreetMap contributors. Full terms are in ATTRIBUTION.md."));
}
function syncInputs() {
  $("#start").value = toIso(S.start);
  $("#end").value = toIso(S.end);
  $("#trail").value = String(S.trail);
}

// ---------- wiring ----------
function wire() {
  for (const b of document.querySelectorAll("nav button")) b.addEventListener("click", () => showTab(b.dataset.tab));
  let dateTimer = null;
  const onDate = () => {                              // typing a year fires a change per keystroke: wait, then check
    clearTimeout(dateTimer);
    dateTimer = setTimeout(() => {
      const a = $("#start").value, b = $("#end").value;
      const ok = a && b && a >= S.meta.first_day && b <= S.meta.today && a <= b;
      for (const i of [$("#start"), $("#end")]) i.classList.toggle("bad", !ok);
      if (!ok) return;
      S.start = toNum(a); S.end = toNum(b);
      S.example = false;                              // other dates: the normal route, with a download
      save();
    }, 500);
  };
  for (const i of [$("#start"), $("#end")]) { i.addEventListener("change", onDate); i.min = S.meta.first_day; i.max = S.meta.today; }
  $("#go").addEventListener("click", go);
  if (S.meta.example) $("#example").textContent = "try the example: " + S.meta.example.name;
  $("#example").addEventListener("click", (e) => { e.preventDefault(); showExample(); });
  $("#cloud").checked = S.cloud;
  $("#cloud").addEventListener("change", (e) => setCloud(e.target.checked));
  $("#live").checked = S.liveOn;
  $("#live").addEventListener("change", (e) => setLive(e.target.checked));
  $("#photo").checked = S.photo;
  $("#photo").addEventListener("change", (e) => { S.photo = e.target.checked; save(); syncPhoto(); });
  $("#photo-opacity").value = String(Math.round(S.photoOpacity * 100));
  $("#photo-opacity").addEventListener("input", (e) => { S.photoOpacity = e.target.value / 100; if (photo) photo.setOpacity(S.photoOpacity); save(); });
  $("#cancel").addEventListener("click", () => api("/api/cancel", {}));
  $("#play").addEventListener("click", () => play(!S.playing));
  const hold = (btn, step) => {                       // click = one day, hold = repeat
    let t = null;
    const stop = () => clearInterval(t);
    btn.addEventListener("mousedown", () => { play(false); seek(S.frame + step); t = setInterval(() => seek(S.frame + step), 90); });
    for (const ev of ["mouseup", "mouseleave"]) btn.addEventListener(ev, stop);
    btn.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); play(false); seek(S.frame + step); } });
  };
  hold($("#step-back"), -1);
  hold($("#step-fwd"), 1);
  $("#day").addEventListener("change", (e) => { if (S.data && e.target.value) { play(false); seek(toNum(e.target.value) - S.data.t0); } });
  $("#trail").addEventListener("change", (e) => { S.trail = +e.target.value; save(); drawAll(); });
  $("#speed").addEventListener("change", (e) => { S.speed = +e.target.value; if (S.playing) play(true); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && picking) return setPicking(false);
    if (e.key === "Escape" && draw.active) return setDrawing(false);
    if (e.key === "Enter" && draw.active) return finishDrawing();
    if ($("#tab-map").hidden || e.target.matches('input, select, a')) return;
    if (e.key === " " && !e.target.matches("button")) { e.preventDefault(); play(!S.playing); }
    if (e.key === "ArrowRight") { play(false); seek(S.frame + 1); }
    if (e.key === "ArrowLeft") { play(false); seek(S.frame - 1); }
  });

  const tl = $("#timeline");
  let dragging = false;
  const at = (e) => { const i = barAt(tl, e); if (i >= 0 && S.data) seek(i * S.data.bin); };
  tl.addEventListener("mousedown", (e) => { dragging = true; play(false); at(e); });
  addEventListener("mouseup", () => { dragging = false; });
  tl.addEventListener("mousemove", (e) => {
    if (!S.data || !tl._geom) return;
    if (dragging) at(e);
    const i = barAt(tl, e);
    if (i >= 0) barTip(timelineOpts(), i, e);
  });
  tl.addEventListener("mouseleave", hideTip);
  new ResizeObserver(() => { map.invalidateSize(); fitFirst(); drawAll(); }).observe($("#stage"));
}
let fitted = false;
function fitFirst() {                                 // zoom to the remembered area once the map has its real size
  if (fitted || map.getSize().y <= 100) return;
  fitted = true;
  if (areaLayer) map.fitBounds(areaLayer.getBounds(), { padding: [30, 30], animate: false });
}

// NASA's true-colour image of one day (GIBS, no key). Detail stops at zoom 9, about 250 m.
const GIBS = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/{layer}_CorrectedReflectance_TrueColor/default/{day}/GoogleMapsCompatible_Level9/{z}/{y}/{x}.jpg";
const photoSource = (n) => (n >= toNum("2024-01-01") ? "VIIRS_NOAA20" : n >= toNum("2016-01-01") ? "VIIRS_SNPP" : "MODIS_Terra");
let photo = null, photoDay = null, photoTimer = null;
function syncPhoto() {
  if (!map) return;
  clearTimeout(photoTimer);
  if (!S.photo) {
    if (photo) { map.removeLayer(photo); photo = null; photoDay = null; }
    $("#photo-info").textContent = "";
    $("#photo-opts").hidden = true;
    return;
  }
  $("#photo-opts").hidden = false;
  if (S.playing) return;                                    // one image per day is too much to stream while playing
  const today = toNum(S.meta.today);
  const n = Math.min(today, S.data && S.data.days ? S.data.t0 + S.frame : today - 1);
  if (n === photoDay) return;
  photoTimer = setTimeout(() => {
    photoDay = n;
    const url = GIBS.replace("{layer}", photoSource(n)).replace("{day}", toIso(n));
    if (photo) photo.setUrl(url);
    else photo = L.tileLayer(url, { pane: "photo", opacity: S.photoOpacity, maxZoom: 16, maxNativeZoom: 9, noWrap: true, attribution: 'Daily image: <a href="https://www.earthdata.nasa.gov/engage/open-data-services-software/earthdata-developer-portal/gibs-api" target="_blank" rel="noopener">NASA GIBS</a>' }).addTo(map);
    $("#photo-info").textContent = `Showing ${nice(n)}, one daytime pass. Zoom out if it looks blurred.`;
  }, 300);
}

function wireMap() {
  map = L.map("map", { keyboard: false, minZoom: 2, maxZoom: 16, worldCopyJump: false, maxBounds: [[-88, -200], [88, 200]], maxBoundsViscosity: 0.8, zoomSnap: 1 })
    .setView([25, 15], 3);
  const EOX = "https://tiles.maps.eox.at/wmts/1.0.0/";
  const eoxAttr = '<a href="https://cloudless.eox.at" target="_blank" rel="noopener">Sentinel-2 cloudless</a> by EOX IT Services GmbH (contains modified Copernicus Sentinel data 2024), non-commercial use';
  const fire = 'Fire data: <a href="https://firms.modaps.eosdis.nasa.gov" target="_blank" rel="noopener">NASA FIRMS</a>';
  const hybrid = L.layerGroup([
    L.tileLayer(EOX + "s2cloudless-2024_3857/default/g/{z}/{y}/{x}.jpg", { attribution: `${eoxAttr} | ${fire}`, maxZoom: 16, maxNativeZoom: 14, noWrap: true, zIndex: 1 }),
    L.tileLayer(EOX + "overlay_bright_3857/default/g/{z}/{y}/{x}.png", { attribution: "Labels © OpenStreetMap contributors, EOX", maxZoom: 16, maxNativeZoom: 13, noWrap: true, zIndex: 3 }),
  ]);
  const street = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: `© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors | ${fire}`, maxZoom: 16, noWrap: true, zIndex: 1 });
  // grey maps: the street map's own tiles with the colour taken out (see .grey-dark / .grey-light)
  const grey = (cls) => L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: street.options.attribution, maxZoom: 16, noWrap: true, zIndex: 1, className: cls });
  const bases = { "Satellite with labels": hybrid, "Grey map, dark": grey("grey-dark"), "Grey map, light": grey("grey-light"), "Street map": street };
  if (!bases[S.base]) S.base = "Grey map, dark";
  bases[S.base].addTo(map);
  map.createPane("photo").style.zIndex = 250;               // over the base map and its labels, under the area and dots
  map.getPane("photo").style.pointerEvents = "none";
  L.control.layers(bases, null, { position: "topleft" }).addTo(map);
  map.on("baselayerchange", (e) => { S.base = e.name; save(); });
  dots = el("canvas", { id: "dots" });
  map.getContainer().append(dots);
  map.on("move", drawMap);
  map.on("zoomstart", () => { dots.style.visibility = "hidden"; });
  map.on("zoomend", () => { dots.style.visibility = ""; drawMap(); });
  let raf = 0;
  map.on("mousemove", (e) => {
    if (draw.active) return;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => {
      const hit = nearestDetection(e.containerPoint.x, e.containerPoint.y);
      if (!hit) return hideTip();
      showTip(detectionTip(hit[0], hit[1]), e.originalEvent.clientX, e.originalEvent.clientY);
    });
  });
  map.on("mouseout", () => { cancelAnimationFrame(raf); hideTip(); });
}

async function start() {
  S.meta = await (await api("/api/meta")).json();
  for (const gp of GROUPS) Object.assign(GROUP[gp], { color: css("--" + gp.toLowerCase()), line: css("--" + gp.toLowerCase() + "-line") });
  GROUP.MODIS.ring = true;
  GROUP.VIIRS.tip = "<b>VIIRS</b> is the sharper sensor (375 m pixels). Three satellites have carried it and their detections are the same kind of data, so they are shown together.<br>More satellites means more passes a day and more dots for the same fire: one satellite until 2018, two until 2023, three until S-NPP stopped in Nov 2026, two since. The chart marks those dates.";
  GROUP.MODIS.tip = "<b>MODIS</b> is the older, coarser sensor (1 km pixels) on Terra and Aqua. Its record goes back to 2000, so it is the one to use for years before 2012. Terra stopped in Dec 2026.";
  for (const x of S.meta.satellites) SAT_COLOR[x.id] = GROUP[x.sensor].color;
  S.end = toNum(S.meta.today);
  S.start = S.end - 364;
  restore();
  try { S.saved = (await (await api("/api/areas")).json()).areas; } catch (e) { /* the page works without them */ }
  $("#data-dir").textContent = "Data folder: " + S.meta.data_dir;
  buildSensors();
  buildSources();
  syncInputs();
  wireMap();
  wireDrawing();
  wire();
  showArea();
  showHex();
  if (S.area) setStatus("Pick dates, then press Show detections");
  if (S.example) { $("#area-info").textContent = S.meta.example.note; loadPoints(); }
  requestAnimationFrame(() => { map.invalidateSize(); fitFirst(); drawAll(); });
  watchJob();                                          // pick up a download that is still running
  if (S.liveOn) loadLive();
}
start().catch((e) => { setStatus("Could not start: " + e.message, "error"); console.error(e); });
