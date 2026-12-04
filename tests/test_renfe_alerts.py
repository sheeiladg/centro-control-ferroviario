import json
from pathlib import Path

import httpx

from ccf.analysis.anomalies import detect_multiservice_alerts
from ccf.data.cleaning import clean_service_alerts
from ccf.data.clients.renfe import RenfeAlertsClient
from ccf.data.ingest import ingest_service_alerts
from ccf.data.storage import Storage

RAW = json.loads((Path(__file__).parent / "fixtures" / "renfe_alerts_sample.json").read_text())


def test_limpieza_extrae_nucleo_y_lineas():
    alerts = {a.id: a for a in clean_service_alerts(RAW)}
    assert set(alerts) == {"AVISO_1", "AVISO_2"}  # el aviso sin texto se descarta
    assert alerts["AVISO_1"].nucleo == "Madrid"
    assert alerts["AVISO_1"].lines == ["C4", "C5"]
    assert alerts["AVISO_1"].text == "Obras entre Villaverde Alto y Atocha. Sin servicio."
    assert alerts["AVISO_2"].nucleo == "Valencia"


def test_aviso_en_varias_lineas_es_anomalia():
    found = detect_multiservice_alerts(clean_service_alerts(RAW))
    assert len(found) == 1 and "Madrid" in found[0].title


def test_ingesta_de_avisos_guarda_y_lee():
    storage = Storage(":memory:")
    client = RenfeAlertsClient(url="https://renfe.test/alerts.json",
                               transport=httpx.MockTransport(lambda r: httpx.Response(200, json=RAW)))
    assert ingest_service_alerts(client, storage) == 2
    from datetime import datetime, timedelta, timezone
    assert len(storage.active_service_alerts(datetime.now(timezone.utc) - timedelta(minutes=1))) == 2
