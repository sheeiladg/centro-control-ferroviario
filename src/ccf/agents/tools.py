"""Herramientas que pueden usar los agentes.

Todas son de SOLO LECTURA (guardrail por diseño): consultan la base de datos
local o la base de conocimiento, pero no pueden modificar nada ni llamar a
servicios externos. Cada herramienta tiene un esquema JSON que el modelo ve
para saber cuándo y cómo usarla.
"""
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from statistics import mean, median

from ccf.agents.geo import CITIES, describe, distance_km
from ccf.analysis.anomalies import detect_all, robust_z
from ccf.data.storage import Storage
from ccf.rag.index import KnowledgeBase

STOPWORDS = {"estacion", "station", "tren", "trenes", "de", "del", "la", "el", "los", "las", "y", "a", "en",
             "origen", "destino", "con", "por", "para", "que", "hacia", "desde"}


def _words(text: str) -> list[str]:
    """Normaliza: minúsculas, sin acentos (València → valencia) y separando por signos (J.SOROLLA → j sorolla)."""
    import re
    import unicodedata
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", text)


# Prefijos de las líneas de Cercanías y Rodalies: C-1, R2, RT1, RG1...
LINE_PREFIXES = ("c", "r", "rt", "rg", "rl", "s")
LINE_FILLER = {"linea", "lineas", "corredor", "corredores", "cercanias", "rodalies", "ruta", "via"}


def line_code(words: list[str]) -> tuple[str | None, list[str]]:
    """Separa el código de línea de una pregunta ya normalizada: ["c","1","madrid"] → ("C1", ["madrid"])."""
    import re
    rest, code, i = [], None, 0
    while i < len(words):
        w = words[i]
        m = re.fullmatch(r"(c|r|rt|rg|rl|s)(\d{1,2}[a-z]?)", w)
        if code is None and m:
            code = w.upper()
        elif code is None and w in LINE_PREFIXES and i + 1 < len(words) and re.fullmatch(r"\d{1,2}[a-z]?", words[i + 1]):
            code = (w + words[i + 1]).upper()
            i += 1
        else:
            rest.append(w)
        i += 1
    return code, rest


# Avisos de accesibilidad (ascensores, escaleras, andenes sin acceso PMR): no afectan a la circulación
ACCESS_RE = re.compile(r"ascensor|escalera|mec[aá]nica|accesib|movilidad reducida|\bPMR\b|rampa|"
                       r"plataforma elevadora|salvaescaleras", re.I)
NUCLEO_RADIUS_KM = 70  # los Cercanías de un núcleo circulan a menos de esta distancia de su ciudad


def route(t) -> str:
    """«Origen → Destino» sin escribir «None» cuando falta alguno."""
    if t.origin and t.destination:
        return f"{t.origin} → {t.destination}"
    return f"hacia {t.destination}" if t.destination else (f"desde {t.origin}" if t.origin else "recorrido desconocido")


def city_coords(name: str) -> tuple[float, float] | None:
    """Coordenadas de una ciudad de referencia («valencia» → València)."""
    for city, lat, lon in CITIES:
        if _words(city)[0] == name or " ".join(_words(city)) == name:
            return lat, lon
    return None


def _compact(text: str | None) -> str:
    return "".join(_words(text or ""))


# Cómo llama la gente a cada tipo de servicio → textos con los que aparece en los datos
PRODUCT_ALIASES = {
    "ave": ("alta velocidad", "ave"), "alta": ("alta velocidad", "ave"), "cercanias": ("cercanias", "rodalies"),
    "rodalies": ("rodalies", "cercanias"), "alvia": ("alvia",), "avant": ("avant",), "avlo": ("avlo",),
    "euromed": ("euromed",), "iryo": ("iryo",), "ouigo": ("ouigo",), "intercity": ("intercity",),
    "md": ("media distancia",), "media": ("media distancia",), "regional": ("regional",),
}


def product_matches(product: str, wanted: str) -> bool:
    """¿El tipo de servicio del tren («Alta Velocidad») es el que se pide («AVE», «alta velocidad»)?"""
    have = " ".join(_words(product))
    words = _words(wanted)
    keys = PRODUCT_ALIASES.get(words[0], (" ".join(words),)) if words else ()
    return any(have.startswith(k) for k in keys)


def _schema(name: str, description: str, properties: dict | None = None, required: list | None = None) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}}


class NetworkTools:
    def __init__(self, storage: Storage, kb: KnowledgeBase, delay_threshold: int) -> None:
        self.storage, self.kb, self.threshold = storage, kb, delay_threshold
        self.located: list[dict] = []    # trenes para el minimapa del chat
        self.series: dict | None = None  # evolución del retraso de un tren (minigráfica del chat)
        self.suggested: list[dict] = []  # botones de «siguiente paso» bajo la respuesta
        self.charts: list[dict] = []     # gráficos de barras o de reparto para el chat
        self.cited: list[str] = []  # fuentes consultadas en la conversación actual
        self.preloaded: list[str] = []  # fuentes dadas a leer de antemano (solo cuentan si se usan)

    # ---- implementaciones -------------------------------------------------
    def resumen_red(self) -> dict:
        trains = self.storage.latest_trains()
        if not trains:
            return {"error": "No hay datos de la red todavía. Ejecuta la ingesta."}
        newest = max(t.observed_at for t in trains)
        by_product: dict[str, list[int]] = {}
        for t in trains:
            by_product.setdefault(t.product, []).append(t.delay_min)
        top = sorted(by_product.items(), key=lambda x: -len(x[1]))[:6]
        punct = {p: round(100 * sum(d < 5 for d in ds) / len(ds)) for p, ds in top}
        self.add_bars("Puntualidad por tipo de servicio (% de trenes en hora)",
                      [{"etiqueta": f"{p} ({len(ds)})", "valor": punct[p],
                        "nivel": "ok" if punct[p] >= 80 else "leve" if punct[p] >= 60 else "grave"} for p, ds in top],
                      unidad="%", maximo=100)
        return {
            "datos_de": newest.isoformat(),
            "trenes_en_circulacion": len(trains),
            "trenes_con_retraso_relevante": sum(t.delay_min >= self.threshold for t in trains),
            "retraso_medio_min": round(mean(t.delay_min for t in trains), 1),
            "por_producto": {p: {"trenes": len(d), "retraso_medio_min": round(mean(d), 1), "puntualidad_pct": punct[p]}
                             for p, d in top},
        }

    def trenes_mas_retrasados(self, n: int = 5, producto: str = "") -> dict:
        n = max(1, min(int(n or 5), 15))
        trains = sorted(self.storage.latest_trains(), key=lambda t: -t.delay_min)
        if producto:
            trains = [t for t in trains if product_matches(t.product, producto)]
        delayed = [t for t in trains if t.delay_min >= 5]
        top = delayed[:n]
        name = producto.strip()
        what = f"{name.upper() if name.lower() in ('ave', 'md') else name.title()} " if name else "trenes "
        self.train_bars(top, f"Los {len(top)} {what}con más retraso ahora (min)" if len(top) > 1
                        else f"El {what}con más retraso ahora (min)")
        self.locate(top, principal=set(), max_n=15) if len(top) > 1 else self.locate(top)
        return {"tipo": producto or "todos", "trenes_en_circulacion": len(trains),
                "trenes_con_retraso": len(delayed), "mas_retrasados": [
            {"codigo": t.train_code, "producto": t.product, "recorrido": route(t),
             "retraso_min": t.delay_min, "ubicacion": describe(t.latitude, t.longitude)} for t in top]}

    def listar_anomalias(self) -> dict:
        found = detect_all(self.storage.latest_trains(), self.threshold, self._service_alerts())
        return {"anomalias": [{"tipo": a.kind, "gravedad": a.severity, "titulo": a.title, "detalle": a.detail}
                              for a in found[:8]], "total": len(found)}

    def buscar_tren(self, texto: str) -> dict:
        """Búsqueda tolerante: ignora mayúsculas, acentos y palabras genéricas, y acepta
        coincidencias parciales ("Valencia Joaquín Sorolla" encuentra "VALÈNCIA J.SOROLLA")."""
        q_words = [w for w in _words(texto[:80]) if w not in STOPWORDS]
        if not q_words:
            return {"trenes": [], "total": 0, "nota": "Indica un número de tren, una ciudad o una estación."}
        scored = []
        for t in self.storage.latest_trains():
            if any(w == t.train_code.lstrip("0") or w == t.train_code for w in q_words):
                scored.append((10.0, t))
                continue
            fields = _words(" ".join(filter(None, [t.origin, t.destination, t.next_station, t.corridor, t.line])))
            score = sum(1 for w in q_words if any(f.startswith(w) or w.startswith(f) for f in fields if len(f) >= 3))
            if score:
                scored.append((score / len(q_words), t))
        best = max((s for s, _ in scored), default=0)
        hits = [t for s, t in sorted(scored, key=lambda x: (-x[0], -x[1].delay_min)) if s >= best * 0.5]
        self.locate(hits)
        return {"coincidencia": round(min(best, 10.0), 2), "trenes": [{"codigo": t.train_code, "producto": t.product, "origen": t.origin,
                            "destino": t.destination, "proxima_estacion": t.next_station,
                            "retraso_min": t.delay_min, "ubicacion": describe(t.latitude, t.longitude),
                            "coordenadas": [round(t.latitude, 3), round(t.longitude, 3)]} for t in hits[:10]],
                "total": len(hits)}

    def _service_alerts(self):
        return self.storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=30))

    def locate(self, trains: list, principal: set[str] | None = None, max_n: int = 3) -> None:
        """Guarda la posición de los trenes para el minimapa del chat. Los «principales» se resaltan.
        Con un solo tren principal, propone también los botones de siguiente paso."""
        if not 0 < len(trains) <= max_n:
            self.located = []
            return
        principal = principal if principal is not None else {t.id for t in trains}
        self.located = [{"id": t.id, "codigo": t.train_code, "producto": t.product, "lat": t.latitude,
                         "lon": t.longitude, "retraso_min": t.delay_min, "principal": t.id in principal}
                        for t in trains]
        main = [t for t in trains if t.id in principal]
        if len(main) == 1:
            self.suggested = train_actions(main[0])

    # ---- gráficos para el chat ------------------------------------------------
    def level(self, minutes: int) -> str:
        return "ok" if minutes < 5 else "leve" if minutes < self.threshold else "grave"

    def add_bars(self, titulo: str, barras: list[dict], unidad: str = "min", maximo: float | None = None,
                 umbral: bool = False) -> None:
        """Gráfico de barras horizontales. Cada barra: etiqueta, valor y nivel (ok, leve, grave o ref)."""
        self.charts = [c for c in self.charts if c["titulo"] != titulo]  # sin repetir el mismo gráfico
        if barras:
            self.charts.append({"tipo": "barras", "titulo": titulo, "unidad": unidad, "maximo": maximo,
                                "umbral": umbral, "barras": barras})

    def add_split(self, titulo: str, trains: list) -> None:
        """Barra de reparto: cuántos trenes van en hora, con retraso leve y con retraso grave."""
        counts = {k: sum(self.level(t.delay_min) == k for t in trains) for k in ("ok", "leve", "grave")}
        self.charts = [c for c in self.charts if c["titulo"] != titulo]
        if trains:
            names = {"ok": "En hora", "leve": f"Retraso leve (5–{self.threshold - 1} min)",
                     "grave": f"Retraso grave ({self.threshold}+ min)"}
            self.charts.append({"tipo": "reparto", "titulo": titulo, "partes": [
                {"etiqueta": names[k], "valor": v, "nivel": k} for k, v in counts.items()]})

    def train_bars(self, trains: list, titulo: str, extra=None) -> None:
        """Barras con el retraso de varios trenes; «extra(t)» añade texto a la etiqueta."""
        self.add_bars(titulo, [{"etiqueta": f"{t.product} {t.train_code}" + (extra(t) if extra else ""),
                                "valor": t.delay_min, "nivel": self.level(t.delay_min)} for t in trains], umbral=True)

    # ---- análisis de un tren y de una ciudad ---------------------------------
    def _find(self, codigo: str):
        code = "".join(ch for ch in str(codigo) if ch.isdigit()).lstrip("0")
        return next((t for t in self.storage.latest_trains() if t.train_code.lstrip("0") == code and code), None)

    def evolucion_tren(self, codigo: str) -> dict:
        t = self._find(codigo)
        if t is None:
            return {"error": f"No encuentro el tren {codigo} en circulación."}
        rows = self.storage.train_track(t.id, datetime.now(timezone.utc) - timedelta(hours=2))
        pts = [(r["observed_at"], r["delay_min"]) for r in rows]
        self.locate([t])
        if len(pts) < 2:
            return {"tren": f"{t.product} {t.train_code}", "retraso_actual_min": t.delay_min,
                    "nota": "Solo hay una observación de este tren: todavía no se puede ver su evolución."}
        first, last = pts[0], pts[-1]
        minutes = max(1, round((datetime.fromisoformat(last[0]) - datetime.fromisoformat(first[0])).total_seconds() / 60))
        change = last[1] - first[1]
        trend = "perdiendo tiempo" if change >= 3 else "recuperando tiempo" if change <= -3 else "estable"
        self.series = {"codigo": t.train_code, "producto": t.product, "puntos": pts[-60:]}
        return {"tren": f"{t.product} {t.train_code}", "recorrido": route(t),
                "minutos_observados": minutes, "retraso_inicial_min": first[1], "retraso_actual_min": last[1],
                "cambio_min": change, "maximo_min": max(d for _, d in pts), "tendencia": trend}

    def comparar_retraso(self, codigo: str) -> dict:
        t = self._find(codigo)
        if t is None:
            return {"error": f"No encuentro el tren {codigo} en circulación."}
        trains = self.storage.latest_trains()
        peers = [x.delay_min for x in trains if x.product == t.product and x.id != t.id]
        self.locate([t])
        out = {"tren": f"{t.product} {t.train_code}", "retraso_min": t.delay_min, "producto": t.product}
        if len(peers) >= 3:
            z = robust_z(t.delay_min, peers)
            out.update(trenes_mismo_tipo=len(peers), mediana_mismo_tipo_min=median(peers),
                       porcentaje_que_va_mejor=round(100 * sum(p < t.delay_min for p in peers) / len(peers)),
                       valoracion="habitual" if z < 1.5 else "algo peor de lo habitual" if z < 3.5 else "anómalo")
        corr = t.corridor or t.line
        same = [x.delay_min for x in trains if (x.corridor or x.line) == corr and x.id != t.id] if corr else []
        if len(same) >= 3:
            out.update(corredor=corr, trenes_corredor=len(same), mediana_corredor_min=median(same))
        bars = [{"etiqueta": f"Este tren ({t.product} {t.train_code})", "valor": t.delay_min, "nivel": self.level(t.delay_min)}]
        if "mediana_mismo_tipo_min" in out:
            bars.append({"etiqueta": f"Habitual en {t.product} (mediana de {len(peers)})",
                         "valor": out["mediana_mismo_tipo_min"], "nivel": "ref"})
        if "mediana_corredor_min" in out and len(same) != len(peers):
            bars.append({"etiqueta": f"Habitual en su corredor (mediana de {len(same)})",
                         "valor": out["mediana_corredor_min"], "nivel": "ref"})
        if len(bars) > 1:
            self.add_bars(f"Retraso del {t.product} {t.train_code} comparado (min)", bars, umbral=True)
        if t.delay_min >= 60:  # se explica por qué un retraso tan grande no se ha filtrado como dato dudoso
            out["por_que_se_muestra"] = (
                "Aunque su retraso no es normal, se sigue mostrando porque sus datos parecen fiables: "
                + (f"no pasa de {self.storage.max_delay_min / 60:g} h, " if self.storage.max_delay_min else "")
                + "no se ha quedado parado y su retraso no está congelado. Los trenes con datos dudosos se ocultan.")
        return out

    def comparar_trenes(self, codigo_a: str, codigo_b: str) -> dict:
        found = [(c, self._find(c)) for c in (codigo_a, codigo_b)]
        missing = [c for c, t in found if t is None]
        if missing:
            return {"error": f"No encuentro en circulación: {', '.join(missing)}."}
        a, b = found[0][1], found[1][1]
        trains = self.storage.latest_trains()

        def info(t):
            peers = [x.delay_min for x in trains if x.product == t.product and x.id != t.id]
            out = {"tren": f"{t.product} {t.train_code}", "recorrido": route(t),
                   "retraso_min": t.delay_min, "ubicacion": describe(t.latitude, t.longitude)}
            if len(peers) >= 3:
                z = robust_z(t.delay_min, peers)
                out.update(mediana_mismo_tipo_min=median(peers),
                           valoracion="habitual" if z < 1.5 else "algo peor de lo habitual" if z < 3.5 else "anómalo")
            return out

        ia, ib = info(a), info(b)
        bars = []
        for t, i in ((a, ia), (b, ib)):
            bars.append({"etiqueta": i["tren"], "valor": t.delay_min, "nivel": self.level(t.delay_min)})
            if "mediana_mismo_tipo_min" in i:
                bars.append({"etiqueta": f"Habitual en {t.product}", "valor": i["mediana_mismo_tipo_min"], "nivel": "ref"})
        self.add_bars(f"{ia['tren']} frente a {ib['tren']} (min)", bars, umbral=True)
        self.locate([a, b])
        self.suggested = []
        diff = a.delay_min - b.delay_min
        return {"tren_a": ia, "tren_b": ib, "diferencia_min": abs(diff),
                "mas_retrasado": ia["tren"] if diff > 0 else ib["tren"] if diff < 0 else "ninguno (mismo retraso)",
                "distancia_entre_ellos_km": round(distance_km(a.latitude, a.longitude, b.latitude, b.longitude))}

    def trenes_cercanos(self, codigo: str, radio_km: float = 30) -> dict:
        t = self._find(codigo)
        if t is None:
            return {"error": f"No encuentro el tren {codigo} en circulación."}
        near = sorted(((distance_km(t.latitude, t.longitude, x.latitude, x.longitude), x)
                       for x in self.storage.latest_trains() if x.id != t.id), key=lambda p: p[0])
        near = [(d, x) for d, x in near if d <= radio_km]
        delayed = [x for _, x in near if x.delay_min >= 5]
        self.locate([t] + [x for _, x in near[:14]], principal={t.id}, max_n=15)
        if near:
            self.train_bars([t] + [x for _, x in near[:7]], f"Retraso de los trenes a menos de {radio_km:g} km (min)",
                            extra=lambda x: " (este)" if x.id == t.id else
                            f" · {round(distance_km(t.latitude, t.longitude, x.latitude, x.longitude))} km")
        if not near:
            verdict = "no hay otros trenes cerca: no se puede saber si el retraso es de la zona"
        elif t.delay_min >= 5 and len(delayed) >= max(2, len(near) // 2):
            verdict = "la mayoría de trenes de la zona van con retraso: parece un retraso propagado (posible incidencia en la vía)"
        elif t.delay_min >= 5:
            verdict = "los trenes de alrededor van casi todos bien: parece un retraso aislado de este tren"
        else:
            verdict = "este tren va en hora"
        return {"tren": f"{t.product} {t.train_code}", "retraso_min": t.delay_min, "radio_km": radio_km,
                "trenes_cerca": len(near), "con_retraso": len(delayed),
                "retraso_medio_zona_min": round(mean(x.delay_min for _, x in near), 1) if near else None,
                "valoracion": verdict,
                "cercanos": [{"tren": f"{x.product} {x.train_code}", "distancia_km": round(d), "retraso_min": x.delay_min}
                             for d, x in near[:6]]}

    def city_data(self, ciudad: str) -> tuple[list, list]:
        """Trenes que salen, llegan o paran en una ciudad, y avisos de Cercanías de su núcleo."""
        q_words = [w for w in _words(ciudad[:60]) if w not in STOPWORDS and len(w) >= 3]
        if not q_words:
            return [], []
        hits = []
        for t in self.storage.latest_trains():
            fields = _words(" ".join(filter(None, [t.origin, t.destination, t.next_station])))
            if all(any(f.startswith(w) for f in fields) for w in q_words):
                hits.append(t)
        avisos = [a for a in self._service_alerts() if all(w in _words(a.nucleo) for w in q_words)]
        return hits, avisos

    def comparar_ciudades(self, ciudad_a: str, ciudad_b: str) -> dict:
        out = {}
        for key, city in (("ciudad_a", ciudad_a), ("ciudad_b", ciudad_b)):
            hits, avisos = self.city_data(city)
            if not hits and not avisos:
                return {"error": f"No hay trenes ni avisos relacionados con «{city}»."}
            self.add_split(f"{city.title()}: trenes según su retraso", hits)
            out[key] = {"ciudad": city.title(), "trenes": len(hits),
                        "en_hora_pct": round(100 * sum(t.delay_min < 5 for t in hits) / len(hits)) if hits else None,
                        "retraso_medio_min": round(mean(t.delay_min for t in hits), 1) if hits else None,
                        "avisos_cercanias": len(avisos)}
        a, b = out["ciudad_a"], out["ciudad_b"]
        if a["en_hora_pct"] is not None and b["en_hora_pct"] is not None and a["en_hora_pct"] != b["en_hora_pct"]:
            out["va_mejor"] = a["ciudad"] if a["en_hora_pct"] > b["en_hora_pct"] else b["ciudad"]
        self.located, self.suggested = [], []
        return out

    def estado_ciudad(self, ciudad: str) -> dict:
        if not [w for w in _words(ciudad[:60]) if w not in STOPWORDS and len(w) >= 3]:
            return {"error": "Indica una ciudad o estación."}
        hits, avisos = self.city_data(ciudad)
        if not hits and not avisos:
            return {"error": f"No hay trenes ni avisos relacionados con «{ciudad}»."}
        delayed = sorted((t for t in hits if t.delay_min >= 5), key=lambda t: -t.delay_min)
        self.locate(hits[:40], principal=set(), max_n=40)
        self.suggested = city_actions(ciudad)
        self.add_split(f"Trenes de {ciudad.title()} según su retraso", hits)
        return {"ciudad": ciudad, "trenes": len(hits), "con_retraso": len(delayed),
                "retraso_medio_min": round(mean(t.delay_min for t in hits), 1) if hits else None,
                "mas_retrasados": [{"tren": f"{t.product} {t.train_code}", "recorrido": route(t),
                                    "retraso_min": t.delay_min} for t in delayed[:4]],
                "avisos_cercanias": [a.text[:160] for a in avisos[:3]], "total_avisos": len(avisos)}

    def line_data(self, linea: str) -> tuple[str, list, list, str | None]:
        """Trenes y avisos de una línea de Cercanías (C-1, R2...) o de un corredor (Madrid-Sevilla).
        Devuelve (nombre, trenes, avisos, nota)."""
        code, rest = line_code(_words(linea[:80]))
        places = [w for w in rest if w not in STOPWORDS | LINE_FILLER and len(w) >= 3]
        trains = self.storage.latest_trains()
        note = None
        if code:
            key = code.lower()
            hits = [t for t in trains if key in (_compact(t.line), _compact(t.corridor))]
            avisos = [a for a in self._service_alerts() if key in {_compact(x) for x in a.lines}
                      and all(any(n.startswith(p) for n in _words(a.nucleo)) for p in places)]
            if places and hits:
                center = city_coords(places[0])
                if center:  # Cercanías del núcleo: cerca de su ciudad (en España hay varias C-1)
                    hits = [t for t in hits if distance_km(t.latitude, t.longitude, *center) <= NUCLEO_RADIUS_KM]
                else:
                    near = [t for t in hits if any(f.startswith(p) for p in places for f in
                                                   _words(" ".join(filter(None, [t.origin, t.destination, t.next_station]))))]
                    if near:
                        hits = near
                    else:
                        note = (f"No sé situar «{' '.join(places)}» en el mapa: se cuentan los {code} "
                                "de todas las ciudades.")
            name = code + (f" ({' '.join(places).title()})" if places else "")
            return name, hits, avisos, note
        if not places:
            return "", [], [], None
        hits = []
        for t in trains:
            corr = _words(t.corridor or "")
            ends = (_words(t.origin or ""), _words(t.destination or ""))
            if corr and all(any(f.startswith(p) for f in corr) for p in places):
                hits.append(t)
            elif len(places) >= 2 and any(
                    any(f.startswith(a) for f in ends[0]) and any(f.startswith(b) for f in ends[1])
                    for a, b in ((places[0], places[1]), (places[1], places[0]))):
                hits.append(t)  # sin corredor en los datos: trenes que van de una ciudad a la otra
        return "-".join(p.title() for p in places), hits, [], None

    def estado_linea(self, linea: str) -> dict:
        name, hits, avisos, note = self.line_data(linea)
        access = [a for a in avisos if ACCESS_RE.search(a.text)]
        avisos = [a for a in avisos if not ACCESS_RE.search(a.text)]
        if not name:
            return {"error": "Indica una línea (por ejemplo C-1 o R2) o un corredor (por ejemplo Madrid-Sevilla)."}
        if not hits and not avisos and not access:
            return {"error": f"Ahora mismo no hay trenes ni avisos de la línea «{linea}»."}
        delayed = sorted((t for t in hits if t.delay_min >= 5), key=lambda t: -t.delay_min)
        self.locate(hits[:40], principal=set(), max_n=40)
        self.suggested = line_actions(name, cercanias=bool(line_code(_words(name))[0]))
        self.add_split(f"Línea {name}: trenes según su retraso", hits)
        out = {"linea": name, "trenes": len(hits), "con_retraso": len(delayed),
               "en_hora_pct": round(100 * sum(t.delay_min < 5 for t in hits) / len(hits)) if hits else None,
               "retraso_medio_min": round(mean(t.delay_min for t in hits), 1) if hits else None,
               "mas_retrasados": [{"tren": f"{t.product} {t.train_code}", "recorrido": route(t),
                                   "retraso_min": t.delay_min} for t in delayed[:4]],
               "avisos_cercanias": [f"{a.nucleo}: {a.text[:160]}" for a in avisos[:3]], "total_avisos": len(avisos),
               "avisos_accesibilidad_omitidos": len(access),
               "fuente_datos": "RadarDeTrenes (Renfe y ADIF) y Renfe Data (CC BY 4.0)"}
        if note:
            out["nota"] = note
        return out

    def incidencias_activas(self, nucleo: str = "") -> dict:
        avisos = [a for a in self._service_alerts() if nucleo.lower() in a.nucleo.lower()]
        rows = self.storage.active_alerts(datetime.now(timezone.utc) - timedelta(hours=2))
        return {
            "avisos_cercanias": [{"nucleo": a.nucleo, "lineas": a.lines, "texto": a.text[:250]} for a in avisos[:8]],
            "incidencias_estaciones": [{"estacion": r["station_code"], "tipo": r["type"], "texto": r["text"]}
                                       for r in rows[:8]],
            "total": len(avisos) + len(rows),
            "fuente_datos": "Renfe Data (CC BY 4.0) y RadarDeTrenes",
        }

    def buscar_protocolo(self, consulta: str) -> dict:
        results = self.kb.search(consulta[:300], k=2)
        for chunk, _ in results:
            if chunk.citation not in self.cited:
                self.cited.append(chunk.citation)
        return {"resultados": [{"fuente": c.citation, "texto": c.text} for c, _ in results]
                or "No hay documentación sobre esto en la base de conocimiento."}

    # ---- registro ----------------------------------------------------------
    def registry(self) -> dict[str, tuple[dict, Callable]]:
        return {
            "resumen_red": (_schema("resumen_red", "Resumen del estado actual de la red: trenes, retrasos medios por producto."), self.resumen_red),
            "listar_anomalias": (_schema("listar_anomalias", "Situaciones anómalas detectadas ahora: retrasos anómalos y retrasos en cadena por corredor."), self.listar_anomalias),
            "buscar_tren": (_schema("buscar_tren", "Busca trenes en circulación por número de tren o por ciudad/estación de origen, destino o próxima parada. Basta con la ciudad (p. ej. 'Valencia'). Devuelve también dónde está cada tren (ubicación aproximada y próxima parada).",
                                    {"texto": {"type": "string", "description": "Número de tren, ciudad o estación"}}, ["texto"]), self.buscar_tren),
            "trenes_mas_retrasados": (_schema("trenes_mas_retrasados", "Lista de los N trenes con más retraso ahora mismo, con su recorrido y ubicación.",
                                              {"n": {"type": "integer", "description": "Cuántos trenes (por defecto 5)"},
                                               "producto": {"type": "string", "description": "Tipo de servicio, opcional: AVE, Alvia, Cercanías, Media Distancia..."}}),
                                              self.trenes_mas_retrasados),
            "comparar_ciudades": (_schema("comparar_ciudades", "Compara cómo van los trenes de dos ciudades: puntualidad, retraso medio y avisos.",
                                          {"ciudad_a": {"type": "string"}, "ciudad_b": {"type": "string"}},
                                          ["ciudad_a", "ciudad_b"]), self.comparar_ciudades),
            "comparar_trenes": (_schema("comparar_trenes", "Compara dos trenes concretos entre sí: retraso de cada uno, cuál va peor y si su retraso es normal para su tipo.",
                                        {"codigo_a": {"type": "string", "description": "Número del primer tren"},
                                         "codigo_b": {"type": "string", "description": "Número del segundo tren"}},
                                        ["codigo_a", "codigo_b"]), self.comparar_trenes),
            "incidencias_activas": (_schema("incidencias_activas", "Avisos e incidencias activos de Cercanías y estaciones. Opcionalmente filtra por núcleo (Madrid, Valencia...).",
                                            {"nucleo": {"type": "string", "description": "Núcleo de Cercanías, opcional"}}), self.incidencias_activas),
            "evolucion_tren": (_schema("evolucion_tren", "Cómo ha cambiado el retraso de un tren en las últimas 2 horas: si recupera o pierde tiempo.",
                                       {"codigo": {"type": "string", "description": "Número del tren"}}, ["codigo"]), self.evolucion_tren),
            "comparar_retraso": (_schema("comparar_retraso", "Compara el retraso de un tren con los de su mismo tipo y su corredor: dice si es normal o anómalo.",
                                         {"codigo": {"type": "string", "description": "Número del tren"}}, ["codigo"]), self.comparar_retraso),
            "trenes_cercanos": (_schema("trenes_cercanos", "Trenes a menos de 30 km de uno dado y si van con retraso: sirve para saber si un retraso es aislado o propagado.",
                                        {"codigo": {"type": "string", "description": "Número del tren"}}, ["codigo"]), self.trenes_cercanos),
            "estado_linea": (_schema("estado_linea", "Cómo va una línea de Cercanías/Rodalies (C-1, R2...; se puede añadir la ciudad: 'C-1 Madrid') o un corredor de larga distancia (Madrid-Sevilla): trenes, retraso medio, los más retrasados y avisos.",
                                     {"linea": {"type": "string", "description": "Línea o corredor, p. ej. 'C-1', 'C-4 Madrid', 'Madrid-Sevilla'"}}, ["linea"]), self.estado_linea),
            "estado_ciudad": (_schema("estado_ciudad", "Situación de una ciudad o estación: trenes que salen, llegan o paran allí, retrasos y avisos de Cercanías.",
                                      {"ciudad": {"type": "string", "description": "Ciudad o estación"}}, ["ciudad"]), self.estado_ciudad),
            "buscar_protocolo": (_schema("buscar_protocolo", "Busca en los manuales y protocolos de actuación. Úsala siempre que haya que recomendar qué hacer.",
                                         {"consulta": {"type": "string", "description": "Qué buscar"}}, ["consulta"]), self.buscar_protocolo),
        }


# ---- botones de «siguiente paso» del chat ------------------------------------
def train_actions(t) -> list[dict]:
    code = t.train_code
    acts = [{"texto": "★ Seguir", "seguir": t.id}, {"texto": "Ver en el mapa", "mapa": [t.longitude, t.latitude]},
            {"texto": "¿Recupera tiempo?", "pregunta": f"¿El tren {code} está recuperando o perdiendo tiempo?"},
            {"texto": "¿Es normal su retraso?", "pregunta": f"¿Es normal el retraso del tren {code}?"},
            {"texto": "Trenes cercanos", "pregunta": f"¿Qué trenes tiene cerca el tren {code}?"}]
    if t.delay_min >= 5:
        acts.append({"texto": "¿Qué dice el protocolo?",
                     "pregunta": f"¿Qué dice el protocolo para un tren con {t.delay_min} minutos de retraso?"})
    return acts


def line_actions(name: str, cercanias: bool) -> list[dict]:
    if cercanias:
        return [{"texto": "Avisos de la línea", "pregunta": f"¿Hay avisos o incidencias en la línea {name}? Explícame si afectan al servicio."}]
    return [{"texto": "¿Hay retrasos en cadena?", "pregunta": f"¿Hay retrasos en cadena en el corredor {name}? Explícame la causa si la hay."}]


def city_actions(city: str) -> list[dict]:
    return [{"texto": "Trenes con retraso", "pregunta": f"Trenes con retraso en {city}"},
            {"texto": "Todos los trenes", "pregunta": f"Trenes de {city}"},
            {"texto": "Avisos de la zona", "pregunta": f"¿Qué avisos de Cercanías hay en {city}? Explícame si afectan al servicio."}]
