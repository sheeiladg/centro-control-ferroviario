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
