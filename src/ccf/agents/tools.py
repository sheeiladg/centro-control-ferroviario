"""Herramientas que pueden usar los agentes.

Todas son de SOLO LECTURA (guardrail por diseño): consultan la base de datos
local o la base de conocimiento, pero no pueden modificar nada ni llamar a
servicios externos. Cada herramienta tiene un esquema JSON que el modelo ve
para saber cuándo y cómo usarla.
"""
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from statistics import mean

from ccf.analysis.anomalies import detect_all
from ccf.data.storage import Storage
from ccf.rag.index import KnowledgeBase


def _schema(name: str, description: str, properties: dict | None = None, required: list | None = None) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}}


class NetworkTools:
    def __init__(self, storage: Storage, kb: KnowledgeBase, delay_threshold: int) -> None:
        self.storage, self.kb, self.threshold = storage, kb, delay_threshold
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
                             for p, d in sorted(by_product.items(), key=lambda x: -len(x[1]))[:10]},
        }

    def listar_anomalias(self) -> dict:
        found = detect_all(self.storage.latest_trains(), self.threshold, self._service_alerts())
        return {"anomalias": [{"tipo": a.kind, "gravedad": a.severity, "titulo": a.title, "detalle": a.detail}
                              for a in found[:15]], "total": len(found)}

    def buscar_tren(self, texto: str) -> dict:
        q = texto.lower().strip()[:50]
        hits = [t for t in self.storage.latest_trains()
                if q in t.train_code.lower() or q in (t.origin or "").lower() or q in (t.destination or "").lower()]
        return {"trenes": [{"codigo": t.train_code, "producto": t.product, "origen": t.origin,
                            "destino": t.destination, "proxima_estacion": t.next_station,
                            "retraso_min": t.delay_min, "dato_de": t.observed_at.isoformat()} for t in hits[:10]],
                "total": len(hits)}

    def _service_alerts(self):
        return self.storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=30))

    def incidencias_activas(self, nucleo: str = "") -> dict:
        avisos = [a for a in self._service_alerts() if nucleo.lower() in a.nucleo.lower()]
        rows = self.storage.active_alerts(datetime.now(timezone.utc) - timedelta(hours=2))
        return {
            "avisos_cercanias": [{"nucleo": a.nucleo, "lineas": a.lines, "texto": a.text[:500],
                                  "desde": a.start.isoformat() if a.start else None} for a in avisos[:15]],
            "incidencias_estaciones": [{"estacion": r["station_code"], "tipo": r["type"], "texto": r["text"]}
                                       for r in rows[:15]],
            "total": len(avisos) + len(rows),
            "fuente_datos": "Renfe Data (CC BY 4.0) y RadarDeTrenes",
        }

    def buscar_protocolo(self, consulta: str) -> dict:
        results = self.kb.search(consulta[:300], k=3)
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
            "buscar_tren": (_schema("buscar_tren", "Busca trenes por número de tren, origen o destino.",
                                    {"texto": {"type": "string", "description": "Número de tren o nombre de ciudad"}}, ["texto"]), self.buscar_tren),
            "incidencias_activas": (_schema("incidencias_activas", "Avisos e incidencias activos de Cercanías y estaciones. Opcionalmente filtra por núcleo (Madrid, Valencia...).",
                                            {"nucleo": {"type": "string", "description": "Núcleo de Cercanías, opcional"}}), self.incidencias_activas),
            "buscar_protocolo": (_schema("buscar_protocolo", "Busca en los manuales y protocolos de actuación. Úsala siempre que haya que recomendar qué hacer.",
                                         {"consulta": {"type": "string", "description": "Qué buscar"}}, ["consulta"]), self.buscar_protocolo),
        }
