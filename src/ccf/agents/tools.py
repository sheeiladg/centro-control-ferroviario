"""Herramientas que pueden usar los agentes.

Todas son de SOLO LECTURA (guardrail por diseño): consultan la base de datos
local o la base de conocimiento, pero no pueden modificar nada ni llamar a
servicios externos. Cada herramienta tiene un esquema JSON que el modelo ve
para saber cuándo y cómo usarla.
"""
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from statistics import mean

from ccf.agents.geo import describe
from ccf.analysis.anomalies import detect_all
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


def _schema(name: str, description: str, properties: dict | None = None, required: list | None = None) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}}


class NetworkTools:
    def __init__(self, storage: Storage, kb: KnowledgeBase, delay_threshold: int) -> None:
        self.storage, self.kb, self.threshold = storage, kb, delay_threshold
        self.located: list[dict] = []  # trenes localizados en la última búsqueda (para el minimapa del chat)
        self.cited: list[str] = []  # fuentes consultadas en la conversación actual

    # ---- implementaciones -------------------------------------------------
    def resumen_red(self) -> dict:
        trains = self.storage.latest_trains()
        if not trains:
            return {"error": "No hay datos de la red todavía. Ejecuta la ingesta."}
        newest = max(t.observed_at for t in trains)
        by_product: dict[str, list[int]] = {}
        for t in trains:
            by_product.setdefault(t.product, []).append(t.delay_min)
        return {
            "datos_de": newest.isoformat(),
            "trenes_en_circulacion": len(trains),
            "trenes_con_retraso_relevante": sum(t.delay_min >= self.threshold for t in trains),
            "retraso_medio_min": round(mean(t.delay_min for t in trains), 1),
            "por_producto": {p: {"trenes": len(d), "retraso_medio_min": round(mean(d), 1)}
                             for p, d in sorted(by_product.items(), key=lambda x: -len(x[1]))[:6]},
        }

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
        return {"trenes": [{"codigo": t.train_code, "producto": t.product, "origen": t.origin,
                            "destino": t.destination, "proxima_estacion": t.next_station,
                            "retraso_min": t.delay_min, "ubicacion": describe(t.latitude, t.longitude),
                            "coordenadas": [round(t.latitude, 3), round(t.longitude, 3)]} for t in hits[:10]],
                "total": len(hits)}

    def _service_alerts(self):
        return self.storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=30))

    def locate(self, trains: list) -> None:
        """Guarda la posición de 1 a 3 trenes para que el chat muestre un minimapa."""
        self.located = [{"codigo": t.train_code, "producto": t.product, "lat": t.latitude, "lon": t.longitude,
                         "retraso_min": t.delay_min} for t in trains[:3]] if 0 < len(trains) <= 3 else []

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
            "incidencias_activas": (_schema("incidencias_activas", "Avisos e incidencias activos de Cercanías y estaciones. Opcionalmente filtra por núcleo (Madrid, Valencia...).",
                                            {"nucleo": {"type": "string", "description": "Núcleo de Cercanías, opcional"}}), self.incidencias_activas),
            "buscar_protocolo": (_schema("buscar_protocolo", "Busca en los manuales y protocolos de actuación. Úsala siempre que haya que recomendar qué hacer.",
                                         {"consulta": {"type": "string", "description": "Qué buscar"}}, ["consulta"]), self.buscar_protocolo),
        }
