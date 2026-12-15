"""Limpieza y normalización de los datos crudos de la API.

Reglas:
- Se descartan trenes sin coordenadas válidas o sin identificador.
- Se descartan los marcados como `stale` (posición antigua, no fiable).
- Retrasos negativos (adelantos) se dejan en 0; retrasos absurdos (> 24 h) se descartan.
- Los IDs duplicados se quedan con la observación más reciente.
"""
import re
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from ccf.data.models import FleetSnapshot, ServiceAlert, StationAlert, Train

MAX_DELAY_MIN = 24 * 60


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    # Algunas fechas llegan sin zona horaria. Las tratamos como UTC para no mezclar
    # fechas "con" y "sin" zona, que Python no permite comparar ni restar.
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _fix_clock(dt: datetime | None, now: datetime | None = None) -> datetime | None:
    """Algunas fechas llegan en hora de España pero sin zona, y al leerlas como UTC quedan
    una o dos horas «en el futuro». Si una fecha va 50 min o más por delante, se corrige en horas enteras."""
    if dt is None:
        return None
    now = now or datetime.now(timezone.utc)
    ahead = (dt - now).total_seconds() / 3600
    return dt - timedelta(hours=round(ahead)) if ahead >= 50 / 60 else dt


def station_names(raw: dict) -> dict[str, str]:
    """Catálogo de estaciones de RadarDeTrenes → {código: nombre}.

    Algunos trenes llegan solo con el código de estación (sin nombre); con este
    catálogo se rellenan origen, destino y próxima parada.
    """
    out = {}
    for s in raw.get("stations", []):
        code, name = s.get("code"), (s.get("name") or "").strip()
        if code is not None and name:
            out[str(code).lstrip("0") or "0"] = name
    return out


def _station(t: dict, name_key: str, code_key: str, stations: dict[str, str]) -> str | None:
    name = (t.get(name_key) or "").strip()
    if name:
        return name
    code = str(t.get(code_key) or "").lstrip("0")
    return stations.get(code) if code else None


def clean_fleet(raw: dict, stations: dict[str, str] | None = None) -> FleetSnapshot:
    stations = stations or {}
    by_id: dict[str, Train] = {}
    discarded = 0
    for t in raw.get("trains", []):
        delay = t.get("delayMinutes")
        observed = _fix_clock(_parse_dt(t.get("timestamp")))
        if t.get("stale") or delay is None or observed is None or abs(delay) > MAX_DELAY_MIN:
            discarded += 1
            continue
        try:
            train = Train(
                id=t["id"],
                train_code=t["trainCode"],
                type=t["type"],
                latitude=t["latitude"],
                longitude=t["longitude"],
                delay_min=max(0, int(delay)),
                product=(t.get("productName") or "Desconocido").strip(),
                origin=_station(t, "originName", "originCode", stations),
                destination=_station(t, "destinationName", "destinationCode", stations),
                next_station=_station(t, "nextStationName", "nextStationCode", stations),
                corridor=t.get("corridor"),
                line=t.get("line"),
                speed_kmh=t.get("speedKmh"),
                observed_at=observed,
            )
        except (KeyError, ValidationError):
            discarded += 1
            continue
        if train.latitude == 0 and train.longitude == 0:
            discarded += 1
            continue
        prev = by_id.get(train.id)
        if prev is None or train.observed_at > prev.observed_at:
            if prev is not None:
                discarded += 1
            by_id[train.id] = train
        else:
            discarded += 1
    updated = _parse_dt(raw.get("updatedAt")) or max((t.observed_at for t in by_id.values()), default=datetime.now(timezone.utc))
    return FleetSnapshot(trains=list(by_id.values()), updated_at=updated, discarded=discarded)


def clean_alerts(raw: dict) -> list[StationAlert]:
    out = []
    for o in raw.get("observations", []):
        text = (o.get("text") or "").strip()
        if not text:
            continue
        try:
            out.append(StationAlert(
                station_code=str(o["stationCode"]),
                text=" ".join(text.split()),
                type=o.get("type", "INFO"),
                severity=o.get("severity"),
                lines=o.get("lines") or [],
                applies_to_ld=bool(o.get("appliesToLD")),
                applies_to_commuter=bool(o.get("appliesToCercanias")),
                source=o.get("source"),
            ))
        except (KeyError, ValidationError):
            continue
    return out


# Los routeId de Renfe Cercanías empiezan por el código de núcleo y terminan
# en la línea: "10T0017C5" = núcleo 10 (Madrid), línea C5.
NUCLEOS = {"10": "Madrid", "20": "Asturias", "30": "Sevilla", "31": "Cádiz", "32": "Málaga",
           "40": "Valencia", "41": "Murcia/Alicante", "50": "Rodalies de Catalunya",
           "60": "Bilbao", "61": "San Sebastián", "62": "Santander", "70": "Zaragoza"}
ROUTE_RE = re.compile(r"^(\d{2})T\d+([A-Z]+\d*[a-z]?)$")


def _epoch(value) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError):
        return None


def clean_service_alerts(raw: dict) -> list[ServiceAlert]:
    out = []
    for e in raw.get("entity", []):
        alert = e.get("alert") or {}
        texts = (alert.get("descriptionText") or {}).get("translation") or []
        text = next((t.get("text") for t in texts if t.get("language") == "es"), None) or (texts[0].get("text") if texts else "")
        text = " ".join((text or "").split())
        if not e.get("id") or not text:
            continue
        nucleos, lines = [], []
        for ent in alert.get("informedEntity") or []:
            m = ROUTE_RE.match(ent.get("routeId") or "")
            if m:
                nucleos.append(NUCLEOS.get(m.group(1), f"Núcleo {m.group(1)}"))
                lines.append(m.group(2))
        period = (alert.get("activePeriod") or [{}])[0]
        out.append(ServiceAlert(
            id=str(e["id"]), text=text,
            nucleo=max(set(nucleos), key=nucleos.count) if nucleos else "Desconocido",
            lines=sorted(set(lines)), start=_epoch(period.get("start")), end=_epoch(period.get("end"))))
    return out
