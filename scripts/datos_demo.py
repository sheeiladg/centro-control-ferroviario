"""Genera datos SINTÉTICOS de demostración en la base de datos local.

Sirve para probar el panel sin conexión a las APIs (por ejemplo, en una
presentación). Los datos son inventados y así se indica en los avisos.

Uso:  python scripts/datos_demo.py
"""
import random
from datetime import datetime, timedelta, timezone

from ccf.config import get_settings
from ccf.data.models import FleetSnapshot, ServiceAlert, Train
from ccf.data.storage import Storage

# corredor: (origen, coordenadas origen, destino, coordenadas destino, producto)
CORREDORES = {
    "Madrid-Sevilla": ("Madrid", (40.40, -3.69), "Sevilla", (37.39, -5.97), "AVE"),
    "Madrid-Barcelona": ("Madrid", (40.40, -3.69), "Barcelona", (41.38, 2.14), "AVE"),
    "Madrid-Valencia": ("Madrid", (40.40, -3.69), "Valencia", (39.47, -0.38), "Avlo"),
    "Madrid-Galicia": ("Madrid", (40.40, -3.69), "Santiago", (42.88, -8.54), "Alvia"),
    "Corredor Mediterráneo": ("Barcelona", (41.38, 2.14), "Valencia", (39.47, -0.38), "Euromed"),
}


def snapshot(when: datetime, intensity: float) -> list[Train]:
    """Una "foto" de la red. `intensity` (0-1) controla cuánto afecta la incidencia simulada."""
    random.seed(7)
    trains = []
    for i in range(140):
        corr = random.choice(list(CORREDORES))
        orig, (la1, lo1), dest, (la2, lo2), prod = CORREDORES[corr]
        f = (random.random() + when.timestamp() / 36000) % 1  # avanza con el tiempo: los trenes se mueven
        delay = max(0, int(random.gauss(3, 3)))
        if corr == "Madrid-Galicia" and random.random() < 0.6:
            delay += int(random.randint(15, 35) * intensity)  # incidencia simulada en el corredor
        if i == 7:
            delay = int(55 * intensity)  # un retraso aislado muy anómalo
        trains.append(Train(id=f"demo-{i}", train_code=f"{random.randint(1000, 9999):05d}", type="long_distance",
                            latitude=la1 + (la2 - la1) * f + random.uniform(-.05, .05),
                            longitude=lo1 + (lo2 - lo1) * f + random.uniform(-.05, .05),
                            delay_min=delay, product=prod, corridor=corr, origin=orig, destination=dest,
                            observed_at=when))
    return trains


def main() -> None:
    now = datetime.now(timezone.utc)
    st = Storage(get_settings().db_path)
    # 3 horas de histórico (una foto cada 10 minutos) para que se vea la gráfica de evolución
    for k in range(18, -1, -1):
        when = now - timedelta(minutes=10 * k)
        intensity = min(1.0, max(0.1, (18 - k) / 12))
        st.save_snapshot(FleetSnapshot(trains=snapshot(when, intensity), updated_at=when))
    st.save_service_alerts([ServiceAlert(id="DEMO_1", nucleo="Madrid", lines=["C3", "C4"],
                                         text="[DEMO] Incidencia en la infraestructura entre Atocha y Sol. Servicio interrumpido en ambos sentidos.")], now)
    print(f"Datos de demostración guardados en {get_settings().db_path}: 19 fotos de 140 trenes y 1 aviso.")


if __name__ == "__main__":
    main()
