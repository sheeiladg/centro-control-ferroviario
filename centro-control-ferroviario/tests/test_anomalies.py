from datetime import datetime, timezone

from ccf.analysis.anomalies import detect_all, detect_corridor_propagation, detect_delay_anomalies
from ccf.data.models import Train

NOW = datetime(2026, 12, 4, 18, tzinfo=timezone.utc)


def tren(i, delay, product="AVE", corridor=None):
    return Train(id=f"ld-{i}", train_code=str(i), type="long_distance", latitude=40, longitude=-3,
                 delay_min=delay, product=product, corridor=corridor, observed_at=NOW)


def test_retraso_anomalo_destaca_sobre_su_producto():
    trains = [tren(i, d) for i, d in enumerate([0, 1, 2, 2, 3, 1, 45])]
    found = detect_delay_anomalies(trains, threshold_min=15)
    assert [a.train_ids for a in found] == [["ld-6"]]
    assert found[0].severity == "alta"


def test_sin_anomalias_si_todos_van_en_hora():
    assert detect_all([tren(i, 2) for i in range(10)], threshold_min=15) == []


def test_propagacion_en_corredor():
    trains = [tren(i, 20, corridor="Madrid-Barcelona") for i in range(3)] + [tren(9, 20, corridor="Otro")]
    found = detect_corridor_propagation(trains, threshold_min=15)
    assert len(found) == 1 and "Madrid-Barcelona" in found[0].title
