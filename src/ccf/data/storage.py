"""Almacenamiento local en SQLite.

Guardamos cada observación de tren con su instante. Así tenemos un histórico
para comparar el retraso actual con el habitual (detección de anomalías) y
la aplicación funciona aunque la API externa no responda.

Concurrencia: la ingesta (un proceso) escribe mientras la API (otro proceso,
con varios hilos) lee. Para que no se bloqueen:
- modo WAL: los lectores no esperan a los escritores;
- busy_timeout: si la base está ocupada, se espera en vez de fallar;
- un cerrojo (lock) por conexión, porque una conexión sqlite3 no debe usarse
  desde varios hilos a la vez.
Rendimiento: la tabla train_latest guarda solo la última posición de cada tren,
así el panel no recorre todo el histórico en cada petición.
"""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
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
CREATE TABLE IF NOT EXISTS train_latest (
    train_id TEXT PRIMARY KEY,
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
    observed_at TEXT NOT NULL
);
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
    def __init__(self, db_path: str, max_delay_min: int | None = None, frozen_minutes: int | None = None,
                 stuck_minutes: int | None = None) -> None:
        # Filtro de trenes «fantasma» (ver latest_trains). Por defecto, los valores de la configuración.
        if max_delay_min is None or frozen_minutes is None or stuck_minutes is None:
            from ccf.config import get_settings
            s = get_settings()
            max_delay_min = s.max_plausible_delay_min if max_delay_min is None else max_delay_min
            frozen_minutes = s.frozen_train_minutes if frozen_minutes is None else frozen_minutes
            stuck_minutes = s.stuck_delay_minutes if stuck_minutes is None else stuck_minutes
        self.max_delay_min = max_delay_min
        self.frozen_minutes = frozen_minutes
        self.stuck_minutes = stuck_minutes
        self.hidden: dict[str, int] = {"retraso_inverosimil": 0, "sin_moverse": 0, "retraso_congelado": 0,
                                       "duplicados": 0}
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False, timeout=15)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        if db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=15000")
        self.conn.executescript(SCHEMA)

    @contextmanager
    def _tx(self):
        with self._lock:
            try:
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def _query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def save_snapshot(self, snap: FleetSnapshot) -> None:
        rows = [(t.id, t.train_code, t.type.value, t.product, t.corridor, t.line, t.origin,
                 t.destination, t.next_station, t.latitude, t.longitude, t.delay_min,
                 t.speed_kmh, t.observed_at.astimezone(timezone.utc).isoformat()) for t in snap.trains]
        with self._tx() as c:
            c.executemany("INSERT OR REPLACE INTO train_obs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            c.executemany("""INSERT INTO train_latest VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                             ON CONFLICT(train_id) DO UPDATE SET train_code=excluded.train_code, type=excluded.type,
                               product=excluded.product, corridor=excluded.corridor, line=excluded.line,
                               origin=excluded.origin, destination=excluded.destination,
                               next_station=excluded.next_station, latitude=excluded.latitude,
                               longitude=excluded.longitude, delay_min=excluded.delay_min,
                               speed_kmh=excluded.speed_kmh, observed_at=excluded.observed_at
                             WHERE excluded.observed_at >= train_latest.observed_at""", rows)

    def purge(self, reference: datetime | None = None, keep_hours: int = 48, active_minutes: int = 20) -> None:
        """Borra histórico antiguo y trenes que ya no circulan.

        `reference` es el instante de la última foto de la red: se compara con él (y no con el
        reloj del ordenador) para que un desfase horario no borre datos buenos.
        """
        now = reference or datetime.now(timezone.utc)
        with self._tx() as c:
            c.execute("DELETE FROM train_obs WHERE observed_at < ?", ((now - timedelta(hours=keep_hours)).isoformat(),))
            c.execute("DELETE FROM train_latest WHERE observed_at < ?", ((now - timedelta(minutes=active_minutes)).isoformat(),))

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

    def _frozen_ids(self) -> set[str]:
        """Trenes con retraso que llevan `frozen_minutes` o más en el mismo punto exacto.

        Un tren real se mueve o, si está parado, la fuente lo deja de dar al llegar. Si la posición no
        cambia en todas las lecturas de ese tiempo y el retraso es relevante, suele ser un tren que ya
        llegó o se suprimió y la fuente sigue dando por activo.
        """
        if self.frozen_minutes <= 0:
            return set()
        ref = self._query("SELECT MAX(observed_at) AS m FROM train_latest")[0]["m"]
        if not ref:
            return set()
        ref = _aware(ref)
        rows = self._query(
            """SELECT train_id FROM train_obs WHERE observed_at >= ?
               GROUP BY train_id
               HAVING COUNT(*) >= 3 AND COUNT(DISTINCT printf('%.5f,%.5f', latitude, longitude)) = 1
                  AND MIN(observed_at) <= ? AND MAX(delay_min) >= 15""",
            ((ref - timedelta(minutes=self.frozen_minutes + 2)).isoformat(),
             (ref - timedelta(minutes=self.frozen_minutes - 2)).isoformat()))
        return {r["train_id"] for r in rows}

    def _stuck_delay_ids(self) -> set[str]:
        """Trenes con 60 min o más de retraso que no ha cambiado ni un minuto en `stuck_minutes`.

        Un retraso real sube o baja algún minuto entre estaciones. Si es idéntico durante una hora,
        suele ser un dato congelado de la fuente (p. ej. el GPS de otro tren con el retraso antiguo).
        """
        if self.stuck_minutes <= 0:
            return set()
        ref = self._query("SELECT MAX(observed_at) AS m FROM train_latest")[0]["m"]
        if not ref:
            return set()
        ref = _aware(ref)
        rows = self._query(
            """SELECT train_id FROM train_obs WHERE observed_at >= ?
               GROUP BY train_id
               HAVING COUNT(*) >= 3 AND COUNT(DISTINCT delay_min) = 1
                  AND MIN(observed_at) <= ? AND MIN(delay_min) >= 60""",
            ((ref - timedelta(minutes=self.stuck_minutes + 2)).isoformat(),
             (ref - timedelta(minutes=self.stuck_minutes - 2)).isoformat()))
        return {r["train_id"] for r in rows}

    def latest_trains(self) -> list[Train]:
        """Última observación de cada tren que sigue circulando.

        Se descartan los trenes «fantasma», que falsearían el mapa, los indicadores y el chat:
        - retraso inverosímil: más de `max_delay_min` minutos (por defecto 180);
        - sin moverse: con retraso y en el mismo punto durante `frozen_minutes` (por defecto 30);
        - retraso congelado: 60 min o más, idéntico durante `stuck_minutes` (por defecto 60).
        También se quitan los duplicados: un mismo tren que llega por dos fuentes (larga distancia y
        Cercanías) con distinto identificador. Se reconoce por tener el mismo número y estar a menos
        de 60 km; se conserva la lectura más reciente (a igualdad, la de larga distancia).
        """
        rows = self._query("SELECT * FROM train_latest")
        frozen = self._frozen_ids()
        stuck = self._stuck_delay_ids()
        too_late = {r["train_id"] for r in rows if self.max_delay_min and r["delay_min"] > self.max_delay_min}
        ids = {r["train_id"] for r in rows}
        self.hidden = {"retraso_inverosimil": len(too_late),
                       "sin_moverse": len(ids & frozen - too_late),
                       "retraso_congelado": len(ids & stuck - frozen - too_late)}
        rows = [r for r in rows if r["train_id"] not in too_late | frozen | stuck]
        rows.sort(key=lambda r: (r["observed_at"], r["type"] == "long_distance"), reverse=True)
        kept, dupes = [], 0
        for r in rows:
            code = r["train_code"].lstrip("0")
            if any(k["train_code"].lstrip("0") == code
                   and _km(k["latitude"], k["longitude"], r["latitude"], r["longitude"]) < 60 for k in kept):
                dupes += 1
            else:
                kept.append(r)
        rows = kept
        self.hidden["duplicados"] = dupes
        return [Train(id=r["train_id"], train_code=r["train_code"], type=r["type"], product=r["product"],
                      corridor=r["corridor"], line=r["line"], origin=r["origin"], destination=r["destination"],
                      next_station=r["next_station"], latitude=r["latitude"], longitude=r["longitude"],
                      delay_min=r["delay_min"], speed_kmh=r["speed_kmh"],
                      observed_at=_aware(r["observed_at"])) for r in rows]

    def train_track(self, train_id: str, since: datetime) -> list[sqlite3.Row]:
        """Recorrido de un tren: sus observaciones desde `since`, de la más antigua a la más reciente."""
        return self._query(
            "SELECT observed_at, delay_min, latitude, longitude FROM train_obs "
            "WHERE train_id = ? AND observed_at >= ? ORDER BY observed_at", (train_id, since.isoformat()))

    def delay_history(self, since: datetime) -> list[sqlite3.Row]:
        return self._query(
            "SELECT train_id, product, corridor, delay_min, observed_at FROM train_obs WHERE observed_at >= ?",
            (since.isoformat(),))

    def active_alerts(self, since: datetime) -> list[sqlite3.Row]:
        return self._query(
            "SELECT * FROM station_alerts WHERE last_seen >= ? ORDER BY last_seen DESC", (since.isoformat(),))

    def active_service_alerts(self, since: datetime) -> list[ServiceAlert]:
        """Avisos de Cercanías vistos en la última descarga posterior a `since`."""
        rows = self._query("SELECT * FROM service_alerts WHERE last_seen >= ? ORDER BY last_seen DESC",
                           (since.isoformat(),))
        return [ServiceAlert(id=r["id"], text=r["text"], nucleo=r["nucleo"], lines=json.loads(r["lines"] or "[]"),
                             start=r["active_start"], end=r["active_end"]) for r in rows]

    def last_runs(self, limit: int = 20) -> list[sqlite3.Row]:
        return self._query("SELECT * FROM ingest_runs ORDER BY started_at DESC LIMIT ?", (limit,))

    def delay_series(self, since: datetime, threshold: int) -> list[dict]:
        """Evolución de la red: retraso medio y % de trenes retrasados por cada ingesta (minuto)."""
        rows = self._query(
            # Un tren que llega por dos fuentes cuenta una sola vez por minuto (mismo número y destino)
            """SELECT minuto, COUNT(*) AS trenes, AVG(delay_min) AS retraso_medio,
                      SUM(delay_min >= ?) AS retrasados, SUM(delay_min < 5) AS puntuales
               FROM (SELECT substr(observed_at, 1, 16) AS minuto, ltrim(train_code, '0') || '|' || lower(coalesce(destination, '')) AS code,
                            MAX(delay_min) AS delay_min
                     FROM train_obs WHERE observed_at >= ? AND delay_min <= ? GROUP BY minuto, code)
               GROUP BY minuto ORDER BY minuto""",
            (threshold, since.isoformat(), self.max_delay_min or 10**6))
        # Los minutos con muy pocos trenes (restos de otra ingesta) darían picos falsos en la gráfica
        if rows:
            typical = sorted(r["trenes"] for r in rows)[len(rows) // 2]
            rows = [r for r in rows if r["trenes"] >= typical * 0.2]
        return [{"t": r["minuto"], "trenes": r["trenes"], "retraso_medio": round(r["retraso_medio"], 2),
                 "pct_retrasados": round(100 * r["retrasados"] / r["trenes"], 1),
                 "pct_puntuales": round(100 * r["puntuales"] / r["trenes"], 1)} for r in rows]


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia aproximada en km (suficiente para distancias cortas)."""
    from math import cos, radians, sqrt
    dx = (lon2 - lon1) * 111.32 * cos(radians((lat1 + lat2) / 2))
    return sqrt(dx * dx + ((lat2 - lat1) * 110.57) ** 2)


def _aware(value: str) -> datetime:
    """Fecha guardada → datetime con zona (las antiguas sin zona se toman como UTC)."""
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
