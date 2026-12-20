import json
from pathlib import Path

import httpx

from ccf.data.clients.radardetrenes import RadarDeTrenesClient
from ccf.data.ingest import run_once
from ccf.data.storage import Storage

RAW = json.loads((Path(__file__).parent / "fixtures" / "fleet_sample.json").read_text())


def make_client(handler):
    return RadarDeTrenesClient(base_url="https://api.test", transport=httpx.MockTransport(handler))


def test_ingesta_guarda_trenes_limpios():
    storage = Storage(":memory:")
    n = run_once(make_client(lambda req: httpx.Response(200, json=RAW)), storage)
    assert n == 2
    assert {t.id for t in storage.latest_trains()} == {"ld-1", "ld-2"}


def test_ingesta_registra_error_sin_romper():
    storage = Storage(":memory:")
    n = run_once(make_client(lambda req: httpx.Response(429, headers={"Retry-After": "5"})), storage)
    assert n == 0
    row = storage.conn.execute("SELECT ok, error FROM ingest_runs").fetchone()
    assert row["ok"] == 0 and "Límite" in row["error"]


def test_cliente_usa_etag():
    calls = []

    def handler(req):
        calls.append(req.headers.get("If-None-Match"))
        if req.headers.get("If-None-Match") == "v1":
            return httpx.Response(304)
        return httpx.Response(200, json=RAW, headers={"ETag": "v1"})

    c = make_client(handler)
    assert c.fleet() == c.fleet()
    assert calls == [None, "v1"]


def test_lecturas_concurrentes_desde_varios_hilos(tmp_path):
    """La API atiende varias peticiones a la vez: no deben chocar en la base de datos."""
    from concurrent.futures import ThreadPoolExecutor
    storage = Storage(str(tmp_path / "red.db"))
    run_once(make_client(lambda req: httpx.Response(200, json=RAW)), storage)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: len(storage.latest_trains()), range(200)))
    assert set(results) == {2}


def test_purga_quita_trenes_sin_datos_recientes():
    from datetime import UTC, datetime, timedelta
    storage = Storage(":memory:")
    run_once(make_client(lambda req: httpx.Response(200, json=RAW)), storage)
    storage.purge(datetime(2026, 12, 4, 18, 10, tzinfo=UTC))  # 10 min después de la foto: se conservan
    assert len(storage.latest_trains()) == 2
    storage.purge(datetime(2026, 12, 4, 18, 0, tzinfo=UTC) + timedelta(hours=1))  # 1 h sin datos: ya no circulan
    assert storage.latest_trains() == []


def _snap(minute: int, trains: list[tuple[str, float, int]]):
    """Foto de la red en el minuto `minute`: (id, longitud, retraso)."""
    from datetime import datetime, timedelta, timezone

    from ccf.data.models import FleetSnapshot, Train
    t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc) + timedelta(minutes=minute)
    return FleetSnapshot(updated_at=t0, trains=[
        Train(id=i, train_code=i, type="long_distance", product="AVE", latitude=40.0, longitude=lon,
              delay_min=d, observed_at=t0) for i, lon, d in trains])


def test_descarta_trenes_fantasma():
    storage = Storage(":memory:", max_delay_min=180, frozen_minutes=20)
    for m in range(0, 25, 5):
        storage.save_snapshot(_snap(m, [
            ("normal", -3.0 - m / 100, 20),      # se mueve: se queda
            ("parado", -4.0, 40 + m),            # mismo punto 20 min con retraso: fuera
            ("en_hora", -5.0, 0),                # mismo punto pero sin retraso (p. ej. en cabecera): se queda
            ("inverosimil", -6.0 - m / 100, 294),  # retraso desproporcionado: fuera
        ]))
    assert {t.id for t in storage.latest_trains()} == {"normal", "en_hora"}
    assert storage.hidden == {"retraso_inverosimil": 1, "sin_moverse": 1}
    # La evolución del retraso medio tampoco cuenta el retraso inverosímil
    serie = storage.delay_series(_snap(0, []).updated_at, 15)
    assert all(p["retraso_medio"] < 100 for p in serie)


def test_tren_recien_parado_no_se_descarta():
    storage = Storage(":memory:", max_delay_min=180, frozen_minutes=20)
    for m in range(0, 15, 5):  # solo 10 min quieto: puede ser una parada normal
        storage.save_snapshot(_snap(m, [("parado", -4.0, 30)]))
    assert [t.id for t in storage.latest_trains()] == ["parado"]
