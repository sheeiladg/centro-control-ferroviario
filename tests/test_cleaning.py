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


def test_dates_without_timezone_are_treated_as_utc():
    from datetime import timezone

    from ccf.data.cleaning import _parse_dt

    assert _parse_dt("2026-12-13T18:50:00").tzinfo == timezone.utc
    assert _parse_dt("2026-12-13T18:50:00Z").tzinfo is not None
    assert _parse_dt("no es una fecha") is None


def test_fechas_en_hora_espanola_sin_zona_no_quedan_en_el_futuro():
    from datetime import datetime, timezone

    from ccf.data.cleaning import _fix_clock
    now = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)
    assert _fix_clock(datetime(2026, 12, 14, 17, 0, 30, tzinfo=timezone.utc), now).hour == 16
    assert _fix_clock(datetime(2026, 12, 14, 16, 5, tzinfo=timezone.utc), now).minute == 5
