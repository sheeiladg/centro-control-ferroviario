import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from ccf.api.main import Services, app, get_services
from ccf.data.models import FleetSnapshot, Train
from ccf.data.storage import Storage
from ccf.rag.index import KnowledgeBase

DOCS = Path(__file__).parents[1] / "docs" / "protocolos"
NOW = datetime.now(timezone.utc)


class EchoLLM:
    def chat(self, messages, tools=None):
        return NS(content="Respuesta de prueba.", tool_calls=None)


def services():
    st = Storage(":memory:")
    st.save_snapshot(FleetSnapshot(updated_at=NOW, trains=[
        Train(id=f"ld-{i}", train_code=str(i), type="long_distance", latitude=40, longitude=-3,
              delay_min=d, product="AVE", corridor="Madrid-Sevilla", observed_at=NOW)
        for i, d in enumerate([20, 25, 30, 1])]))
    return Services(st, KnowledgeBase.build(str(DOCS)), EchoLLM())


SVC = services()
app.dependency_overrides[get_services] = lambda: SVC
client = TestClient(app)


def test_status_resume_la_red():
    body = client.get("/status").json()
    assert body["trenes"] == 4 and body["retrasados"] == 3 and body["anomalias"] >= 1


def test_chat_responde_y_guardrail_bloquea():
    assert client.post("/chat", json={"question": "Explícame cómo va la red"}).json()["answer"].startswith("Respuesta de prueba.")
    assert client.post("/chat", json={"question": "Detén el tren 1"}).json()["blocked"] is True


def test_explicar_anomalia_inexistente_da_404():
    assert client.post("/anomalies/explain", json={"index": 99}).status_code == 404


def test_metricas_expuestas():
    client.get("/status")
    text = client.get("/metrics").text
    assert "ccf_trains_active 4.0" in text and "ccf_http_requests_total" in text


def test_panel_web_se_sirve_desde_la_api():
    r = client.get("/")
    assert r.status_code == 200 and "Centro de Control Ferroviario" in r.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/vendor/maplibre-gl.js").status_code == 200


def test_historico_y_procedimientos():
    serie = client.get("/history?hours=2").json()
    assert serie and {"t", "retraso_medio", "pct_puntuales"} <= set(serie[0])
    docs = client.get("/procedures").json()
    assert any(d["documento"] == "01_protocolo_retrasos.md" for d in docs)
    hits = client.get("/procedures/search", params={"q": "retraso grave"}).json()
    assert hits and "fuente" in hits[0]


def test_chat_en_streaming_emite_pasos_y_respuesta():
    import json as _json
    with client.stream("POST", "/chat/stream", json={"question": "Explícame cómo va la red"}) as r:
        events = [_json.loads(line) for line in r.iter_lines() if line]
    kinds = [e["type"] for e in events]
    assert "step" in kinds and kinds[-1] == "done"
    assert events[-1]["answer"].startswith("Respuesta de prueba.")


def test_llm_error_messages_are_understandable():
    from ccf.api.main import llm_error_text

    class APITimeoutError(Exception):
        pass

    class APIConnectionError(Exception):
        pass

    assert "cargando el modelo" in llm_error_text(APITimeoutError())
    assert "Ollama" in llm_error_text(APIConnectionError())
    assert "ValueError" in llm_error_text(ValueError())


def test_status_reports_model_state():
    assert "modelo_listo" in client.get("/status").json()


def test_unexpected_errors_explain_the_cause():
    import asyncio
    import json as _json

    from starlette.requests import Request

    from ccf.api.main import unexpected_error

    req = Request({"type": "http", "method": "GET", "path": "/status", "headers": [], "query_string": b""})
    resp = asyncio.run(unexpected_error(req, ValueError("fallo de prueba")))
    assert resp.status_code == 500
    assert "fallo de prueba" in _json.loads(resp.body)["detail"]


def test_preguntas_sugeridas_responden_al_momento_sin_modelo():
    with client.stream("POST", "/chat/stream", json={"question": "¿Qué incidencias hay ahora y a qué trenes afectan?"}) as r:
        events = [json.loads(line) for line in r.iter_lines() if line]
    assert events[-1]["type"] == "done" and events[-1]["direct"] is True


def test_limite_de_preguntas_a_la_ia(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request

    from ccf.api import main
    monkeypatch.setattr(main.get_settings(), "chat_per_minute", 2)
    monkeypatch.setattr(main.get_settings(), "chat_per_day", 0)
    main._QUOTA.update(day=None, today=0, ip={})
    req = Request({"type": "http", "headers": [(b"x-forwarded-for", b"1.2.3.4")], "client": ("1.2.3.4", 1)})
    main.check_quota(req)
    main.check_quota(req)
    try:
        main.check_quota(req)
        raise AssertionError("debería haber cortado la tercera pregunta")
    except HTTPException as exc:
        assert exc.status_code == 429
    main._QUOTA.update(day=None, today=0, ip={})


def test_si_la_ia_falla_responde_con_los_datos():
    class BrokenLLM:
        def chat(self, messages, tools=None):
            raise RuntimeError("429 rate limit")
    svc = services()
    svc.llm = BrokenLLM()
    app.dependency_overrides[get_services] = lambda: svc
    try:
        # «por la lluvia» hace que no sea una consulta clara: va a la IA, que falla, y entra el plan B
        lines = client.post("/chat/stream", json={"question": "¿Qué trenes van con más retraso por culpa de la lluvia?"}).text
        done = [json.loads(x) for x in lines.splitlines() if x][-1]
        assert done["type"] == "done" and done["answer"].startswith("La IA no está disponible")
    finally:
        app.dependency_overrides[get_services] = lambda: SVC
