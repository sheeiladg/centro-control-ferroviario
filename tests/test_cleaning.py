import json
from pathlib import Path

from ccf.data.cleaning import clean_alerts, clean_fleet

RAW = json.loads((Path(__file__).parent / "fixtures" / "fleet_sample.json").read_text())


def test_clean_fleet_descarta_registros_invalidos():
    snap = clean_fleet(RAW)
    ids = sorted(t.id for t in snap.trains)
    assert ids == ["ld-1", "ld-2"]  # 0,0 / stale / retraso absurdo fuera
    assert snap.discarded == 4       # 3 inválidos + 1 duplicado antiguo


def test_adelanto_se_normaliza_a_cero_y_duplicado_queda_el_reciente():
    trains = {t.id: t for t in clean_fleet(RAW).trains}
    assert trains["ld-2"].delay_min == 0
    assert trains["ld-1"].delay_min == 3


def test_clean_alerts_ignora_textos_vacios():
    raw = {"observations": [
        {"stationCode": "60000", "text": "  Incidencia   en vía 2 ", "type": "INCIDENCE", "appliesToLD": True, "appliesToCercanias": False},
        {"stationCode": "60000", "text": "   ", "type": "INFO", "appliesToLD": True, "appliesToCercanias": True},
    ]}
    alerts = clean_alerts(raw)
    assert len(alerts) == 1 and alerts[0].text == "Incidencia en vía 2"
