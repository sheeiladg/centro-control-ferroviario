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
    assert client.post("/chat", json={"question": "¿Cómo va la red?"}).json()["answer"] == "Respuesta de prueba."
    assert client.post("/chat", json={"question": "Detén el tren 1"}).json()["blocked"] is True


def test_explicar_anomalia_inexistente_da_404():
    assert client.post("/anomalies/explain", json={"index": 99}).status_code == 404


def test_metricas_expuestas():
    client.get("/status")
    text = client.get("/metrics").text
    assert "ccf_trains_active 4.0" in text and "ccf_http_requests_total" in text
