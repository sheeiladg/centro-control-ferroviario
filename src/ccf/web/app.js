// Centro de Control Ferroviario: lógica del panel web.
// Solo habla con la API del mismo servidor. Todo texto externo se escapa antes de pintarlo.
"use strict";

const REFRESH_MS = 30000;
const COLORS = { ok: "#2fca72", leve: "#f5a524", grave: "#ef4444" };
const SERIES = ["#8b6cf6", "#5b8def", "#34c7c0", "#a78bfa", "#f472b6", "#94a3b8"];
const KIND_LABELS = {
  retraso_anomalo: "Retraso anómalo",
  propagacion_corredor: "Retrasos en cadena",
  incidencia_multiservicio: "Incidencia multilínea",
};
const CITIES = [
  ["Madrid", -3.70, 40.42, true], ["Barcelona", 2.17, 41.39, true], ["València", -0.38, 39.47, true],
  ["Sevilla", -5.98, 37.39, true], ["Bilbao", -2.93, 43.26], ["Zaragoza", -0.88, 41.65], ["Málaga", -4.42, 36.72],
  ["A Coruña", -8.41, 43.36], ["Santiago", -8.54, 42.88], ["Oviedo", -5.85, 43.36], ["Santander", -3.81, 43.46],
  ["Valladolid", -4.72, 41.65], ["Salamanca", -5.66, 40.97], ["Burgos", -3.70, 42.34], ["León", -5.57, 42.60],
  ["Pamplona", -1.64, 42.81], ["Córdoba", -4.78, 37.89], ["Granada", -3.60, 37.18], ["Murcia", -1.13, 37.99],
  ["Alicante", -0.49, 38.35], ["Badajoz", -6.97, 38.88], ["Toledo", -4.03, 39.86], ["Castelló", -0.05, 39.99],
  ["Vitoria", -2.67, 42.85], ["Cádiz", -6.29, 36.53],
];

const state = {
  threshold: 15, trains: [], anomalies: [], notices: [], history: [], status: null,
  offProducts: new Set(), offLevels: new Set(), offTypes: new Set(), offCorridors: new Set(),
  view: "monitor", asked: [], cfg: null,
  search: "", detailTab: "resumen", alertTab: "anom", chat: [],
  follow: new Set(JSON.parse(localStorage.getItem("ccf-follow") || "[]")),
};

// ---------------------------------------------------------------- utilidades
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "—").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const routeText = (t) => (t.origin && t.destination ? `${esc(t.origin)} → ${esc(t.destination)}`
  : t.destination ? `hacia ${esc(t.destination)}` : t.origin ? `desde ${esc(t.origin)}` : "recorrido desconocido");
const fmt = (n, d = 0) => Number(n).toLocaleString("es-ES", { minimumFractionDigits: d, maximumFractionDigits: d });
const hhmm = (d) => new Date(d).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Madrid" });
const level = (d) => (d < 5 ? "ok" : d < state.threshold ? "leve" : "grave");
// Niveles del protocolo de retrasos (docs/protocolos/01): 0 en hora (< 5 min), 1 leve (5-14),
// 2 relevante (15-29) y 3 grave (≥ 30). En el mapa, los niveles 2 y 3 se pintan en rojo.
const LEVEL_LABEL = { ok: "En hora", leve: "Retraso leve", grave: "Relevante o grave" };
const corridorOf = (t) => t.corridor || t.line || "Sin corredor asignado";

async function api(path, options = {}) {
  // Las consultas de datos tienen 20 s de margen; el chat y los análisis, 5,5 minutos (el modelo va en CPU
  // y la API corta a los 300 s, así que el panel siempre recibe su mensaje de error).
  const timeout = options.method === "POST" ? 330000 : 20000;
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, signal: AbortSignal.timeout(timeout), ...options });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) { /* sin JSON */ }
    throw new Error(detail);
  }
  return res.headers.get("content-type")?.includes("json") ? res.json() : res.text();
}
function toast(t) { const el = $("#toast"); el.textContent = t; el.classList.remove("hidden"); clearTimeout(toast.h); toast.h = setTimeout(() => el.classList.add("hidden"), 5000); }

const ICON = {
  warn: '<svg viewBox="0 0 24 24"><path d="M12 3l10 18H2z"/><path d="M12 10v4M12 17h.01"/></svg>',
  info: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></svg>',
  star: '<svg viewBox="0 0 24 24"><path d="M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/></svg>',
};

// ---------------------------------------------------------------- reloj
function tick() {
  const now = new Date();
  $("#time").textContent = now.toLocaleTimeString("es-ES", { timeZone: "Europe/Madrid" });
  $("#date").textContent = now.toLocaleDateString("es-ES", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "Europe/Madrid" });
}
tick(); setInterval(tick, 1000);

// ---------------------------------------------------------------- mapa
// Mapa base propio, sin servicios externos ni claves: países de Natural Earth (dominio público),
// provincias de España y la red ferroviaria, servidos por la propia API. Funciona también sin Internet.
const baseStyle = () => ({
    version: 8,
    sources: {
      paises: { type: "geojson", data: "paises.geojson" },
      provincias: { type: "geojson", data: "provincias.geojson" },
      // Red ferroviaria: vías de Natural Earth recortadas a España (solo orientativa)
      red: { type: "geojson", data: "red.geojson" },
    },
    layers: [
      { id: "mar", type: "background", paint: { "background-color": "#060912" } },
      { id: "tierra", type: "fill", source: "paises", paint: { "fill-color": ["case", ["get", "es"], "#10152a", "#0c1020"] } },
      { id: "fronteras", type: "line", source: "paises", paint: { "line-color": "#2a3256", "line-width": 0.9 } },
      { id: "prov-fill", type: "fill", source: "provincias", paint: { "fill-color": "#121831", "fill-opacity": 0.6 } },
      { id: "prov-line", type: "line", source: "provincias", paint: { "line-color": "#232a4a", "line-width": 0.6 } },
      { id: "red-sec", type: "line", source: "red", filter: ["!", ["get", "principal"]],
        paint: { "line-color": "#3b3f7a", "line-width": ["interpolate", ["linear"], ["zoom"], 5, 0.6, 9, 1.4], "line-opacity": 0.7 } },
      { id: "red-pri", type: "line", source: "red", filter: ["get", "principal"],
        paint: { "line-color": "#6d5bd0", "line-width": ["interpolate", ["linear"], ["zoom"], 5, 1.1, 9, 2.4], "line-opacity": 0.85 } },
    ],
  });
const map = new maplibregl.Map({
  container: "map", center: [-3.6, 40.1], zoom: 5.35, attributionControl: false,
  style: baseStyle(),
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");

map.on("load", () => {
  map.addSource("trenes", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  map.addLayer({ id: "trenes-glow", type: "circle", source: "trenes",
    paint: { "circle-radius": ["case", ["==", ["get", "type"], "commuter"], 6, 9], "circle-blur": 1,
      "circle-color": ["match", ["get", "level"], "ok", COLORS.ok, "leve", COLORS.leve, COLORS.grave], "circle-opacity": 0.35 } });
  map.addLayer({ id: "trenes-halo", type: "circle", source: "trenes", filter: ["==", ["get", "flag"], true],
    paint: { "circle-radius": 9, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": "#ffffff", "circle-stroke-width": 1.4 } });
  map.addLayer({ id: "trenes", type: "circle", source: "trenes",
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 5, ["case", ["==", ["get", "type"], "commuter"], 2.4, 3.8], 10, ["case", ["==", ["get", "type"], "commuter"], 5, 8]],
      "circle-color": ["match", ["get", "level"], "ok", COLORS.ok, "leve", COLORS.leve, COLORS.grave],
      "circle-stroke-color": "#070a14", "circle-stroke-width": 0.8,
    } });

  CITIES.forEach(([name, lon, lat, big]) => {
    const el = document.createElement("div");
    el.className = "city" + (big ? " big" : "");
    el.textContent = name;
    new maplibregl.Marker({ element: el, anchor: "left", offset: [-5, 0] }).setLngLat([lon, lat]).addTo(map);
  });

  const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10 });
  map.on("mousemove", "trenes", (e) => { map.getCanvas().style.cursor = "pointer"; popup.setLngLat(e.features[0].geometry.coordinates).setHTML(popupHTML(e.features[0].properties)).addTo(map); });
  map.on("mouseleave", "trenes", () => { map.getCanvas().style.cursor = ""; popup.remove(); });

  if (state.trains.length) render();  // si los datos llegaron antes que el mapa, se pintan ahora
});

function popupHTML(t) {
  return `<div class="pp-t">${esc(t.product)} ${esc(t.train_code)}</div><div class="pp-r">${routeText(t)}</div>
    <div class="pp-r">Próxima: ${esc(t.next_station)}</div><div class="pp-r" style="color:${COLORS[t.level]}">Retraso: ${esc(t.delay_min)} min</div>`;
}

// ---------------------------------------------------------------- datos
let failures = 0;
// Los datos se piden desde el principio, sin esperar al mapa. Si una petición falla
// (p. ej. la API aún está arrancando), se reintenta a los 5 s en vez de a los 30 s.
async function refreshLoop() {
  try { await refresh(); } catch (err) { console.error(err); }
  setTimeout(refreshLoop, failures ? 5000 : REFRESH_MS);
}
async function refresh() {
  // allSettled: si una petición falla o tarda, el resto del panel se actualiza igualmente.
  const [st, tr, an, no, hi] = await Promise.allSettled([
    api("/status"), api("/trains"), api("/anomalies"), api("/alerts"), api("/history?hours=4"),
  ]);
  if (st.status === "rejected") {
    failures += 1;
    if (failures >= 2) { setNet(false); toast(`Sin conexión con la API: ${st.reason.message}`); }
    return;
  }
  failures = 0;
  try {
    const status = st.value;
    const trains = tr.status === "fulfilled" ? tr.value : state.trains;
    const anomalies = an.status === "fulfilled" ? an.value : state.anomalies;
    const notices = no.status === "fulfilled" ? no.value : state.notices;
    const history = hi.status === "fulfilled" ? hi.value : state.history;
    state.status = status;
    state.threshold = status.umbral_min || 15;
    document.querySelectorAll(".thr").forEach((el) => { el.textContent = state.threshold; });
    const flagged = new Set(anomalies.flatMap((a) => a.train_ids || []));
    state.trains = trains.map((t) => ({ ...t, level: level(t.delay_min), flag: flagged.has(t.id) }));
    Object.assign(state, { anomalies, notices, history });
    setNet(true);
    render();
  } catch (err) {
    console.error(err);
    toast(`Error al pintar el panel: ${err.message}`);
  }
}

function setNet(ok) {
  const pill = $("#net-pill");
  const serious = state.anomalies.some((a) => a.severity === "alta");
  pill.className = "pill " + (!ok ? "off" : serious ? "warn" : "");
  $("#net-text").textContent = !ok ? "Sin conexión" : serious ? "Red con incidencias" : "Red operativa";
  const ready = ok && state.status?.modelo_listo !== false;
  const dot = $("#agent-dot");
  dot.className = "online" + (!ok ? " off" : ready ? "" : " loading");
  dot.title = !ok ? "Sin conexión con la API" : ready ? "Modelo cargado y listo" : "Cargando el modelo en Ollama…";
  $("#agent-state-txt").textContent = !ok ? "Sin conexión" : ready ? "En línea" : "Cargando modelo";
}

const visible = () => {
  const q = state.search.trim().toLowerCase();
  return state.trains.filter((t) => !state.offProducts.has(t.product) && !state.offLevels.has(t.level) && !state.offTypes.has(t.type) && !state.offCorridors.has(corridorOf(t)) &&
    (!q || [t.train_code, t.origin, t.destination, t.next_station, t.product, t.corridor, t.line].some((v) => (v || "").toLowerCase().includes(q))));
};

// ---------------------------------------------------------------- pintado
function render() {
  const trains = visible();
  map.getSource("trenes")?.setData({ type: "FeatureCollection",
    features: trains.map((t) => ({ type: "Feature", geometry: { type: "Point", coordinates: [t.longitude, t.latitude] }, properties: t })) });
  renderFilters(); renderKpis(trains); renderDetail(trains); renderStatusbar(trains);
  renderFollow(trains); renderAlerts(); renderAgentIncidents();
  // Las gráficas necesitan saber su anchura: solo se dibujan si su pantalla está a la vista
  if (state.view === "monitor") renderSparks();
  if (state.view === "analytics") { renderChart(); renderDonut(trains); renderPunctBars(trains); renderSystemMini(); }
}

function check(on, label, n, attr, swatch) {
  return `<div class="check ${on ? "on" : ""}" ${attr}><span class="box"></span>${swatch ? `<span class="sw" style="background:${swatch}"></span>` : ""}${esc(label)} <span class="n">(${fmt(n)})</span></div>`;
}

function renderFilters() {
  const byProduct = countBy(state.trains, "product");
  const products = Object.entries(byProduct).sort((a, b) => b[1] - a[1]).slice(0, 8);
  $("#f-product").innerHTML = check(state.offProducts.size === 0, "Todos", state.trains.length, 'data-all="product"') +
    products.map(([p, n]) => check(!state.offProducts.has(p), p, n, `data-product="${esc(p)}"`)).join("");
  const byLevel = countBy(state.trains, "level");
  $("#f-level").innerHTML = ["ok", "leve", "grave"].map((l) => check(!state.offLevels.has(l), LEVEL_LABEL[l], byLevel[l] || 0, `data-level="${l}"`, COLORS[l])).join("");
  const byType = countBy(state.trains, "type");
  $("#f-type").innerHTML = [["long_distance", "Larga y media distancia"], ["commuter", "Cercanías"]]
    .map(([k, label]) => check(!state.offTypes.has(k), label, byType[k] || 0, `data-ttype="${k}"`)).join("");
  const corridors = Object.entries(countBy(state.trains.map((t) => ({ c: corridorOf(t) })), "c")).sort((a, b) => b[1] - a[1]).slice(0, 14);
  $("#f-corridor").innerHTML = corridors.map(([c, n]) => check(!state.offCorridors.has(c), c, n, `data-corr="${esc(c)}"`)).join("");
}

function countBy(arr, key) { return arr.reduce((acc, x) => ((acc[x[key]] = (acc[x[key]] || 0) + 1), acc), {}); }

function renderKpis(trains) {
  const delayed = trains.filter((t) => t.delay_min >= 5).length;
  const punct = trains.length ? (100 * trains.filter((t) => t.delay_min < 5).length) / trains.length : 0;
  const ref = refPoint();
  const nowN = state.trains.length;
  // La variación solo se muestra si el punto de referencia es comparable (evita el "+18.000 %"
  // que salía cuando el primer punto del histórico tenía muy pocos trenes).
  const comparable = ref && ref.trenes >= 0.5 * nowN && ref.trenes <= 2 * nowN;
  const dTrains = comparable ? signed(100 * (nowN - ref.trenes) / ref.trenes, 1, "%") : "";
  const avg = trains.length ? trains.reduce((s, t) => s + t.delay_min, 0) / trains.length : 0;
  $("#k-trains").textContent = fmt(trains.length);
  $("#k-trains-d").textContent = dTrains;
  $("#a-trains").textContent = fmt(trains.length);
  $("#a-trains-d").textContent = dTrains;
  $("#a-avg").textContent = `${fmt(avg, 1)} min`;
  const dAvg = comparable ? avg - ref.retraso_medio : null;
  $("#a-avg-d").textContent = dAvg === null ? "" : `${dAvg <= 0 ? "↓" : "↑"} ${fmt(Math.abs(dAvg), 1)} min`;
  $("#a-avg-d").className = "kpi-d " + (dAvg !== null && dAvg > 0.05 ? "red" : "green");
  $("#a-incid").textContent = fmt(state.anomalies.length + state.notices.length);
  $("#a-incid-d").textContent = state.anomalies.length ? `${state.anomalies.length} anomalías` : "";
  $("#k-delayed").textContent = fmt(delayed);
  $("#k-delayed-d").textContent = trains.length ? `${fmt((100 * delayed) / trains.length, 1)}%` : "";
  $("#k-incid").textContent = fmt(state.anomalies.length + state.notices.length);
  $("#k-incid-d").textContent = state.anomalies.length ? `${state.anomalies.length} anomalías` : "";
  $("#k-punct").textContent = trains.length ? `${fmt(punct, 1)}%` : "–";
  const dp = comparable ? punct - ref.pct_puntuales : null;
  $("#k-punct-d").textContent = dp === null ? "" : `${dp >= 0 ? "↑" : "↓"} ${fmt(Math.abs(dp), 1)} p.p.`;
  $("#k-punct-d").className = "kpi-d " + (dp !== null && dp < 0 ? "red" : "green");
}
// Punto del histórico más cercano a "hace 1 hora"
function refPoint() {
  const h = state.history;
  if (h.length < 2) return null;
  const target = Date.now() - 3600e3;
  const best = h.slice(0, -1).reduce((b, p) => (Math.abs(new Date(p.t + "Z") - target) < Math.abs(new Date(b.t + "Z") - target) ? p : b));
  // sin datos de hace aproximadamente 1 h (p. ej. justo después de un despliegue) no se compara
  return Math.abs(new Date(best.t + "Z") - target) <= 15 * 60e3 ? best : null;
}
function signed(v, d, unit) { return `${v >= 0 ? "+" : "−"}${fmt(Math.abs(v), d)}${unit}`; }

function renderDetail(trains) {
  const worst = trains.reduce((m, t) => (!m || t.delay_min > m.delay_min ? t : m), null);
  const lines = new Set(trains.map((t) => t.corridor || t.line).filter(Boolean));
  const avg = trains.length ? trains.reduce((s, t) => s + t.delay_min, 0) / trains.length : 0;
  const rows = state.detailTab === "resumen" ? [
    ["Corredores y líneas activos", fmt(lines.size)], ["Trenes en circulación", fmt(trains.length)],
    ["Retraso medio", `${fmt(avg, 1)} min`], ["Tren más retrasado", worst ? `+${worst.delay_min} min` : "–", "red"],
  ] : [
    ["En hora (< 5 min)", fmt(trains.filter((t) => t.level === "ok").length)],
    [`Leve (5–${state.threshold - 1} min)`, fmt(trains.filter((t) => t.level === "leve").length)],
    [`Relevante (${state.threshold}–29 min)`, fmt(trains.filter((t) => t.delay_min >= state.threshold && t.delay_min < 30).length)],
    ["Grave, nivel 3 (≥ 30 min)", fmt(trains.filter((t) => t.delay_min >= 30).length), "red"],
    ["Afectados por alertas", fmt(trains.filter((t) => t.flag).length)],
  ];
  $("#detail-body").innerHTML = rows.map(([k, v, c]) => `<div class="drow"><span>${esc(k)}</span><b class="${c || ""}">${esc(v)}</b></div>`).join("");
}

function renderStatusbar(trains) {
  const n = trains.length || 1;
  const c = countBy(trains, "level");
  const pct = (k) => `${fmt((100 * (c[k] || 0)) / n, 1)}%`;
  const corridors = new Set(trains.map(corridorOf)).size;
  const stations = new Set(trains.flatMap((t) => [t.origin, t.destination, t.next_station]).filter(Boolean)).size;
  const last = state.status?.datos_de;
  const item = (color, label, v, sub) => `<div class="sb-i"><i style="background:${color}"></i><div><div class="sb-k">${esc(label)}</div><div class="sb-v">${esc(v)} <span>${esc(sub)}</span></div></div></div>`;
  $("#statusbar").innerHTML = item(COLORS.ok, "En hora", fmt(c.ok || 0), pct("ok")) + item(COLORS.leve, "Retraso leve", fmt(c.leve || 0), pct("leve")) +
    item(COLORS.grave, "Relevante o grave", fmt(c.grave || 0), pct("grave")) +
    item("#8b6cf6", "Corredores y líneas", fmt(corridors), "activos") + item("#5b8def", "Estaciones", fmt(stations), "en ruta") +
    `<div class="sb-i sb-time"><div><div class="sb-k">Última actualización</div><div class="sb-v">${last ? esc(hhmm(last)) : esc(hhmm(Date.now()))}</div></div></div>`;
}

function sparkline(svg, values, color) {
  const W = svg.clientWidth || 110, H = svg.clientHeight || 36;
  if (values.length < 2) { svg.innerHTML = ""; return; }
  const min = Math.min(...values), max = Math.max(...values), span = max - min || 1;
  const pts = values.map((v, i) => `${((i * (W - 4)) / (values.length - 1) + 2).toFixed(1)},${(H - 3 - ((v - min) / span) * (H - 6)).toFixed(1)}`);
  svg.innerHTML = `<polyline points="${pts.join(" ")}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linejoin="round"/>`;
}
function renderSparks() {
  const h = state.history;
  sparkline($("#sp-trains"), h.map((p) => p.trenes), "#8b6cf6");
  sparkline($("#sp-delayed"), h.map((p) => p.pct_retrasados), COLORS.leve);
  sparkline($("#sp-delay"), h.map((p) => p.retraso_medio), COLORS.grave);
}

function renderAgentIncidents() {
  $("#agent-anom-n").textContent = state.anomalies.length;
  $("#agent-incidents").innerHTML = state.anomalies.length ? state.anomalies.slice(0, 6).map((a, i) => `
    <div class="mi"><span class="aic ${esc(a.severity)}">${ICON.warn}</span>
      <div class="mi-t"><b>${esc(a.title)}</b><span>${esc(KIND_LABELS[a.kind] || a.kind)}</span></div>
      <button class="mini" data-explain="${i}">Analizar</button></div>`).join("") : '<div class="empty">Sin situaciones anómalas.</div>';
}

function renderPunctBars(trains) {
  const svg = $("#punct-bars");
  const groups = Object.entries(countBy(trains, "product")).sort((a, b) => b[1] - a[1]).slice(0, 7);
  const W = svg.clientWidth || 300, H = svg.clientHeight || 170, L = 28, B = 30, T = 14, R = 4;
  if (!groups.length) { svg.innerHTML = ""; return; }
  const y = (v) => T + (H - T - B) * (1 - v / 100);
  const bw = (W - L - R) / groups.length;
  const grid = [0, 50, 100].map((v) => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#1f2740"/><text x="0" y="${y(v) + 3}">${v}%</text>`).join("");
  const bars = groups.map(([name], i) => {
    const set = trains.filter((t) => t.product === name);
    const p = (100 * set.filter((t) => t.delay_min < 5).length) / set.length;
    const x = L + i * bw + bw * 0.2, w = bw * 0.6;
    const label = name.length > 10 ? name.slice(0, 9) + "…" : name;
    return `<rect x="${x}" y="${y(p)}" width="${w}" height="${y(0) - y(p)}" rx="3" fill="${SERIES[i % SERIES.length]}"/>
      <text x="${x + w / 2}" y="${y(p) - 4}" text-anchor="middle" fill="#e8ebf5">${fmt(p, 0)}%</text>
      <text x="${x + w / 2}" y="${H - 14}" text-anchor="middle">${esc(label)}</text>
      <text x="${x + w / 2}" y="${H - 3}" text-anchor="middle">${fmt(set.length)} trenes</text>`;
  }).join("");
  svg.innerHTML = grid + bars;
}

function renderFollow(trains) {
  const followed = state.trains.filter((t) => state.follow.has(t.id));
  const rest = trains.filter((t) => !state.follow.has(t.id) && t.delay_min > 0).sort((a, b) => b.delay_min - a.delay_min);
  const list = [...followed, ...rest].slice(0, 40);
  $("#follow-hint").textContent = followed.length ? `${followed.length} seguidos` : "Marca con ★";
  $("#follow-list").innerHTML = list.length ? list.map((t) => `
    <div class="ft" data-id="${esc(t.id)}" style="--c:${COLORS[t.level]}">
      <span class="name">${esc(t.product)} ${esc(t.train_code)}</span>
      <span class="chip ${t.level}">${t.level === "ok" ? "En hora" : `+${esc(t.delay_min)} min`}</span>
      <button class="star ${state.follow.has(t.id) ? "on" : ""}" data-star="${esc(t.id)}" title="Seguir">${ICON.star}</button>
      <span class="route">${routeText(t)}</span>
    </div>`).join("") : '<div class="empty">No hay trenes con estos filtros.</div>';
}

function renderAlerts() {
  const box = $("#alert-list");
  if (state.alertTab === "anom") {
    box.innerHTML = state.anomalies.length ? state.anomalies.map((a, i) => `
      <div class="al">
        <span class="aic ${esc(a.severity)}">${ICON.warn}</span>
        <span class="t">${esc(a.title)}</span>
        <span class="act"><button class="mini" data-explain="${i}">Analizar</button>${a.train_ids?.length ? `<button class="mini" data-locate="${i}">Ver</button>` : ""}</span>
        <span class="d">${esc(KIND_LABELS[a.kind] || a.kind)} · ${esc(a.detail)}</span>
        <div class="analysis hidden" id="an-${i}"></div>
      </div>`).join("") : '<div class="empty">Sin situaciones anómalas.</div>';
  } else {
    box.innerHTML = state.notices.length ? state.notices.slice(0, 40).map((n) => `
      <div class="al"><span class="aic info">${ICON.info}</span>
        <span class="t">Cercanías ${esc(n.nucleo)} · ${esc(n.lines.join(", ") || "general")}</span><span></span>
        <span class="d" title="${esc(n.text)}">${esc(n.text)}</span></div>`).join("") : '<div class="empty">No hay avisos activos.</div>';
  }
}

function renderChart() {
  const svg = $("#chart-delay");
  const pts = state.history;
  const W = svg.clientWidth || 300, H = svg.clientHeight || 150, L = 26, B = 18, T = 8, R = 6;
  if (pts.length < 2) {
    svg.innerHTML = `<text x="${L}" y="${H / 2}">El histórico aparecerá tras varias ingestas.</text>`;
  } else {
    const ys = pts.map((p) => p.retraso_medio);
    const yMax = Math.max(5, Math.ceil(Math.max(...ys) / 5) * 5);
    const x = (i) => L + (i * (W - L - R)) / (pts.length - 1);
    const y = (v) => T + (H - T - B) * (1 - v / yMax);
    const line = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.retraso_medio).toFixed(1)}`).join("");
    const grid = [0, 0.5, 1].map((f) => `<line x1="${L}" x2="${W - R}" y1="${y(yMax * f)}" y2="${y(yMax * f)}" stroke="#1f2740"/><text x="2" y="${y(yMax * f) + 3}">${fmt(yMax * f)}</text>`).join("");
    const step = Math.max(1, Math.ceil(pts.length / Math.max(2, Math.floor((W - L) / 70))));
    const labels = pts.map((p, i) => (i % step === 0 ? `<text x="${x(i) - 12}" y="${H - 3}">${hhmm(p.t + "Z")}</text>` : "")).join("");
    svg.innerHTML = `<defs><linearGradient id="ga" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#8b6cf6" stop-opacity=".45"/><stop offset="1" stop-color="#8b6cf6" stop-opacity="0"/></linearGradient></defs>
      ${grid}<path d="${line}L${x(pts.length - 1)},${y(0)}L${x(0)},${y(0)}Z" fill="url(#ga)"/>
      <path d="${line}" stroke="#a78bfa" stroke-width="2" fill="none"/>
      <circle cx="${x(pts.length - 1)}" cy="${y(ys.at(-1))}" r="3.5" fill="#c4b5fd"/>${labels}`;
  }
  const cur = pts.at(-1)?.retraso_medio ?? state.status?.retraso_medio ?? 0;
  const ref = refPoint();
  const d = ref ? cur - ref.retraso_medio : 0;
  $("#chart-side").innerHTML = `<div class="big">${fmt(cur, 1)} min</div><div class="muted small">actual</div>
    ${ref ? `<div class="delta" style="color:${d <= 0 ? "var(--ok)" : "var(--grave)"}">${d <= 0 ? "↓" : "↑"} ${fmt(Math.abs(d), 1)} min</div><div class="muted small">vs. hace 1 h</div>` : ""}`;
}

function renderDonut(trains) {
  const groups = Object.entries(countBy(trains, "product")).sort((a, b) => b[1] - a[1]);
  const top = groups.slice(0, 5);
  if (groups.length > 5) top.push(["Otros", groups.slice(5).reduce((s, g) => s + g[1], 0)]);
  const topNames = new Set(top.map((g) => g[0]));
  const punct = (name) => {
    const set = trains.filter((t) => (name === "Otros" ? !topNames.has(t.product) : t.product === name));
    return set.length ? (100 * set.filter((t) => t.delay_min < 5).length) / set.length : 0;
  };
  const total = trains.length || 1;
  const r = 46, c = 2 * Math.PI * r;
  let acc = 0;
  const arcs = top.map(([, n], i) => {
    const len = (n / total) * c;
    const seg = `<circle r="${r}" cx="60" cy="60" fill="none" stroke="${SERIES[i]}" stroke-width="14" stroke-dasharray="${Math.max(len - 1.5, 0)} ${c}" stroke-dashoffset="${-acc}" transform="rotate(-90 60 60)"/>`;
    acc += len;
    return seg;
  }).join("");
  const global = trains.length ? (100 * trains.filter((t) => t.delay_min < 5).length) / trains.length : 0;
  $("#donut").innerHTML = `<circle r="${r}" cx="60" cy="60" fill="none" stroke="#1a2038" stroke-width="14"/>${arcs}
    <text x="60" y="60" text-anchor="middle" fill="#e8ebf5" font-size="17" font-weight="700" font-family="Inter">${fmt(global, 1)}%</text>
    <text x="60" y="76" text-anchor="middle" fill="#8a93ad" font-size="9" font-family="Inter">Global</text>`;
  $("#donut-legend").innerHTML = top.map(([name], i) => `<div><i style="background:${SERIES[i]}"></i>${esc(name)}<b>${fmt(punct(name), 1)}%</b></div>`).join("");
}

async function metrics() {
  const raw = await api("/metrics");
  const total = (name, filter = "") => [...raw.matchAll(new RegExp(`^${name}(\\{[^}]*\\})? ([0-9.e+-]+)$`, "gm"))]
    .filter((m) => !filter || (m[1] || "").includes(filter)).reduce((s, m) => s + parseFloat(m[2]), 0);
  const nLlm = total("ccf_llm_latency_seconds_count");
  const req = total("ccf_http_requests_total");
  return {
    req, nLlm, err5: total("ccf_http_requests_total", 'status="5'),
    lat: nLlm ? total("ccf_llm_latency_seconds_sum") / nLlm : null,
    tokens: total("ccf_llm_tokens_total"), blocks: total("ccf_guardrail_blocks_total"),
    tools: [...raw.matchAll(/^ccf_agent_tool_calls_total\{tool="([^"]+)"\} ([0-9.e+-]+)$/gm)].map((m) => [m[1], +m[2]]),
  };
}

async function renderSystemMini() {
  try {
    const m = await metrics();
    const rows = [
      ["Peticiones a la API", fmt(m.req)],
      ["Latencia media del modelo", m.lat === null ? "–" : `${fmt(m.lat, 1)} s`],
      ["Errores (5xx)", m.req ? `${fmt((100 * m.err5) / m.req, 1)} %` : "0 %"],
      ["Uso del modelo (tokens)", fmt(m.tokens)],
      ["Bloqueos de guardrails", fmt(m.blocks)],
    ];
    $("#sys-mini").innerHTML = rows.map(([k, v]) => `<div class="sc"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("");
  } catch (_) { $("#sys-mini").innerHTML = '<div class="empty">Métricas no disponibles.</div>'; }
}

function focusTrains(ids) {
  const pts = state.trains.filter((t) => ids.includes(t.id));
  if (!pts.length) return;
  if (state.view !== "monitor") showView("monitor");
  if (pts.length === 1) {
    map.flyTo({ center: [pts[0].longitude, pts[0].latitude], zoom: 9 });
    new maplibregl.Popup({ offset: 10 }).setLngLat([pts[0].longitude, pts[0].latitude]).setHTML(popupHTML(pts[0])).addTo(map);
  } else {
    const b = new maplibregl.LngLatBounds();
    pts.forEach((t) => b.extend([t.longitude, t.latitude]));
    map.fitBounds(b, { padding: 80, maxZoom: 9 });
  }
}

// ---------------------------------------------------------------- eventos
$("#search").addEventListener("input", (e) => { state.search = e.target.value; render(); });
document.querySelectorAll("[data-acc] > .f-head").forEach((h) => h.addEventListener("click", () => h.parentElement.classList.toggle("closed")));

document.addEventListener("click", (e) => {
  const el = (sel) => e.target.closest(sel);
  let t;
  if ((t = el("[data-star]"))) { e.stopPropagation(); const id = t.dataset.star; state.follow.has(id) ? state.follow.delete(id) : state.follow.add(id); localStorage.setItem("ccf-follow", JSON.stringify([...state.follow])); render(); return; }
  if ((t = el("[data-all]"))) { state.offProducts.clear(); render(); return; }
  if ((t = el("[data-product]"))) { flip(state.offProducts, t.dataset.product); render(); return; }
  if ((t = el("[data-level]"))) { flip(state.offLevels, t.dataset.level); render(); return; }
  if ((t = el("[data-ttype]"))) { flip(state.offTypes, t.dataset.ttype); render(); return; }
  if ((t = el("[data-corr]"))) { flip(state.offCorridors, t.dataset.corr); render(); return; }
  if ((t = el("#clear-filters"))) { [state.offProducts, state.offLevels, state.offTypes, state.offCorridors].forEach((s) => s.clear()); state.search = ""; $("#search").value = ""; render(); return; }
  if ((t = el("#new-chat"))) { newChat(); return; }
  if ((t = el("[data-ask]"))) { ask(t.dataset.ask); return; }
  if ((t = el(".ft[data-id]"))) { focusTrains([t.dataset.id]); return; }
  if ((t = el("[data-locate]"))) { focusTrains(state.anomalies[+t.dataset.locate].train_ids); return; }
  if ((t = el("[data-explain]"))) { explain(+t.dataset.explain, t); return; }
  if ((t = el("#detail-seg button"))) { state.detailTab = t.dataset.d; segOn(t); renderDetail(visible()); return; }
  if ((t = el("#alert-seg button"))) { state.alertTab = t.dataset.a; segOn(t); renderAlerts(); return; }
  if ((t = el(".nav button"))) { showView(t.dataset.view); return; }
  if ((t = el("#suggest button"))) { ask(t.textContent); }
});
const flip = (set, v) => (set.has(v) ? set.delete(v) : set.add(v));
const segOn = (b) => b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));

// "Analizar" lleva la incidencia a la pantalla del agente y escribe allí el análisis
async function explain(i) {
  const a = state.anomalies[i];
  if (!a || state.busy) return;
  showView("agent");
  addMsg("user", `Analiza esta incidencia: ${a.title}`);
  rememberQuestion(`Analizar: ${a.title}`);
  await runAgent("/anomalies/explain/stream", { index: i }, null);
}

// ---------------------------------------------------------------- agente
$("#chat-form").addEventListener("submit", (e) => { e.preventDefault(); ask($("#chat-input").value); });

async function ask(text) {
  const q = (text || "").trim();
  if (!q || state.busy) return;
  if (state.view !== "agent") showView("agent");
  $("#chat-input").value = "";
  addMsg("user", q);
  rememberQuestion(q);
  await runAgent("/chat/stream", { question: q, history: state.chat.slice(-6) }, q);
}

async function runAgent(path, body, q) {
  state.busy = true;
  const live = addMsg("bot typing", "");
  const res = await streamAgent(path, body, live.querySelector(".bubble"));
  live.remove();
  state.busy = false;
  if (!res) return;
  const tools = res.direct ? ["respuesta directa con datos, sin modelo", ...(res.tools_used || [])] : res.tools_used;
  // El chat muestra texto plano: quitamos las marcas de negrita de Markdown que a veces añade el modelo
  const plain = res.answer.replace(/\n*Fuentes: .*$/s, "").replace(/\*\*(.+?)\*\*/g, "$1").replace(/^#+\s*/gm, "");
  const msg = addMsg("bot", plain, res.sources, tools, res.elapsed);
  const bubble = msg.querySelector(".bubble");
  const charts = (res.graficos || []).slice(-3);
  if (res.serie?.puntos?.length > 1 || res.ubicaciones?.length || charts.length) msg.classList.add("wide");
  if (res.serie?.puntos?.length > 1) delayChart(bubble, res.serie);
  charts.forEach((g) => (g.tipo === "reparto" ? splitChart : barChart)(bubble, g));
  if (res.ubicaciones?.length) miniMap(bubble, res.ubicaciones);
  if (res.acciones?.length) nextSteps(msg, res.acciones);
  renderLastSources(res.sources || []);
  if (q) state.chat.push({ role: "user", content: q }, { role: "assistant", content: res.answer });
}

// Minimapa dentro de la respuesta del chat, con el tren (o los trenes) resaltado
function miniMap(bubble, trains) {
  const box = document.createElement("div");
  box.className = "minimap";
  bubble.insertBefore(box, bubble.querySelector(".tools") || null);
  // el bocadillo cambia de tamaño al añadir los botones: el mapa se reajusta solo
  new ResizeObserver(() => mm.resize()).observe(box);
  const mm = new maplibregl.Map({ container: box, style: baseStyle(), interactive: false, attributionControl: false,
    center: [trains.find((t) => t.principal !== false)?.lon ?? trains[0].lon, trains.find((t) => t.principal !== false)?.lat ?? trains[0].lat], zoom: 6.6 });
  // Los trenes principales se resaltan con un punto que late y su nombre; el resto, puntos pequeños
  const main = trains.filter((t) => t.principal !== false);
  [...trains].sort((a, b) => (a.principal === false ? -1 : 1) - (b.principal === false ? -1 : 1)).forEach((t) => {
    const el = document.createElement("div");
    const c = COLORS[level(t.retraso_min)];
    el.style.setProperty("--c", c);
    if (t.principal === false) {
      el.className = "mm-small";
      el.title = `${t.producto} ${t.codigo}: ${t.retraso_min < 5 ? "en hora" : "+" + t.retraso_min + " min"}`;
      new maplibregl.Marker({ element: el }).setLngLat([t.lon, t.lat]).addTo(mm);
    } else {
      el.className = "mm-pin";
      el.innerHTML = `<span class="mm-dot"></span><span class="mm-lbl">${esc(t.producto)} ${esc(t.codigo)}</span>`;
      new maplibregl.Marker({ element: el, anchor: "left", offset: [-9, 0] }).setLngLat([t.lon, t.lat]).addTo(mm);
    }
  });
  const focus = main.length ? main : trains;
  if (trains.length > 1) {
    const b = new maplibregl.LngLatBounds();
    trains.forEach((t) => b.extend([t.lon, t.lat]));
    mm.fitBounds(b, { padding: 40, maxZoom: 9, duration: 0 });
  }
  // Ciudades de referencia, para situarse
  CITIES.forEach(([name, lon, lat]) => {
    const el = document.createElement("div");
    el.className = "mm-city";
    el.textContent = name;
    new maplibregl.Marker({ element: el, anchor: "left", offset: [-3, 0] }).setLngLat([lon, lat]).addTo(mm);
  });
  // Al pulsar el minimapa se abre el mapa grande centrado en el tren
  box.title = "Ver en el mapa grande";
  box.addEventListener("click", () => {
    showView("monitor");
    map.flyTo({ center: [focus[0].lon, focus[0].lat], zoom: 9 });
  });
}

// Minigráfica de cómo ha cambiado el retraso de un tren
function delayChart(bubble, serie) {
  const pts = serie.puntos;
  const box = document.createElement("div");
  box.className = "mini-chart";
  bubble.insertBefore(box, bubble.querySelector(".tools") || null);
  const W = Math.max(260, box.clientWidth - 20), H = 120, L = 30, B = 18, T = 10, R = 10;
  const t0 = new Date(pts[0][0]).getTime(), t1 = new Date(pts.at(-1)[0]).getTime() || t0 + 1;
  const ys = pts.map((p) => p[1]);
  const yMax = Math.max(5, Math.ceil(Math.max(...ys) / 5) * 5);
  const x = (t) => L + ((new Date(t).getTime() - t0) / Math.max(1, t1 - t0)) * (W - L - R);
  const y = (v) => T + (H - T - B) * (1 - v / yMax);
  const line = pts.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
  const last = pts.at(-1), c = COLORS[level(last[1])];
  const grid = [0, yMax / 2, yMax].map((v) => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#1f2740"/><text x="2" y="${y(v) + 3}">${fmt(v)}</text>`).join("");
  const thr = state.threshold <= yMax ? `<line x1="${L}" x2="${W - R}" y1="${y(state.threshold)}" y2="${y(state.threshold)}" stroke="${COLORS.grave}" stroke-dasharray="4 4" opacity=".6"/>` : "";
  box.innerHTML = `<div class="mc-title">Retraso del ${esc(serie.producto)} ${esc(serie.codigo)} (min)</div>
    <svg class="chart" viewBox="0 0 ${W} ${H}">${grid}${thr}
      <path d="${line}" stroke="${c}" stroke-width="2.2" fill="none"/>
      <circle cx="${x(last[0])}" cy="${y(last[1])}" r="4" fill="${c}"/>
      <text x="${L}" y="${H - 3}">${hhmm(pts[0][0])}</text><text x="${W - R - 28}" y="${H - 3}">${hhmm(last[0])}</text></svg>`;
}

// Gráfico de barras horizontales (trenes con más retraso, comparación, trenes cercanos, puntualidad)
const BAR_COLORS = { ...COLORS, ref: "#6b7499" };
function barChart(bubble, g) {
  const box = document.createElement("div");
  box.className = "mini-chart";
  bubble.insertBefore(box, bubble.querySelector(".tools") || null);
  const max = g.maximo || Math.max(5, ...g.barras.map((b) => b.valor), g.umbral ? state.threshold : 0);
  const thr = g.umbral && state.threshold <= max
    ? `<span class="bc-thr" style="left:${(100 * state.threshold) / max}%" title="Umbral de retraso grave: ${state.threshold} min"></span>` : "";
  box.innerHTML = `<div class="mc-title">${esc(g.titulo)}</div>` + g.barras.map((b) => `
    <div class="bc-row">
      <span class="bc-lbl" title="${esc(b.etiqueta)}">${esc(b.etiqueta)}</span>
      <span class="bc-track">${thr}<span class="bc-bar" style="width:${Math.max(1.5, (100 * b.valor) / max)}%;background:${BAR_COLORS[b.nivel] || BAR_COLORS.ref}"></span></span>
      <span class="bc-val">${fmt(b.valor, b.valor % 1 ? 1 : 0)}${g.unidad === "%" ? " %" : " min"}</span>
    </div>`).join("");
}

// Barra de reparto: cuántos trenes van en hora, con retraso leve y con retraso grave
function splitChart(bubble, g) {
  const box = document.createElement("div");
  box.className = "mini-chart";
  bubble.insertBefore(box, bubble.querySelector(".tools") || null);
  const total = g.partes.reduce((s, p) => s + p.valor, 0) || 1;
  const parts = g.partes.filter((p) => p.valor > 0);
  box.innerHTML = `<div class="mc-title">${esc(g.titulo)}</div>
    <div class="sc-bar">${parts.map((p) => `<span style="flex:${p.valor};background:${COLORS[p.nivel]}" title="${esc(p.etiqueta)}: ${p.valor}"></span>`).join("")}</div>
    <div class="sc-legend">${g.partes.map((p) => `<span><i style="background:${COLORS[p.nivel]}"></i>${esc(p.etiqueta)}: <b>${fmt(p.valor)}</b> (${Math.round((100 * p.valor) / total)} %)</span>`).join("")}</div>`;
}

// Botones de «siguiente paso» bajo la respuesta
function nextSteps(msg, actions) {
  const row = document.createElement("div");
  row.className = "next-steps";
  actions.forEach((a) => {
    const b = document.createElement("button");
    b.textContent = a.texto;
    if (a.seguir && state.follow.has(a.seguir)) { b.textContent = "★ Siguiendo"; b.classList.add("on"); }
    b.addEventListener("click", () => {
      if (a.pregunta) ask(a.pregunta);
      else if (a.mapa) { showView("monitor"); map.flyTo({ center: a.mapa, zoom: 9 }); }
      else if (a.seguir) {
        flip(state.follow, a.seguir);
        localStorage.setItem("ccf-follow", JSON.stringify([...state.follow]));
        const on = state.follow.has(a.seguir);
        b.textContent = on ? "★ Siguiendo" : "★ Seguir";
        b.classList.toggle("on", on);
        render();
      }
    });
    row.appendChild(b);
  });
  msg.insertBefore(row, msg.querySelector(".ts"));
}

function rememberQuestion(q) {
  state.asked.unshift(q);
  $("#q-history").innerHTML = state.asked.slice(0, 8).map((x) => `<button data-ask="${esc(x.replace(/^Analizar: /, "¿Qué está pasando con: ") )}" title="Volver a preguntar">${esc(x)}</button>`).join("");
}
function renderLastSources(sources) {
  $("#last-sources").innerHTML = sources.length
    ? sources.map((s) => `<div class="src-i"><svg viewBox="0 0 24 24"><path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/></svg>${esc(s)}</div>`).join("")
    : '<div class="empty">La última respuesta no ha necesitado procedimientos.</div>';
}
function newChat() {
  state.chat = [];
  $("#chat-log").innerHTML = '<div class="msg bot"><div class="bubble">Nueva conversación. ¿Qué quieres consultar?</div></div>';
  $("#last-sources").innerHTML = '<div class="empty">Aparecerán cuando la IA cite un procedimiento.</div>';
}

// Lee la respuesta del agente según se genera (NDJSON) y va pintando pasos y texto en `box`.
async function streamAgent(path, body, box) {
  const t0 = performance.now();
  box.innerHTML = '<div class="steps"></div><div class="stream"></div><div class="elapsed"></div>';
  const steps = box.querySelector(".steps"), out = box.querySelector(".stream"), clock = box.querySelector(".elapsed");
  const timer = setInterval(() => { clock.textContent = `${Math.round((performance.now() - t0) / 1000)} s`; }, 500);
  const addStep = (text) => {
    steps.querySelectorAll(".step").forEach((s) => s.classList.add("done"));
    const d = document.createElement("div");
    d.className = "step";
    d.textContent = text;
    steps.appendChild(d);
  };
  addStep("Preparando datos y procedimientos");
  try {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      signal: AbortSignal.timeout(330000) });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "", final = null;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line) continue;
        const ev = JSON.parse(line);
        if (ev.type === "step") addStep(ev.text);
        else if (ev.type === "token") { out.textContent += ev.text; $("#chat-log").scrollTop = $("#chat-log").scrollHeight; }
        else if (ev.type === "reset") out.textContent = "";
        else if (ev.type === "error") throw new Error(ev.text);
        else if (ev.type === "done") final = ev;
      }
    }
    if (!final) throw new Error("respuesta incompleta");
    final.elapsed = Math.round((performance.now() - t0) / 1000);
    return final;
  } catch (err) {
    box.textContent = `No he podido responder: ${err.message}`;
    box.closest(".msg")?.classList.remove("typing");
    return { answer: `No he podido responder: ${err.message}`, sources: [], tools_used: [] };
  } finally {
    clearInterval(timer);
  }
}

function addMsg(cls, text, sources = [], tools = [], elapsed = null) {
  const wrap = document.createElement("div");
  wrap.className = "msg " + cls;
  const b = document.createElement("div");
  b.className = "bubble";
  b.textContent = text; // nunca se interpreta como HTML
  if (sources?.length) {
    const s = document.createElement("div");
    s.className = "sources";
    s.innerHTML = "<b>Fuentes consultadas:</b>" + sources.map((x) => `<span>${esc(x)}</span>`).join("");
    b.appendChild(s);
  }
  if (tools?.length || elapsed !== null) {
    const t = document.createElement("div");
    t.className = "tools";
    t.textContent = [tools?.length ? "Herramientas: " + tools.join(", ") : "", elapsed !== null ? `${elapsed} s` : ""].filter(Boolean).join(" · ");
    b.appendChild(t);
  }
  const ts = document.createElement("div");
  ts.className = "ts";
  ts.textContent = new Date().toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Madrid" });
  wrap.append(b, ts);
  $("#chat-log").appendChild(wrap);
  $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
  return wrap;
}

// ---------------------------------------------------------------- otras vistas
function showView(view) {
  state.view = view;
  document.querySelectorAll(".view").forEach((v) => v.classList.add("hidden"));
  $(`#view-${view}`).classList.remove("hidden");
  document.querySelectorAll(".nav button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  if (view === "monitor") map.resize();
  if (view === "rag") loadDocs();
  if (view === "system") { loadSystem(); loadAgents(); }
  if (view === "agent") loadAgentInfo();
  if (view === "monitor" || view === "analytics") render();
}

async function loadAgentInfo() {
  try {
    if (!state.cfg) state.cfg = await api("/ui-config");
    if (!state.docs) state.docs = await api("/procedures");
    const c = state.cfg;
    const sections = state.docs.reduce((s, d) => s + d.apartados.length, 0);
    const rows = [
      ["Modelo", c.modelo || "–"], ["Proveedor", c.proveedor || "–"],
      ["Respuestas directas", c.respuestas_directas ? "Activadas" : "Desactivadas"],
      ["Procedimientos indexados", `${fmt(state.docs.length)} documentos · ${fmt(sections)} apartados`],
      ["Datos de la red", state.status?.datos_de ? `${fmt(state.trains.length)} trenes · ${hhmm(state.status.datos_de)}` : "–"],
    ];
    $("#agent-info").innerHTML = rows.map(([k, v]) => `<div class="drow"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("");
  } catch (err) { $("#agent-info").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}

async function loadDocs() {
  try {
    const docs = await api("/procedures");
    $("#rag-docs").innerHTML = docs.map((d) => `<div class="card pad"><h3>${esc(d.titulo)}</h3><div class="muted small">${esc(d.documento)}</div>
      <ul>${d.apartados.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></div>`).join("");
  } catch (err) { toast(err.message); }
}
$("#rag-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("#rag-q").value.trim();
  if (q.length < 2) return;
  try {
    const hits = await api(`/procedures/search?q=${encodeURIComponent(q)}`);
    $("#rag-results").innerHTML = hits.length ? hits.map((h) => `<div class="card pad hit"><div class="src">${esc(h.fuente)} · similitud ${esc(h.puntuacion)}</div><div class="txt">${esc(h.texto)}</div></div>`).join("")
      : '<div class="empty">Sin resultados.</div>';
  } catch (err) { toast(err.message); }
});

async function loadSystem() {
  try {
    const [m, runs, cfg, st] = await Promise.all([metrics(), api("/ingest-runs"), api("/ui-config"), api("/status")]);
    const ghost = st.trenes_descartados || {};
    const cards = [["Peticiones a la API", fmt(m.req)], ["Llamadas al modelo", fmt(m.nLlm)],
      ["Latencia media del modelo", m.lat === null ? "–" : `${fmt(m.lat, 1)} s`], ["Tokens consumidos", fmt(m.tokens)],
      ["Bloqueos de guardrails", fmt(m.blocks)], ["Errores HTTP 5xx", fmt(m.err5)],
      // Trenes que la fuente sigue dando por activos pero no son creíbles: no se muestran en ninguna parte
      [`Trenes ocultos por datos dudosos (${fmt(ghost.retraso_inverosimil || 0)} con más de 3 h de retraso · ${fmt(ghost.sin_moverse || 0)} parados 30 min con retraso · ${fmt(ghost.retraso_congelado || 0)} con el mismo retraso de 1 h o más durante 1 h)`,
        fmt((ghost.retraso_inverosimil || 0) + (ghost.sin_moverse || 0) + (ghost.retraso_congelado || 0))],
      ["Trenes repetidos unificados (llegan por dos fuentes con el mismo número)", fmt(ghost.duplicados || 0)]];
    $("#sys-full").innerHTML = cards.map(([k, v]) => `<div class="card pad"><div class="muted small">${esc(k)}</div><div class="bigv">${esc(v)}</div></div>`).join("");
    $("#sys-runs").innerHTML = `<table><tr><th>Fuente</th><th>Inicio</th><th>Registros</th><th>Descartados</th><th>Resultado</th></tr>${runs.map((r) =>
      `<tr><td>${esc(r.source)}</td><td>${esc(new Date(r.started_at).toLocaleTimeString("es-ES"))}</td><td>${esc(r.items)}</td><td>${esc(r.discarded)}</td>
       <td style="color:${r.ok ? "var(--ok)" : "var(--grave)"}">${r.ok ? "OK" : esc(r.error)}</td></tr>`).join("")}</table>`;
    $("#grafana-link").href = cfg.grafana_url || "#";
    $("#grafana-link").parentElement.classList.toggle("hidden", !cfg.grafana_url);  // en la nube no hay Grafana
  } catch (err) { toast(err.message); }
}

async function loadAgents() {
  try {
    const m = await metrics();
    $("#tool-usage").innerHTML = m.tools.length ? `<table><tr><th>Herramienta</th><th>Usos</th></tr>${m.tools.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${fmt(v)}</td></tr>`).join("")}</table>`
      : '<div class="empty">Todavía no se ha usado ninguna herramienta.</div>';
  } catch (err) { toast(err.message); }
}

window.addEventListener("resize", () => { if (state.view === "analytics" || state.view === "monitor") render(); });
refreshLoop();
