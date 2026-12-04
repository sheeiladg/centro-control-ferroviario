"""Almacenamiento local en SQLite.

Guardamos cada observación de tren con su instante. Así tenemos un histórico
para comparar el retraso actual con el habitual (detección de anomalías) y
la aplicación funciona aunque la API externa no responda.
"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from ccf.data.models import FleetSnapshot, ServiceAlert, StationAlert, Train

SCHEMA = """
CREATE TABLE IF NOT EXISTS train_obs (
    train_id TEXT NOT NULL,
    train_code TEXT NOT NULL,
    type TEXT NOT NULL,
    product TEXT,
    corridor TEXT,
    line TEXT,
    origin TEXT,
    destination TEXT,
    next_station TEXT,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    delay_min INTEGER NOT NULL,
    speed_kmh INTEGER,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (train_id, observed_at)
);
CREATE INDEX IF NOT EXISTS idx_obs_time ON train_obs(observed_at);
CREATE TABLE IF NOT EXISTS station_alerts (
    station_code TEXT NOT NULL,
    text TEXT NOT NULL,
    type TEXT NOT NULL,
    severity TEXT,
    lines TEXT,
    applies_to_ld INTEGER,
    applies_to_commuter INTEGER,
    source TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (station_code, text)
);
CREATE TABLE IF NOT EXISTS service_alerts (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    nucleo TEXT,
    lines TEXT,
    active_start TEXT,
    active_end TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingest_runs (
    source TEXT NOT NULL DEFAULT 'radardetrenes',
    started_at TEXT NOT NULL,
    trains INTEGER,
    discarded INTEGER,
    ok INTEGER,
    error TEXT
);
"""


class Storage:
    def __init__(self, db_path: str) -> None:
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    @contextmanager
    def _tx(self):
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def save_snapshot(self, snap: FleetSnapshot) -> None:
        rows = [(t.id, t.train_code, t.type.value, t.product, t.corridor, t.line, t.origin,
                 t.destination, t.next_station, t.latitude, t.longitude, t.delay_min,
                 t.speed_kmh, t.observed_at.isoformat()) for t in snap.trains]
        with self._tx() as c:
            c.executemany("INSERT OR REPLACE INTO train_obs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    def save_alerts(self, alerts: list[StationAlert], now: datetime) -> None:
        ts = now.isoformat()
        with self._tx() as c:
            for a in alerts:
                c.execute(
                    """INSERT INTO station_alerts VALUES (?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(station_code, text) DO UPDATE SET last_seen=excluded.last_seen""",
                    (a.station_code, a.text, a.type.value, a.severity, json.dumps(a.lines),
                     int(a.applies_to_ld), int(a.applies_to_commuter), a.source, ts, ts))

    def save_service_alerts(self, alerts: list[ServiceAlert], now: datetime) -> None:
        ts = now.isoformat()
        with self._tx() as c:
            for a in alerts:
                c.execute(
                    """INSERT INTO service_alerts VALUES (?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen, text=excluded.text""",
                    (a.id, a.text, a.nucleo, json.dumps(a.lines),
                     a.start.isoformat() if a.start else None, a.end.isoformat() if a.end else None, ts, ts))

    def log_run(self, started_at: datetime, items: int, discarded: int, ok: bool,
                error: str | None = None, source: str = "radardetrenes") -> None:
        with self._tx() as c:
            c.execute("INSERT INTO ingest_runs VALUES (?,?,?,?,?,?)",
                      (source, started_at.isoformat(), items, discarded, int(ok), error))

    def latest_trains(self) -> list[Train]:
        """Última observación de cada tren."""
        rows = self.conn.execute(
            """SELECT * FROM train_obs o WHERE observed_at = (
                   SELECT MAX(observed_at) FROM train_obs WHERE train_id = o.train_id)""").fetchall()
        return [Train(id=r["train_id"], train_code=r["train_code"], type=r["type"], product=r["product"],
                      corridor=r["corridor"], line=r["line"], origin=r["origin"], destination=r["destination"],
                      next_station=r["next_station"], latitude=r["latitude"], longitude=r["longitude"],
                      delay_min=r["delay_min"], speed_kmh=r["speed_kmh"],
                      observed_at=datetime.fromisoformat(r["observed_at"])) for r in rows]

    def delay_history(self, since: datetime) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT train_id, product, corridor, delay_min, observed_at FROM train_obs WHERE observed_at >= ?",
            (since.isoformat(),)).fetchall()

    def active_alerts(self, since: datetime) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM station_alerts WHERE last_seen >= ? ORDER BY last_seen DESC",
            (since.isoformat(),)).fetchall()

    def active_service_alerts(self, since: datetime) -> list[ServiceAlert]:
        """Avisos de Cercanías vistos en la última descarga posterior a `since`."""
        rows = self.conn.execute("SELECT * FROM service_alerts WHERE last_seen >= ? ORDER BY last_seen DESC",
                                 (since.isoformat(),)).fetchall()
        return [ServiceAlert(id=r["id"], text=r["text"], nucleo=r["nucleo"], lines=json.loads(r["lines"] or "[]"),
                             start=r["active_start"], end=r["active_end"]) for r in rows]

    def last_runs(self, limit: int = 20) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM ingest_runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()

    def delay_series(self, since: datetime, threshold: int) -> list[dict]:
        """Evolución de la red: retraso medio y % de trenes retrasados por cada ingesta (minuto)."""
        rows = self.conn.execute(
            """SELECT substr(observed_at, 1, 16) AS minuto, COUNT(*) AS trenes, AVG(delay_min) AS retraso_medio,
                      SUM(delay_min >= ?) AS retrasados, SUM(delay_min < 5) AS puntuales
               FROM train_obs WHERE observed_at >= ? GROUP BY minuto ORDER BY minuto""",
            (threshold, since.isoformat())).fetchall()
        return [{"t": r["minuto"], "trenes": r["trenes"], "retraso_medio": round(r["retraso_medio"], 2),
                 "pct_retrasados": round(100 * r["retrasados"] / r["trenes"], 1),
                 "pct_puntuales": round(100 * r["puntuales"] / r["trenes"], 1)} for r in rows]
