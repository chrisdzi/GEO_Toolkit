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

const SAT_COLOR = {};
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
  data: null, frame: 0, trail: 1, speed: 8, playing: false,
};
let map, dots, areaLayer = null;
const sat = (id) => S.meta.satellites.find((s) => s.id === id);

function save() {
  try {
    localStorage.setItem("hotspots-state", JSON.stringify({ area: S.area, start: S.start, end: S.end, sats: [...S.sats], trail: S.trail }));
  } catch (e) { /* no storage */ }
}
function restore() {
  try {
    const o = JSON.parse(localStorage.getItem("hotspots-state") || "null");
    if (!o) return;
    if (Array.isArray(o.area) && o.area.length >= 3) S.area = o.area;
    if (Array.isArray(o.sats)) S.sats = new Set(o.sats.filter((s) => sat(s)));
    if (o.start && o.end && o.start <= o.end) { S.start = o.start; S.end = Math.min(o.end, toNum(S.meta.today)); }
    if ([0, 1, 3, 7, 30].includes(o.trail)) S.trail = o.trail;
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
  if (!draw.active) $("#draw").textContent = has ? "Draw a new area" : "Draw area";
  if (!has) {
    $("#area-info").textContent = "No area yet. Zoom to the place you care about, then draw around it.";
    return;
  }
  areaLayer = L.polygon(S.area, { color: "#ffffff", weight: 1.6, opacity: 0.9, fillColor: "#ffffff", fillOpacity: 0.04, interactive: false }).addTo(map);
  const km2 = areaKm2(S.area);
  $("#area-info").textContent = `${num(km2)} km² (about ${num(Math.sqrt(km2))} km across).`;
}
function setArea(pts) {
  S.area = pts;
  S.data = null;
  $("#plan").hidden = true;
  showArea();
  save();
  drawAll();
  setStatus(pts ? "Pick dates, then press Show detections" : "Draw an area to begin");
}

const draw = { active: false, pts: [], line: null, guide: null };
function setDrawing(on) {
  draw.active = on;
  draw.pts = [];
  draw.line.setLatLngs([]); draw.guide.setLatLngs([]);
  if (on) map.doubleClickZoom.disable(); else map.doubleClickZoom.enable();
  map.getContainer().style.cursor = on ? "crosshair" : "";
  $("#draw").textContent = on ? "Drawing: double-click to finish" : S.area ? "Draw a new area" : "Draw area";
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
function wireDrawing() {
  draw.line = L.polyline([], { color: "#ffffff", weight: 1.6, interactive: false }).addTo(map);
  draw.guide = L.polyline([], { color: "#ffffff", weight: 1, opacity: 0.6, dashArray: "4 4", interactive: false }).addTo(map);
  map.on("click", (e) => {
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
  $("#zoom-area").addEventListener("click", () => areaLayer && map.fitBounds(areaLayer.getBounds(), { padding: [30, 30] }));
}

// ---------- getting data ----------
const request = () => ({ geometry: geometry(), start: toIso(S.start), end: toIso(S.end), satellites: [...S.sats] });
const AUTO_SECONDS = 60;       // shorter downloads start without asking
let pollTimer = null;

async function go() {
  if (!S.area) return;
  $("#plan").hidden = true;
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
    const buf = await res.arrayBuffer();
    const hl = new DataView(buf).getUint32(0, true);
    const d = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hl)));
    let off = 4 + hl;
    for (const a of d.arrays) {
      const T = TYPES[a.dtype];
      d[a.name] = new T(buf.slice(off, off + a.length * T.BYTES_PER_ELEMENT));
      off += a.length * T.BYTES_PER_ELEMENT;
    }
    prepare(d);
    S.data = d;
    S.frame = keepDay != null && keepDay >= d.t0 && keepDay < d.t0 + d.days ? keepDay - d.t0 : busiestRecent(d);
    describe();
    drawAll();
  } catch (e) {
    if (e.name !== "AbortError") setStatus("Could not load detections: " + e.message, "error");
  }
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
}
function busiestRecent(d) {                                 // open on the latest day that has detections
  for (let f = d.days - 1; f >= 0; f--) if (d.off && d.off[f + 1] > d.off[f]) return f;
  return d.days - 1;
}

function describe() {
  const d = S.data, lg = $("#legend");
  lg.replaceChildren();
  if (d.mode === "too_big") {
    setStatus(`${num(d.total)} detections is more than the page can show at once (limit ${num(S.meta.max_points)}): shorten the dates or draw a smaller area`, "error");
  } else if (d.mode === "empty") {
    setStatus(S.sats.size ? "No detections in this area for these dates and satellites" : "Tick at least one satellite");
  } else {
    setStatus(`${num(d.total)} detections in the area · each dot is one hot pixel`
      + (d.provisional ? ` · ${num(d.provisional)} provisional` : ""));
    for (const s of d.satellites) lg.append(el("div", { class: "row" }, el("span", { class: "swatch", style: `background:${SAT_COLOR[s]}` }), sat(s).label));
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
  if (!S.playing) return;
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
  const d = S.data, ok = d && d.days;
  $("#day").disabled = !ok;
  if (!ok) { $("#clock").textContent = ""; return; }
  const [lo, hi] = windowFrames();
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
  if (!d || !d.lat || !d.lat.length) return;
  const { scale, ox, oy } = projector();
  const [lo, hi] = windowFrames();
  const z = map.getZoom(), r = z >= 11 ? 5 : z >= 8 ? 4 : z >= 6 ? 3 : 2, h = r / 2;
  const a = d.off[lo], b = d.off[hi + 1];
  for (let pass = 0; pass < 2; pass++) {                    // low confidence first and faint, the rest on top
    g.globalAlpha = pass === 0 ? 0.3 : 0.9;
    for (let s = 0; s < d.satellites.length; s++) {
      g.fillStyle = SAT_COLOR[d.satellites[s]];
      for (let i = a; i < b; i++) {
        if (d.s[i] !== s || ((d.flags[i] >> 1 & 3) === 0) !== (pass === 0)) continue;
        const x = d.mx[i] * scale - ox, y = d.my[i] * scale - oy;
        if (x < -4 || y < -4 || x > W + 4 || y > H + 4) continue;
        g.fillRect(x - h, y - h, r, r);
      }
    }
  }
  g.globalAlpha = 1;
}
function nearestDetection(px, py) {
  const d = S.data;
  if (!d || d.mode !== "points") return null;
  const [lo, hi] = windowFrames();
  const a = d.off[lo], b = d.off[hi + 1];
  if (b - a > 150000) return null;
  const { scale, ox, oy } = projector();
  let best = -1, bd = 49;
  for (let i = a; i < b; i++) {
    const q = (d.mx[i] * scale - ox - px) ** 2 + (d.my[i] * scale - oy - py) ** 2;
    if (q < bd) { bd = q; best = i; }
  }
  return best < 0 ? null : best;
}
function detectionTip(i) {
  const d = S.data, s = sat(d.satellites[d.s[i]]), fl = d.flags[i];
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
  const padL = 40, padR = 6, padT = 6, padB = 16;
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
      g.fillStyle = SAT_COLOR[s];
      g.fillRect(padL + i * bw, y - h, Math.max(1, bw - gap), h);
      y -= h;
    }
  }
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
function barAt(canvas, e) {
  const g = canvas._geom, r = canvas.getBoundingClientRect();
  if (!g || !g.n) return -1;
  return Math.max(0, Math.min(g.n - 1, Math.floor((e.clientX - r.left - g.padL) / g.pw * g.n)));
}
function barTip(o, i, e) {
  const d0 = o.t0 + i * o.step, d1 = Math.min(o.last, d0 + o.step - 1);
  let html = `<b>${d0 === d1 ? nice(d0) : nice(d0) + " – " + nice(d1)}</b>`, total = 0;
  for (const s of o.sats) {
    total += o.series[s][i];
    html += `<div class="trow"><span class="swatch" style="background:${SAT_COLOR[s]}"></span><span>${sat(s).label}</span><span>${o.series[s][i].toLocaleString("en-US")}</span></div>`;
  }
  if (o.sats.length > 1) html += `<div class="trow"><span></span><span>All</span><span>${total.toLocaleString("en-US")}</span></div>`;
  html += `<span class="dim">Nominal and high confidence only</span>`;
  showTip(html, e.clientX, e.clientY);
}
function timelineOpts() {
  const d = S.data, [lo, hi] = windowFrames();
  return { series: d.binned, sats: d.satellites, t0: d.t0, step: d.bin, last: d.t0 + d.days - 1,
    cursor: [Math.floor(lo / d.bin), Math.floor(hi / d.bin)] };
}
function drawTimeline() {
  const c = $("#timeline"), d = S.data;
  if (!d || !d.daily || !d.satellites.length) { const [g, W, H] = sizeCanvas(c); g.clearRect(0, 0, W, H); c._geom = null; return; }
  drawBars(c, timelineOpts());
}

// ---------- panel ----------
function buildSensors() {
  const box = $("#sensors");
  for (const group of ["VIIRS", "MODIS"]) {
    box.append(el("h3", { text: group === "VIIRS" ? "VIIRS · 375 m pixels" : "MODIS · 1 km pixels, back to 2000" }));
    for (const s of S.meta.satellites.filter((x) => x.sensor === group)) {
      const cb = el("input", { type: "checkbox", checked: S.sats.has(s.id), "data-sat": s.id });
      cb.addEventListener("change", () => {
        cb.checked ? S.sats.add(s.id) : S.sats.delete(s.id);
        save();
        if (S.data) loadPoints();
      });
      const span = s.to ? `${s.from.slice(0, 4)} to ${nice(toNum(s.to))}` : `since ${s.from.slice(0, 4)}`;
      box.append(el("label", { class: "check" + (s.to ? " off" : ""), "data-tip": `<b>${s.label}</b> carries the ${s.sensor} sensor (${s.pixel} pixels).<br>Data from ${nice(toNum(s.from))}${s.to ? " until it stopped on " + nice(toNum(s.to)) : " to today"}.` }, cb,
        el("span", { class: "swatch", style: `background:${SAT_COLOR[s.id]}` }),
        el("span", { class: "name", text: s.label }), el("span", { class: "sub", text: span })));
    }
  }
}
function showTab(name, anchor) {
  for (const o of document.querySelectorAll("nav button")) o.setAttribute("aria-selected", o.dataset.tab === name);
  for (const t of document.querySelectorAll(".tab")) t.hidden = t.id !== "tab-" + name;
  if (name === "map") { map.invalidateSize(); drawAll(); } else play(false);
  if (anchor) document.getElementById(anchor)?.scrollIntoView();
}
function buildSources() {
  const planned = $("#planned");
  for (const s of S.meta.sources.filter((x) => x.status === "planned")) {
    planned.append(el("div", { class: "planned" }, el("b", { text: s.title }), el("span", { text: s.detail }),
      el("a", { text: "How this will connect", onclick: () => showTab("sources", "src-" + s.anchor) })));
  }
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
      card(by("firms_key"), ["The public copy can be a few days behind. A free key lets the tool ask NASA directly for the newest days (coming in the next version). Get one at ",
        link("https://firms.modaps.eosdis.nasa.gov/api/map_key/", "firms.modaps.eosdis.nasa.gov"), ", then put it in a file named .env in the data folder as FIRMS_MAP_KEY=your key."]),
      card(by("local_archive"), "For people who already hold a bulk copy of FIRMS: point settings.toml in the data folder at it and those years are read in place.")),
    el("h3", { text: "Not connected yet" }),
    el("p", { text: "These are planned. They are listed so you can see where the tool is going; nothing here works yet." }),
    el("div", { class: "cards" }, S.meta.sources.filter((s) => s.status === "planned").map((s) => card(s))),
    el("h3", { text: "Credits" }),
    el("p", {}, "Fire data: NASA FIRMS / LANCE, republished by the Portolan project. Map: Sentinel-2 cloudless by EOX IT Services GmbH (contains modified Copernicus Sentinel data), free for non-commercial use; street map © OpenStreetMap contributors. Full terms are in ATTRIBUTION.md."));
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
      save();
    }, 500);
  };
  for (const i of [$("#start"), $("#end")]) { i.addEventListener("change", onDate); i.min = S.meta.first_day; i.max = S.meta.today; }
  $("#presets").addEventListener("click", (e) => {
    if (!e.target.dataset.days) return;
    const days = +e.target.dataset.days;
    S.end = toNum(S.meta.today);
    S.start = days ? S.end - days + 1 : toNum("2012-01-20");
    for (const i of [$("#start"), $("#end")]) i.classList.remove("bad");
    syncInputs();
    save();
  });
  $("#go").addEventListener("click", go);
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
  let fitted = false;                                 // zoom to a saved area once the map has its real size
  new ResizeObserver(() => {
    map.invalidateSize();
    if (!fitted && map.getSize().y > 100) {
      fitted = true;
      if (areaLayer) map.fitBounds(areaLayer.getBounds(), { padding: [30, 30], animate: false });
    }
    drawAll();
  }).observe($("#stage"));
}

function wireMap() {
  map = L.map("map", { keyboard: false, minZoom: 2, maxZoom: 16, worldCopyJump: false, maxBounds: [[-88, -200], [88, 200]], maxBoundsViscosity: 0.8, zoomSnap: 1 })
    .setView([25, 15], 3);
  const EOX = "https://tiles.maps.eox.at/wmts/1.0.0/";
  const eoxAttr = '<a href="https://cloudless.eox.at" target="_blank" rel="noopener">Sentinel-2 cloudless</a> by EOX IT Services GmbH (contains modified Copernicus Sentinel data 2024), non-commercial use';
  const fire = 'Fire data: <a href="https://firms.modaps.eosdis.nasa.gov" target="_blank" rel="noopener">NASA FIRMS</a>';
  const hybrid = L.layerGroup([
    L.tileLayer(EOX + "s2cloudless-2024_3857/default/g/{z}/{y}/{x}.jpg", { attribution: `${eoxAttr} | ${fire}`, maxZoom: 16, maxNativeZoom: 14, noWrap: true }),
    L.tileLayer(EOX + "overlay_bright_3857/default/g/{z}/{y}/{x}.png", { attribution: "Labels © OpenStreetMap contributors, EOX", maxZoom: 16, maxNativeZoom: 13, noWrap: true }),
  ]).addTo(map);
  const street = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: `© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors | ${fire}`, maxZoom: 16, noWrap: true });
  L.control.layers({ "Satellite with labels": hybrid, "Street map": street }, null, { position: "topleft" }).addTo(map);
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
      const i = nearestDetection(e.containerPoint.x, e.containerPoint.y);
      if (i == null) return hideTip();
      showTip(detectionTip(i), e.originalEvent.clientX, e.originalEvent.clientY);
    });
  });
  map.on("mouseout", () => { cancelAnimationFrame(raf); hideTip(); });
}

async function start() {
  S.meta = await (await api("/api/meta")).json();
  for (const s of S.meta.satellites) SAT_COLOR[s.id] = css("--sat-" + s.id);
  S.end = toNum(S.meta.today);
  S.start = S.end - 364;
  restore();
  $("#data-dir").textContent = "Data folder: " + S.meta.data_dir;
  buildSensors();
  buildSources();
  syncInputs();
  wireMap();
  wireDrawing();
  wire();
  showArea();
  if (S.area) setStatus("Pick dates, then press Show detections");
  requestAnimationFrame(() => { map.invalidateSize(); drawAll(); });
  watchJob();                                          // pick up a download that is still running
}
start().catch((e) => { setStatus("Could not start: " + e.message, "error"); console.error(e); });
