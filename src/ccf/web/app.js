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
  offProducts: new Set(), offLevels: new Set(), offTypes: new Set(),
  search: "", detailTab: "resumen", alertTab: "anom", chat: [], view: "monitor", anHours: 12, anHistory: [],
  follow: new Set(JSON.parse(localStorage.getItem("ccf-follow") || "[]")),
};

// ---------------------------------------------------------------- utilidades
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "—").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n, d = 0) => Number(n).toLocaleString("es-ES", { minimumFractionDigits: d, maximumFractionDigits: d });
const hhmm = (d) => new Date(d).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Madrid" });
const level = (d) => (d < 5 ? "ok" : d < state.threshold ? "leve" : "grave");
const LEVEL_LABEL = { ok: "En hora", leve: "Con retraso", grave: "Retraso grave" };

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
const map = new maplibregl.Map({
  container: "map", center: [-3.6, 40.1], zoom: 5.35, attributionControl: false,
  // Mapa base propio, sin servicios externos ni claves: países de Natural Earth (dominio público)
  // y provincias de España, servidos por la propia API. Funciona también sin Internet.
  style: {
    version: 8,
    sources: {
      paises: { type: "geojson", data: "paises.geojson" },
      provincias: { type: "geojson", data: "provincias.geojson" },
      // Red ferroviaria: líneas de Natural Earth (dominio público), recortadas a España.
      red: { type: "geojson", data: "red.geojson" },
    },
    layers: [
      { id: "mar", type: "background", paint: { "background-color": "#060912" } },
      { id: "tierra", type: "fill", source: "paises", paint: { "fill-color": ["case", ["get", "es"], "#10152a", "#0c1020"] } },
      { id: "fronteras", type: "line", source: "paises", paint: { "line-color": "#2a3256", "line-width": 0.9 } },
      { id: "prov-fill", type: "fill", source: "provincias", paint: { "fill-color": "#121831", "fill-opacity": 0.6 } },
      { id: "prov-line", type: "line", source: "provincias", paint: { "line-color": "#232a4a", "line-width": 0.6 } },
      { id: "red-glow", type: "line", source: "red", layout: { "line-cap": "round", "line-join": "round" },
        filter: ["get", "principal"],
        paint: { "line-color": "#7c5cf4", "line-width": ["interpolate", ["linear"], ["zoom"], 5, 5, 10, 10], "line-blur": 4, "line-opacity": 0.5 } },
      { id: "red", type: "line", source: "red", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["case", ["get", "principal"], "#a48cff", "#4a4380"],
          "line-width": ["interpolate", ["linear"], ["zoom"], 5, ["case", ["get", "principal"], 1.6, 0.6], 10, ["case", ["get", "principal"], 3.2, 1.4]],
          "line-opacity": ["case", ["get", "principal"], 0.95, 0.35] } },
    ],
  },
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
// Botón para volver a ver toda la península
map.addControl({
  onAdd() {
    const box = document.createElement("div");
    box.className = "maplibregl-ctrl maplibregl-ctrl-group";
    box.innerHTML = '<button type="button" title="Ver toda la red" class="recenter"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><circle cx="12" cy="12" r="8"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/></svg></button>';
    box.querySelector("button").onclick = () => map.flyTo({ center: [-3.6, 40.1], zoom: 5.35 });
    return box;
  },
  onRemove() {},
}, "top-right");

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
  return `<div class="pp-t">${esc(t.product)} ${esc(t.train_code)}</div><div class="pp-r">${esc(t.origin)} → ${esc(t.destination)}</div>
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
}

const visible = () => {
  const q = state.search.trim().toLowerCase();
  return state.trains.filter((t) => !state.offProducts.has(t.product) && !state.offLevels.has(t.level) && !state.offTypes.has(t.type) &&
    (!q || [t.train_code, t.origin, t.destination, t.next_station, t.product, t.corridor, t.line].some((v) => (v || "").toLowerCase().includes(q))));
};

// ---------------------------------------------------------------- pintado
function render() {
  const trains = visible();
  map.getSource("trenes")?.setData({ type: "FeatureCollection",
    features: trains.map((t) => ({ type: "Feature", geometry: { type: "Point", coordinates: [t.longitude, t.latitude] }, properties: t })) });
  renderFilters(); renderKpis(trains); renderDetail(trains); renderFollow(trains);
  if (!state.explaining) renderAlerts();
  renderChart(); renderDonut(trains);
  if (state.view === "analytics") renderAnalytics();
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
}

function countBy(arr, key) { return arr.reduce((acc, x) => ((acc[x[key]] = (acc[x[key]] || 0) + 1), acc), {}); }

function renderKpis(trains) {
  const delayed = trains.filter((t) => t.delay_min >= 5).length;
  const punct = trains.length ? (100 * trains.filter((t) => t.delay_min < 5).length) / trains.length : 0;
  const h = state.history;
  const ref = h.find((x) => Date.now() - new Date(x.t + "Z") <= 3600e3) || h[0];
  $("#k-trains").textContent = fmt(trains.length);
  $("#k-trains-d").textContent = ref && ref.trenes ? signed(100 * (state.trains.length - ref.trenes) / ref.trenes, 1, "%") : "";
  $("#k-trains-d").className = "kpi-d green";
  $("#k-delayed").textContent = fmt(delayed);
  $("#k-delayed-d").textContent = trains.length ? `${fmt((100 * delayed) / trains.length, 1)}%` : "";
  $("#k-incid").textContent = fmt(state.anomalies.length + state.notices.length);
  $("#k-incid-d").textContent = state.anomalies.length ? `${state.anomalies.length} anomalías` : "";
  $("#k-punct").textContent = trains.length ? `${fmt(punct, 1)}%` : "–";
  const dp = ref ? punct - ref.pct_puntuales : null;
  $("#k-punct-d").textContent = dp === null ? "" : `${dp >= 0 ? "↑" : "↓"} ${fmt(Math.abs(dp), 1)} p.p.`;
  $("#k-punct-d").className = "kpi-d " + (dp !== null && dp < 0 ? "red" : "green");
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
    [`Con retraso (5–${state.threshold - 1} min)`, fmt(trains.filter((t) => t.level === "leve").length)],
    [`Grave (≥ ${state.threshold} min)`, fmt(trains.filter((t) => t.level === "grave").length), "red"],
    ["Afectados por alertas", fmt(trains.filter((t) => t.flag).length)],
  ];
  $("#detail-body").innerHTML = rows.map(([k, v, c]) => `<div class="drow"><span>${esc(k)}</span><b class="${c || ""}">${esc(v)}</b></div>`).join("");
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
      <span class="route">${esc(t.origin)} → ${esc(t.destination)}</span>
    </div>`).join("") : '<div class="empty">No hay trenes con estos filtros.</div>';
}

function renderAlerts() {
  const box = $("#alert-list");
  if (state.alertTab === "anom") {
    const when = state.status?.datos_de ? hhmm(state.status.datos_de) : "";
    box.innerHTML = state.anomalies.length ? state.anomalies.map((a, i) => {
      const delays = state.trains.filter((t) => a.train_ids?.includes(t.id)).map((t) => t.delay_min);
      const worst = delays.length ? Math.max(...delays) : null;
      return `
      <div class="al">
        <span class="aic ${esc(a.severity)}">${ICON.warn}</span>
        <span class="t">${esc(a.title)}</span>
        <span class="meta">${worst !== null ? `<span class="chip ${level(worst)}">+${esc(worst)} min</span>` : `<span class="chip info">${esc(KIND_LABELS[a.kind] || a.kind)}</span>`}<span class="when">${esc(when)}</span></span>
        <span class="d">${esc(KIND_LABELS[a.kind] || a.kind)} · ${esc(a.detail)}</span>
        <span class="act"><button class="mini" data-explain="${i}">Analizar con IA</button>${a.train_ids?.length ? `<button class="mini" data-locate="${i}">Ver en el mapa</button>` : ""}</span>
        <div class="analysis hidden" id="an-${i}"></div>
      </div>`;
    }).join("") : '<div class="empty">Sin situaciones anómalas.</div>';
  } else {
    box.innerHTML = state.notices.length ? state.notices.slice(0, 40).map((n) => `
      <div class="al"><span class="aic info">${ICON.info}</span>
        <span class="t">Cercanías ${esc(n.nucleo)} · ${esc(n.lines.join(", ") || "general")}</span>
        <span class="meta"><span class="chip info">Aviso</span></span>
        <span class="d" title="${esc(n.text)}">${esc(n.text)}</span></div>`).join("") : '<div class="empty">No hay avisos activos.</div>';
  }
}

// Gráfica de línea con rejilla, puntos y horas. La usan el panel principal y la vista Analítica.
function lineChart(svg, pts, key, { unit = "", min0 = true, color = "#a78bfa", id = "g" } = {}) {
  const W = svg.clientWidth || 300, H = svg.clientHeight || 150, L = 38, B = 20, T = 10, R = 14;
  if (pts.length < 2) { svg.innerHTML = `<text x="${L}" y="${H / 2}">El histórico aparecerá tras varias ingestas.</text>`; return; }
  const ys = pts.map((p) => p[key]);
  const hi = Math.max(...ys), lo = min0 ? 0 : Math.min(...ys);
  const span = Math.max(hi - lo, 1);
  const stepY = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find((s) => span / s <= 5) || 1000;
  const yMin = min0 ? 0 : Math.floor(lo / stepY) * stepY, yMax = Math.max(yMin + stepY, Math.ceil(hi / stepY) * stepY);
  const x = (i) => L + (i * (W - L - R)) / (pts.length - 1);
  const y = (v) => T + (H - T - B) * (1 - (v - yMin) / (yMax - yMin));
  const line = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[key]).toFixed(1)}`).join("");
  let grid = "";
  for (let v = yMin; v <= yMax + 1e-9; v += stepY) grid += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#1c2440"/><text x="${L - 6}" y="${y(v) + 3}" text-anchor="end">${fmt(v)}${unit}</text>`;
  const every = Math.max(1, Math.ceil(pts.length / Math.max(2, Math.floor((W - L - R) / 52))));
  const tick = (i) => i === pts.length - 1 || (i % every === 0 && pts.length - 1 - i >= every);
  const labels = pts.map((p, i) => (tick(i) ? `<text x="${x(i)}" y="${H - 4}" text-anchor="${i === pts.length - 1 ? "end" : "middle"}">${hhmm(p.t + "Z")}</text>` : "")).join("");
  const dots = pts.map((p, i) => (tick(i) ? `<circle cx="${x(i)}" cy="${y(p[key])}" r="3" fill="${color}" stroke="#0f1424" stroke-width="1.5"/>` : "")).join("");
  svg.innerHTML = `<defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".40"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
    ${grid}<path d="${line}L${x(pts.length - 1)},${y(yMin)}L${x(0)},${y(yMin)}Z" fill="url(#${id})"/>
    <path d="${line}" stroke="${color}" stroke-width="2.2" fill="none"/>${dots}${labels}`;
}

function renderChart() {
  const pts = state.history;
  lineChart($("#chart-delay"), pts, "retraso_medio", { id: "ga" });
  const cur = pts.at(-1)?.retraso_medio ?? state.status?.retraso_medio ?? 0;
  const ref = pts.find((p) => Date.now() - new Date(p.t + "Z") <= 3600e3) || pts[0];
  const d = ref ? cur - ref.retraso_medio : 0;
  $("#chart-side").innerHTML = `<div class="big">${fmt(cur, 1)} min</div><div class="muted small">actual</div>
    ${ref ? `<div class="delta" style="color:${d <= 0 ? "var(--ok)" : "var(--grave)"}">${d <= 0 ? "↓" : "↑"} ${fmt(Math.abs(d), 1)} min</div><div class="muted small">vs. hace 1 h</div>` : ""}`;
}

// ---------------------------------------------------------------- analítica
function bars(el, rows, unit = "", colorFn = () => "var(--violet)") {
  const max = Math.max(1, ...rows.map((r) => r[1]));
  el.innerHTML = rows.length ? rows.map(([k, v, extra]) => `<div class="bar"><span class="bk" title="${esc(k)}">${esc(k)}</span>
    <span class="bt"><i style="width:${(100 * v) / max}%;background:${colorFn(v)}"></i></span><b>${fmt(v, unit === " min" ? 1 : 0)}${unit}</b>${extra ? `<span class="muted small">${esc(extra)}</span>` : ""}</div>`).join("")
    : '<div class="empty">Sin datos todavía.</div>';
}

async function loadAnalytics() {
  try { state.anHistory = await api(`/history?hours=${state.anHours}`); } catch (err) { toast(err.message); }
  renderAnalytics();
}

function renderAnalytics() {
  const trains = state.trains, h = state.anHistory;
  const avg = (arr) => (arr.length ? arr.reduce((s, t) => s + t.delay_min, 0) / arr.length : 0);
  const groupAvg = (key, minN) => Object.entries(trains.reduce((acc, t) => { const k = t[key]; if (k) (acc[k] ||= []).push(t); return acc; }, {}))
    .filter(([, arr]) => arr.length >= minN).map(([k, arr]) => [k, avg(arr), `${arr.length} trenes`]).sort((a, b) => b[1] - a[1]);
  const corridors = groupAvg("corridor", 3);
  const punct = trains.length ? (100 * trains.filter((t) => t.delay_min < 5).length) / trains.length : 0;
  const firstP = h[0]?.pct_puntuales;
  const kpis = [
    ["Retraso medio actual", `${fmt(avg(trains), 1)} min`, ""],
    ["Puntualidad (< 5 min)", `${fmt(punct, 1)} %`, firstP !== undefined ? `${punct - firstP >= 0 ? "↑" : "↓"} ${fmt(Math.abs(punct - firstP), 1)} p.p. en ${state.anHours} h` : ""],
    [`Retraso grave (≥ ${state.threshold} min)`, fmt(trains.filter((t) => t.level === "grave").length), "trenes ahora"],
    ["Corredor más afectado", corridors[0]?.[0] || "–", corridors[0] ? `${fmt(corridors[0][1], 1)} min de media` : ""],
  ];
  $("#an-kpis").innerHTML = kpis.map(([k, v, d]) => `<div class="card pad"><div class="muted small">${esc(k)}</div><div class="bigv ellip" title="${esc(v)}">${esc(v)}</div><div class="muted small">${esc(d)}</div></div>`).join("");
  lineChart($("#an-punct"), h, "pct_puntuales", { unit: "%", min0: false, color: "#2fca72", id: "gp" });
  lineChart($("#an-trains"), h, "trenes", { min0: false, color: "#8b6cf6", id: "gt" });
  const sev = (v) => (v < 5 ? COLORS.ok : v < state.threshold ? COLORS.leve : COLORS.grave);
  bars($("#an-products"), groupAvg("product", 1).slice(0, 8), " min", sev);
  bars($("#an-corridors"), corridors.slice(0, 8), " min", sev);
  const buckets = [["0–4 min", 0, 5], ["5–9 min", 5, 10], ["10–14 min", 10, 15], ["15–29 min", 15, 30], ["30–59 min", 30, 60], ["60 min o más", 60, 1e9]];
  bars($("#an-hist"), buckets.map(([k, a, b]) => [k, trains.filter((t) => t.delay_min >= a && t.delay_min < b).length]), "",
    (v) => "var(--violet)");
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

function focusTrains(ids) {
  const pts = state.trains.filter((t) => ids.includes(t.id));
  if (!pts.length) return;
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
  if ((t = el(".ft[data-id]"))) { focusTrains([t.dataset.id]); return; }
  if ((t = el("[data-locate]"))) { focusTrains(state.anomalies[+t.dataset.locate].train_ids); return; }
  if ((t = el("[data-explain]"))) { explain(+t.dataset.explain, t); return; }
  if ((t = el("#detail-seg button"))) { state.detailTab = t.dataset.d; segOn(t); renderDetail(visible()); return; }
  if ((t = el("#alert-seg button"))) { state.alertTab = t.dataset.a; segOn(t); renderAlerts(); return; }
  if ((t = el(".nav button"))) { showView(t.dataset.view, t); return; }
  if ((t = el("#an-range button"))) { state.anHours = +t.dataset.h; segOn(t); loadAnalytics(); return; }
  if ((t = el("#suggest button"))) { $("#chat-input").value = t.textContent; $("#chat-form").requestSubmit(); }
});
const flip = (set, v) => (set.has(v) ? set.delete(v) : set.add(v));
const segOn = (b) => b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));

async function explain(i, btn) {
  const box = $(`#an-${i}`);
  btn.disabled = true; btn.textContent = "Analizando...";
  box.classList.remove("hidden");
  state.explaining = true;  // no repintar la lista mientras se escribe el análisis
  const res = await streamAgent("/anomalies/explain/stream", { index: i }, box);
  box.textContent = res.answer + (res.elapsed ? `  (${res.elapsed} s)` : "");
  state.explaining = false;
  btn.disabled = false; btn.textContent = "Analizar";
}

// ---------------------------------------------------------------- agente
$("#chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#chat-input");
  const q = input.value.trim();
  if (!q) return;
  input.value = "";
  $("#suggest").classList.add("hidden");
  addMsg("user", q);
  const live = addMsg("bot typing", "");
  const res = await streamAgent("/chat/stream", { question: q, history: state.chat.slice(-6) }, live.querySelector(".bubble"));
  live.remove();
  if (res) {
    addMsg("bot", res.answer.replace(/\n*Fuentes: .*$/s, ""), res.sources, res.tools_used, res.elapsed);
    state.chat.push({ role: "user", content: q }, { role: "assistant", content: res.answer });
  }
});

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

// Convierte la respuesta del agente en HTML sencillo: listas, negritas y estados coloreados.
// Primero se escapa todo el texto, así que el modelo nunca puede inyectar HTML.
function rich(text) {
  const inline = (s) => esc(s)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\((en hora|puntual)\)/gi, '<span class="st ok">($1)</span>')
    .replace(/\(\+?(\d+) ?min(?:utos)?( de retraso)?\)/gi, (m, n) => `<span class="st ${level(+n)}">(+${n} min)</span>`)
    .replace(/-&gt;/g, "→");
  const out = [];
  let list = null;
  for (const raw of String(text || "").split("\n")) {
    const line = raw.trim();
    const item = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (item) { if (!list) { list = []; out.push(list); } list.push(inline(item[1])); continue; }
    list = null;
    if (line) out.push(`<p>${inline(line)}</p>`);
  }
  return out.map((x) => (Array.isArray(x) ? `<ul>${x.map((li) => `<li>${li}</li>`).join("")}</ul>` : x)).join("");
}

function addMsg(cls, text, sources = [], tools = [], elapsed = null) {
  const wrap = document.createElement("div");
  wrap.className = "msg " + cls;
  const b = document.createElement("div");
  b.className = "bubble";
  if (cls === "bot") { b.classList.add("rich"); b.innerHTML = rich(text); } else b.textContent = text;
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
  if (cls.startsWith("bot")) {
    const av = document.createElement("div");
    av.className = "avatar";
    av.innerHTML = '<svg viewBox="0 0 24 24"><rect x="4" y="8" width="16" height="11" rx="3"/><path d="M12 4v4M9 13h.01M15 13h.01"/></svg>';
    const col = document.createElement("div");
    col.className = "col";
    col.append(b, ts);
    wrap.append(av, col);
  } else wrap.append(b, ts);
  $("#chat-log").appendChild(wrap);
  $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
  return wrap;
}

// ---------------------------------------------------------------- otras vistas
async function showView(view, btn) {
  document.querySelectorAll(".view").forEach((v) => v.classList.add("hidden"));
  $(`#view-${view === "monitor" ? "monitor" : view}`).classList.remove("hidden");
  document.querySelectorAll(".nav button").forEach((b) => b.classList.toggle("on", b === btn));
  state.view = view;
  if (view === "analytics") loadAnalytics();
  if (view === "monitor") map.resize();
  if (view === "rag") loadDocs();
  if (view === "system") loadSystem();
  if (view === "agents") loadAgents();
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
    const [m, runs, cfg] = await Promise.all([metrics(), api("/ingest-runs"), api("/ui-config")]);
    const cards = [["Peticiones a la API", fmt(m.req)], ["Llamadas al modelo", fmt(m.nLlm)],
      ["Latencia media del modelo", m.lat === null ? "–" : `${fmt(m.lat, 1)} s`], ["Tokens consumidos", fmt(m.tokens)],
      ["Bloqueos de guardrails", fmt(m.blocks)], ["Errores HTTP 5xx", fmt(m.err5)]];
    $("#sys-full").innerHTML = cards.map(([k, v]) => `<div class="card pad"><div class="muted small">${esc(k)}</div><div class="bigv">${esc(v)}</div></div>`).join("");
    $("#sys-runs").innerHTML = `<table><tr><th>Fuente</th><th>Inicio</th><th>Registros</th><th>Descartados</th><th>Resultado</th></tr>${runs.map((r) =>
      `<tr><td>${esc(r.source)}</td><td>${esc(new Date(r.started_at).toLocaleTimeString("es-ES"))}</td><td>${esc(r.items)}</td><td>${esc(r.discarded)}</td>
       <td style="color:${r.ok ? "var(--ok)" : "var(--grave)"}">${r.ok ? "OK" : esc(r.error)}</td></tr>`).join("")}</table>`;
    $("#grafana-link").href = cfg.grafana_url;
  } catch (err) { toast(err.message); }
}

async function loadAgents() {
  try {
    const m = await metrics();
    $("#tool-usage").innerHTML = m.tools.length ? `<table><tr><th>Herramienta</th><th>Usos</th></tr>${m.tools.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${fmt(v)}</td></tr>`).join("")}</table>`
      : '<div class="empty">Todavía no se ha usado ninguna herramienta.</div>';
  } catch (err) { toast(err.message); }
}

refreshLoop();
