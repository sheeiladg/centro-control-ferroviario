"""API del centro de control (FastAPI). También sirve el panel web (carpeta web/).

Separa la lógica (datos, agentes) de la interfaz: el panel web solo habla
con esta API. Además expone /metrics para Prometheus.

Arranque:  uvicorn ccf.api.main:app --reload
"""
import json
import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from ccf import metrics
from ccf.agents.agent import (
    ASSISTANT_PROMPT,
    Agent,
    alert_analyst,
    anomaly_question,
    explain_anomaly,
    fast_result,
    network_assistant,
    network_context,
)
from ccf.agents.tools import NetworkTools
from ccf.analysis.anomalies import detect_all
from ccf.config import get_settings
from ccf.data.storage import Storage
from ccf.llm import OpenAICompatibleLLM
from ccf.rag.index import KnowledgeBase

log = logging.getLogger("ccf.api")
LLM_STATE = {"listo": False, "ultimo_error": None}


def llm_error_text(exc: Exception) -> str:
    """Mensaje comprensible para el panel según el tipo de fallo del modelo."""
    name = exc.__class__.__name__
    if name == "APITimeoutError":
        return (f"El modelo ha tardado más de {get_settings().llm_timeout_s:.0f} s en contestar. "
                "Si acabas de arrancar, Ollama aún está cargando el modelo: espera un minuto y repite la pregunta.")
    if name == "APIConnectionError":
        return "No se puede conectar con el modelo. Si usas Ollama, comprueba que está abierto (icono de la llama junto al reloj)."
    if name == "RateLimitError":
        return "Has llegado al límite gratuito del proveedor de IA. Espera un minuto y vuelve a preguntar."
    if name in ("AuthenticationError", "PermissionDeniedError"):
        return "El proveedor de IA ha rechazado la clave. Revisa CCF_LLM_API_KEY en el archivo .env."
    if name == "NotFoundError":
        return "El proveedor no reconoce el modelo. Revisa CCF_LLM_MODEL en el archivo .env."
    detail = str(exc).replace("\n", " ")[:160]
    return f"El modelo de IA no está disponible ({name}: {detail}). Prueba de nuevo en unos segundos."


def _keep_model_warm() -> None:
    """Hilo en segundo plano: carga los modelos al arrancar y los mantiene en memoria.

    El "calentamiento" usa las mismas instrucciones y herramientas que el asistente: así
    Ollama ya las tiene leídas y, en cada pregunta, solo procesa el texto nuevo.
    """
    llm, every = OpenAICompatibleLLM(), get_settings().llm_keepalive_s
    while True:
        start = time.perf_counter()
        if not llm.local:  # modelo en la nube: siempre listo; solo mantenemos el de vectores si es local
            LLM_STATE.update(listo=True, ultimo_error=None)
            if get_settings().embeddings_enabled:
                try:
                    llm.embed(["calentamiento"])
                except Exception:
                    pass
            time.sleep(every)
            continue
        try:
            try:
                svc = get_services()
                schemas = [s for s, _ in network_assistant(svc.llm, svc.tools()).registry.values()]
                llm.warmup([{"role": "system", "content": ASSISTANT_PROMPT}, {"role": "user", "content": "ok"}], schemas)
            except Exception:
                llm.warmup()
            try:
                llm.embed(["calentamiento"])  # también el modelo de vectores del RAG
            except Exception:
                pass
            if not LLM_STATE["listo"]:
                log.info("Modelo %s listo (%.0f s)", llm.model, time.perf_counter() - start)
            LLM_STATE.update(listo=True, ultimo_error=None)
        except Exception as exc:
            LLM_STATE.update(listo=False, ultimo_error=exc.__class__.__name__)
            log.warning("El modelo no responde todavía: %s", exc.__class__.__name__)
        time.sleep(every if LLM_STATE["listo"] else 30)


def _ingest_loop() -> None:
    """Ingesta dentro de la propia API, para publicar todo en un solo contenedor (p. ej. Render)."""
    from ccf.data.clients.radardetrenes import RadarDeTrenesClient
    from ccf.data.clients.renfe import RenfeAlertsClient
    from ccf.data.ingest import run_once

    s = get_settings()
    radar, renfe = RadarDeTrenesClient(), RenfeAlertsClient()
    storage = get_services().storage
    while True:
        try:
            run_once(radar, storage, renfe)
        except Exception as exc:  # una ingesta fallida no debe tumbar la API: se reintenta en el siguiente ciclo
            log.warning("Ingesta fallida: %s", exc)
        time.sleep(s.ingest_interval_s)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if get_settings().llm_keepalive_s > 0:
        threading.Thread(target=_keep_model_warm, name="llm-keepalive", daemon=True).start()
    if get_settings().ingest_in_api:
        threading.Thread(target=_ingest_loop, name="ingest", daemon=True).start()
    yield


app = FastAPI(title="Centro de control ferroviario", version="0.1.0", lifespan=lifespan)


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
            if not s.embeddings_enabled:
                raise FileNotFoundError(s.index_path)
            kb = KnowledgeBase.load(s.index_path, llm)
        except FileNotFoundError:
            log.warning("No hay índice RAG en %s: uso búsqueda por palabras clave. Ejecuta python -m ccf.rag.index", s.index_path)
            kb = KnowledgeBase.build(s.docs_dir)
        _services = Services(Storage(s.db_path), kb, llm)
    return _services


# ---- errores inesperados ---------------------------------------------------
@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """En vez de un "Internal Server Error" sin más, el panel recibe la causa (y queda en el log)."""
    log.exception("Error en %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Error interno en {request.url.path}: {exc.__class__.__name__}: {exc}"})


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
    # El panel (HTML, JS y CSS) siempre se revalida: tras publicar una versión nueva, el navegador
    # la carga sin tener que pulsar Ctrl + F5 (si no ha cambiado, el servidor responde 304 y no se descarga).
    if request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-cache"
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
        "trenes_descartados": dict(svc.storage.hidden),  # «fantasma»: retraso inverosímil o sin moverse
        "modelo_listo": LLM_STATE["listo"] if get_settings().llm_keepalive_s > 0 else None,  # None = sin comprobar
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


@app.get("/history")
def history(hours: int = Query(4, ge=1, le=48), svc: Services = Depends(get_services)):
    """Serie temporal para la gráfica de evolución del retraso."""
    return svc.storage.delay_series(datetime.now(timezone.utc) - timedelta(hours=hours), svc.threshold)


@app.get("/procedures")
def procedures(svc: Services = Depends(get_services)):
    """Documentos de la base de conocimiento (RAG) con sus apartados."""
    docs: dict[str, list[str]] = {}
    for c in svc.kb.chunks:
        sections = docs.setdefault(c.source, [])
        if c.section not in sections:
            sections.append(c.section)
    out = []
    for name, sections in docs.items():
        path = Path(get_settings().docs_dir) / name
        title = next((ln[2:].strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.startswith("# ")), name) \
            if path.exists() else name
        out.append({"documento": name, "titulo": title, "apartados": [s for s in sections if s != title]})
    return out


@app.get("/procedures/search")
def procedures_search(q: str = Query(min_length=2, max_length=300), svc: Services = Depends(get_services)):
    """Búsqueda directa en el RAG (sin pasar por el modelo): muestra qué recuperaría el agente."""
    return [{"fuente": c.citation, "texto": c.text, "puntuacion": round(score, 3)} for c, score in svc.kb.search(q, k=4)]


@app.get("/ui-config")
def ui_config():
    s = get_settings()
    local = any(h in s.llm_base_url for h in ("localhost", "127.0.0.1", "host.docker.internal", ":11434"))
    return {"grafana_url": s.grafana_url if s.grafana_url.startswith("http") else "", "umbral_min": s.delay_alert_min, "modelo": s.llm_model,
            "proveedor": "Ollama (local)" if local else s.llm_base_url.split("/")[2],
            "respuestas_directas": s.fast_answers}


# ---- límite de uso del modelo (cuando la web es pública) ----------------------
_QUOTA: dict = {"day": None, "today": 0, "ip": {}}
_QUOTA_LOCK = threading.Lock()


def check_quota(request: Request) -> None:
    """Corta con un 429 si un visitante hace demasiadas preguntas a la IA o se acaba el cupo diario.
    Las respuestas directas no cuentan: no gastan el modelo."""
    s = get_settings()
    if not (s.chat_per_minute or s.chat_per_day):
        return
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
    now = time.time()
    with _QUOTA_LOCK:
        today = datetime.now(timezone.utc).date()
        if _QUOTA["day"] != today:
            _QUOTA.update(day=today, today=0, ip={})
        if s.chat_per_day and _QUOTA["today"] >= s.chat_per_day:
            raise HTTPException(429, "Se ha alcanzado el límite diario de preguntas a la IA de esta demo. "
                                     "Las consultas de datos (incidencias, trenes, retrasos) siguen funcionando.")
        recent = [t for t in _QUOTA["ip"].get(ip, []) if now - t < 60]
        if s.chat_per_minute and len(recent) >= s.chat_per_minute:
            raise HTTPException(429, "Demasiadas preguntas seguidas. Espera un minuto y vuelve a intentarlo.")
        _QUOTA["ip"][ip] = [*recent, now]
        _QUOTA["today"] += 1


@app.post("/chat")
def chat(req: ChatRequest, request: Request, svc: Services = Depends(get_services)):
    if fast := fast_result(svc.tools(), req.question, [t.model_dump() for t in req.history]):
        return fast.__dict__
    check_quota(request)
    try:
        tools = svc.tools()
        res = network_assistant(svc.llm, tools).run(req.question, [t.model_dump() for t in req.history],
                                                    context=network_context(tools, req.question))
    except Exception as exc:
        log.exception("Error en el chat")
        raise HTTPException(503, llm_error_text(exc)) from exc
    return res.__dict__


@app.post("/anomalies/explain")
def explain(req: ExplainRequest, request: Request, svc: Services = Depends(get_services)):
    check_quota(request)
    alerts_ = svc.storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=30))
    found = detect_all(svc.storage.latest_trains(), svc.threshold, alerts_)
    if req.index >= len(found):
        raise HTTPException(404, "Esa anomalía ya no está activa.")
    try:
        res = explain_anomaly(alert_analyst(svc.llm, svc.tools()), found[req.index])
    except Exception as exc:
        log.exception("Error explicando anomalía")
        raise HTTPException(503, llm_error_text(exc)) from exc
    return res.__dict__


def _stream(agent: Agent, question: str, history: list[dict], context: str, fallback=None):
    """Convierte los eventos del agente en líneas JSON (NDJSON) que el panel lee según llegan.
    Si el modelo falla (p. ej. se agota la cuota gratuita), «fallback» da una respuesta directa con los datos."""
    def gen():
        try:
            for ev in agent.run_stream(question, history, context):
                if ev["type"] == "done":
                    ev = {"type": "done", **ev["result"].__dict__}
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception as exc:  # el error se comunica al panel; la API sigue en pie
            log.exception("Error en el agente")
            if fallback and (plan_b := fallback()):
                yield json.dumps({"type": "reset"}) + "\n"
                yield json.dumps({"type": "done", **plan_b.__dict__}, ensure_ascii=False) + "\n"
                return
            yield json.dumps({"type": "error", "text": llm_error_text(exc)}, ensure_ascii=False) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson")


@app.post("/chat/stream")
def chat_stream(req: ChatRequest, request: Request, svc: Services = Depends(get_services)):
    tools = svc.tools()
    if fast := fast_result(tools, req.question, [t.model_dump() for t in req.history]):  # consulta de datos habitual: sin esperar al modelo
        events = [{"type": "step", "text": "Consultando los datos"}, {"type": "done", **fast.__dict__}]
        return StreamingResponse((json.dumps(e, ensure_ascii=False) + "\n" for e in events), media_type="application/x-ndjson")
    history = [t.model_dump() for t in req.history]

    def plan_b():
        return fast_result(svc.tools(), req.question, history, fallback=True)

    try:
        check_quota(request)
    except HTTPException:  # límite de preguntas a la IA: si es una consulta de datos, se responde igual
        if res := plan_b():
            events = [{"type": "done", **res.__dict__}]
            return StreamingResponse((json.dumps(e, ensure_ascii=False) + "\n" for e in events),
                                     media_type="application/x-ndjson")
        raise
    agent = network_assistant(svc.llm, tools)
    try:
        context = network_context(tools, req.question)
    except Exception:  # p. ej. Ollama no responde al calcular el embedding: seguimos sin protocolos precargados
        log.exception("No se pudo preparar el contexto")
        context = ""
    return _stream(agent, req.question, history, context, fallback=plan_b)


@app.post("/anomalies/explain/stream")
def explain_stream(req: ExplainRequest, request: Request, svc: Services = Depends(get_services)):
    check_quota(request)
    alerts_ = svc.storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=30))
    found = detect_all(svc.storage.latest_trains(), svc.threshold, alerts_)
    if req.index >= len(found):
        raise HTTPException(404, "Esa anomalía ya no está activa.")
    tools = svc.tools()
    q = anomaly_question(found[req.index])
    try:
        context = network_context(tools, q)
    except Exception:
        log.exception("No se pudo preparar el contexto")
        context = ""
    return _stream(alert_analyst(svc.llm, tools), q, [], context)


@app.get("/metrics")
def prometheus_metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ---- panel web ----------------------------------------------------------------
# Se monta al final para que las rutas de la API tengan prioridad.
app.mount("/", StaticFiles(directory=Path(__file__).parents[1] / "web", html=True), name="web")
