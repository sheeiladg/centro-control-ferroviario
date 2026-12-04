"""API del centro de control (FastAPI).

Separa la lógica (datos, agentes) de la interfaz: el panel web solo habla
con esta API. Además expone /metrics para Prometheus.

Arranque:  uvicorn ccf.api.main:app --reload
"""
import logging
import time
from datetime import datetime, timedelta, timezone
from statistics import mean

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from ccf import metrics
from ccf.agents.agent import alert_analyst, explain_anomaly, network_assistant
from ccf.agents.tools import NetworkTools
from ccf.analysis.anomalies import detect_all
from ccf.config import get_settings
from ccf.data.storage import Storage
from ccf.llm import OpenAICompatibleLLM
from ccf.rag.index import KnowledgeBase

log = logging.getLogger("ccf.api")
app = FastAPI(title="Centro de control ferroviario", version="0.1.0")


# ---- dependencias (se crean una vez y se pueden sustituir en las pruebas) ----
class Services:
    def __init__(self, storage: Storage, kb: KnowledgeBase, llm) -> None:
        s = get_settings()
        self.storage, self.kb, self.llm, self.threshold = storage, kb, llm, s.delay_alert_min

    def tools(self) -> NetworkTools:
        return NetworkTools(self.storage, self.kb, self.threshold)


_services: Services | None = None


def get_services() -> Services:
    global _services
    if _services is None:
        s = get_settings()
        llm = OpenAICompatibleLLM()
        try:
            kb = KnowledgeBase.load(s.index_path, llm)
        except FileNotFoundError:
            log.warning("No hay índice RAG en %s: uso búsqueda por palabras clave. Ejecuta python -m ccf.rag.index", s.index_path)
            kb = KnowledgeBase.build(s.docs_dir)
        _services = Services(Storage(s.db_path), kb, llm)
    return _services


# ---- métricas HTTP --------------------------------------------------------
@app.middleware("http")
async def track_requests(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        metrics.HTTP_REQUESTS.labels("error", "500").inc()
        raise
    route = request.scope.get("route")
    path = route.path if route else "otros"
    metrics.HTTP_REQUESTS.labels(path, str(response.status_code)).inc()
    metrics.HTTP_LATENCY.labels(path).observe(time.perf_counter() - start)
    return response


# ---- esquemas -------------------------------------------------------------
class ChatTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    history: list[ChatTurn] = []


class ExplainRequest(BaseModel):
    index: int = Field(ge=0)


# ---- endpoints ------------------------------------------------------------
@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/status")
def status(svc: Services = Depends(get_services)):
    trains = svc.storage.latest_trains()
    now = datetime.now(timezone.utc)
    alerts = svc.storage.active_service_alerts(now - timedelta(minutes=30))
    anomalies = detect_all(trains, svc.threshold, alerts)
    newest = max((t.observed_at for t in trains), default=None)
    delayed = sum(t.delay_min >= svc.threshold for t in trains)
    # Actualizamos las métricas del dato de la red
    metrics.TRAINS_ACTIVE.set(len(trains))
    metrics.TRAINS_DELAYED.set(delayed)
    metrics.DELAY_AVG.set(mean(t.delay_min for t in trains) if trains else 0)
    for kind in ("retraso_anomalo", "propagacion_corredor", "incidencia_multiservicio"):
        metrics.ANOMALIES_ACTIVE.labels(kind).set(sum(a.kind == kind for a in anomalies))
    if newest:
        metrics.DATA_AGE.set((now - newest).total_seconds())
    return {
        "datos_de": newest.isoformat() if newest else None,
        "trenes": len(trains),
        "retrasados": delayed,
        "retraso_medio": round(mean(t.delay_min for t in trains), 1) if trains else 0,
        "umbral_min": svc.threshold,
        "avisos_activos": len(alerts),
        "anomalias": len(anomalies),
    }


@app.get("/trains")
def trains(svc: Services = Depends(get_services)):
    return [t.model_dump(mode="json") for t in svc.storage.latest_trains()]


@app.get("/anomalies")
def anomalies(svc: Services = Depends(get_services)):
    alerts = svc.storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=30))
    return [a.__dict__ for a in detect_all(svc.storage.latest_trains(), svc.threshold, alerts)]


@app.get("/alerts")
def alerts(svc: Services = Depends(get_services)):
    return [a.model_dump(mode="json") for a in
            svc.storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=30))]


@app.get("/ingest-runs")
def ingest_runs(svc: Services = Depends(get_services)):
    return [dict(r) for r in svc.storage.last_runs(30)]


@app.post("/chat")
def chat(req: ChatRequest, svc: Services = Depends(get_services)):
    try:
        res = network_assistant(svc.llm, svc.tools()).run(req.question, [t.model_dump() for t in req.history])
    except Exception as exc:
        log.exception("Error en el chat")
        raise HTTPException(503, f"El modelo de IA no está disponible: {exc}") from exc
    return res.__dict__


@app.post("/anomalies/explain")
def explain(req: ExplainRequest, svc: Services = Depends(get_services)):
    alerts_ = svc.storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=30))
    found = detect_all(svc.storage.latest_trains(), svc.threshold, alerts_)
    if req.index >= len(found):
        raise HTTPException(404, "Esa anomalía ya no está activa.")
    try:
        res = explain_anomaly(alert_analyst(svc.llm, svc.tools()), found[req.index])
    except Exception as exc:
        log.exception("Error explicando anomalía")
        raise HTTPException(503, f"El modelo de IA no está disponible: {exc}") from exc
    return res.__dict__


@app.get("/metrics")
def prometheus_metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
