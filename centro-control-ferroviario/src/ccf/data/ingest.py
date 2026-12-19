"""Proceso de ingesta: descarga, limpia y guarda.

Fuentes:
- RadarDeTrenes: posición y retraso de cada tren (larga distancia y Cercanías).
- Renfe Data: incidencias y avisos de Cercanías (GTFS-RT en JSON).

Cada fuente se procesa por separado: si una falla, la otra se guarda igual
y el fallo queda registrado (tabla ingest_runs y métricas).

Uso:
    python -m ccf.data.ingest          # una pasada
    python -m ccf.data.ingest --loop   # cada CCF_INGEST_INTERVAL_S segundos
"""
import argparse
import logging
import time
from datetime import datetime, timezone

from ccf import metrics
from ccf.config import get_settings
from ccf.data.cleaning import clean_fleet, clean_service_alerts, station_names
from ccf.data.clients.radardetrenes import RadarDeTrenesClient
from ccf.data.clients.renfe import RenfeAlertsClient
from ccf.data.storage import Storage

log = logging.getLogger("ccf.ingest")


_STATIONS: dict[str, str] = {}
_STATIONS_AT: float = 0.0


def _stations(client: RadarDeTrenesClient) -> dict[str, str]:
    """Catálogo de estaciones (código → nombre), descargado una vez cada 24 h."""
    global _STATIONS, _STATIONS_AT
    if not _STATIONS or time.time() - _STATIONS_AT > 86400:
        try:
            _STATIONS, _STATIONS_AT = station_names(client.stations()), time.time()
            log.info("Catálogo de estaciones: %d", len(_STATIONS))
        except Exception as exc:  # sin catálogo seguimos: solo faltarán algunos nombres
            log.warning("No se pudo descargar el catálogo de estaciones: %s", exc)
    return _STATIONS


def ingest_fleet(client: RadarDeTrenesClient, storage: Storage) -> int:
    started = datetime.now(timezone.utc)
    try:
        snap = clean_fleet(client.fleet("all"), _stations(client))
        storage.save_snapshot(snap)
        storage.purge(snap.updated_at)  # el histórico no crece sin límite y desaparecen los trenes que ya han llegado
        storage.log_run(started, len(snap.trains), snap.discarded, ok=True, source="radardetrenes")
        metrics.INGEST_RUNS.labels("ok").inc()
        metrics.INGEST_DISCARDED.inc(snap.discarded)
        log.info("Trenes: %d guardados, %d descartados", len(snap.trains), snap.discarded)
        return len(snap.trains)
    except Exception as exc:  # registramos el fallo y seguimos: la app usa el último dato bueno
        storage.log_run(started, 0, 0, ok=False, error=str(exc), source="radardetrenes")
        metrics.INGEST_RUNS.labels("error").inc()
        log.error("Ingesta de trenes fallida: %s", exc)
        return 0


def ingest_service_alerts(client: RenfeAlertsClient, storage: Storage) -> int:
    started = datetime.now(timezone.utc)
    try:
        alerts = clean_service_alerts(client.alerts())
        storage.save_service_alerts(alerts, started)
        storage.log_run(started, len(alerts), 0, ok=True, source="renfe_avisos")
        metrics.INGEST_RUNS.labels("ok").inc()
        log.info("Avisos de Cercanías: %d", len(alerts))
        return len(alerts)
    except Exception as exc:
        storage.log_run(started, 0, 0, ok=False, error=str(exc), source="renfe_avisos")
        metrics.INGEST_RUNS.labels("error").inc()
        log.error("Ingesta de avisos fallida: %s", exc)
        return 0


def run_once(radar: RadarDeTrenesClient, storage: Storage, renfe: RenfeAlertsClient | None = None) -> int:
    n = ingest_fleet(radar, storage)
    if renfe is not None:
        ingest_service_alerts(renfe, storage)
    return n


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    s = get_settings()
    radar, renfe, storage = RadarDeTrenesClient(), RenfeAlertsClient(), Storage(s.db_path)
    try:
        while True:
            run_once(radar, storage, renfe)
            if not args.loop:
                break
            time.sleep(s.ingest_interval_s)
    finally:
        radar.close()
        renfe.close()


if __name__ == "__main__":
    main()
