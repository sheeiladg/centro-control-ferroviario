"""Genera datos SINTÉTICOS de demostración en la base de datos local.

Sirve para probar el panel sin conexión a las APIs (por ejemplo, en una
presentación). Los datos son inventados y así se indica en los avisos.

Uso:  python scripts/datos_demo.py
"""
import random
from datetime import datetime, timezone

from ccf.config import get_settings
from ccf.data.models import FleetSnapshot, ServiceAlert, Train
from ccf.data.storage import Storage

CORREDORES = {
    "Madrid-Sevilla": ((40.40, -3.69), (37.39, -5.97), "AVE"),
    "Madrid-Barcelona": ((40.40, -3.69), (41.38, 2.14), "AVE"),
    "Madrid-Valencia": ((40.40, -3.69), (39.47, -0.38), "Avlo"),
    "Madrid-Galicia": ((40.40, -3.69), (42.88, -8.54), "Alvia"),
    "Corredor Mediterráneo": ((41.38, 2.14), (39.47, -0.38), "Euromed"),
}


def main() -> None:
    random.seed(7)
    now = datetime.now(timezone.utc)
    trains = []
    for i in range(120):
        corr = random.choice(list(CORREDORES))
        (la1, lo1), (la2, lo2), prod = CORREDORES[corr]
        f = random.random()
        delay = max(0, int(random.gauss(3, 3)))
        if corr == "Madrid-Galicia" and random.random() < 0.6:
            delay += random.randint(15, 35)  # simulamos una incidencia en el corredor
        if i == 7:
            delay = 55  # un retraso aislado muy anómalo
        trains.append(Train(id=f"demo-{i}", train_code=f"{random.randint(1000, 9999):05d}", type="long_distance",
                            latitude=la1 + (la2 - la1) * f + random.uniform(-.05, .05),
                            longitude=lo1 + (lo2 - lo1) * f + random.uniform(-.05, .05),
                            delay_min=delay, product=prod, corridor=corr,
                            origin=corr.split("-")[0], destination=corr.split("-")[-1], observed_at=now))
    st = Storage(get_settings().db_path)
    st.save_snapshot(FleetSnapshot(trains=trains, updated_at=now))
    st.save_service_alerts([ServiceAlert(id="DEMO_1", nucleo="Madrid", lines=["C3", "C4"],
                                         text="[DEMO] Incidencia en la infraestructura entre Atocha y Sol. Servicio interrumpido en ambos sentidos.")], now)
    print(f"Datos de demostración guardados en {get_settings().db_path}: {len(trains)} trenes, 1 aviso.")


if __name__ == "__main__":
    main()
