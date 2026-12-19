"""Detección de situaciones anómalas en la red.

Dos detectores sencillos y explicables (importante para justificarlos):

1. Retraso anómalo: un tren cuyo retraso supera el umbral absoluto Y es
   claramente mayor de lo normal para su producto (AVE, Cercanías...).
   "Mayor de lo normal" = puntuación z robusta usando mediana y MAD,
   que no se deja engañar por unos pocos trenes muy retrasados.

2. Propagación en corredor: varios trenes del mismo corredor/línea
   retrasados a la vez sugieren un problema de infraestructura y no
   un incidente aislado de un tren.

3. Incidencia multiservicio: un aviso de Renfe que afecta a varias líneas
   de Cercanías a la vez.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import median

from ccf.data.models import ServiceAlert, Train

Z_THRESHOLD = 3.0
MIN_TRAINS_CORRIDOR = 3


@dataclass
class Anomaly:
    kind: str          # "retraso_anomalo" | "propagacion_corredor"
    severity: str      # "media" | "alta"
    title: str
    detail: str
    train_ids: list[str] = field(default_factory=list)


def robust_z(value: float, sample: list[float]) -> float:
    if len(sample) < 5:
        return 0.0
    med = median(sample)
    mad = median(abs(x - med) for x in sample)
    if mad == 0:
        mad = 1.0  # evita dividir por cero cuando casi todos van en hora
    return 0.6745 * (value - med) / mad


def detect_delay_anomalies(trains: list[Train], threshold_min: int) -> list[Anomaly]:
    by_product: dict[str, list[Train]] = defaultdict(list)
    for t in trains:
        by_product[t.product].append(t)
    out = []
    for product, group in by_product.items():
        delays = [t.delay_min for t in group]
        for t in group:
            if t.delay_min < threshold_min:
                continue
            z = robust_z(t.delay_min, delays)
            if z >= Z_THRESHOLD:
                out.append(Anomaly(
                    kind="retraso_anomalo",
                    severity="alta" if t.delay_min >= 2 * threshold_min else "media",
                    title=f"{product} {t.train_code}: {t.delay_min} min de retraso",
                    detail=(f"{t.origin or '?'} → {t.destination or '?'}. La mediana de {product} ahora "
                            f"es {median(delays):.0f} min (z robusta {z:.1f})."),
                    train_ids=[t.id]))
    return out


def detect_corridor_propagation(trains: list[Train], threshold_min: int) -> list[Anomaly]:
    by_corr: dict[str, list[Train]] = defaultdict(list)
    for t in trains:
        key = t.corridor or t.line
        if key and t.delay_min >= threshold_min:
            by_corr[key].append(t)
    out = []
    for corr, group in by_corr.items():
        if len(group) >= MIN_TRAINS_CORRIDOR:
            avg = sum(t.delay_min for t in group) / len(group)
            out.append(Anomaly(
                kind="propagacion_corredor",
                severity="alta" if len(group) >= 2 * MIN_TRAINS_CORRIDOR else "media",
                title=f"Retrasos en cadena en {corr}",
                detail=f"{len(group)} trenes con ≥{threshold_min} min (media {avg:.0f} min).",
                train_ids=[t.id for t in group]))
    return out


def detect_multiservice_alerts(alerts: list[ServiceAlert], min_lines: int = 2) -> list[Anomaly]:
    out = []
    for a in alerts:
        if len(a.lines) >= min_lines:
            out.append(Anomaly(
                kind="incidencia_multiservicio",
                severity="alta" if len(a.lines) >= 2 * min_lines else "media",
                title=f"Aviso en Cercanías {a.nucleo} que afecta a {len(a.lines)} líneas ({', '.join(a.lines)})",
                detail=a.text[:400]))
    return out


def detect_all(trains: list[Train], threshold_min: int, alerts: list[ServiceAlert] | None = None) -> list[Anomaly]:
    found = (detect_multiservice_alerts(alerts or []) + detect_corridor_propagation(trains, threshold_min)
             + detect_delay_anomalies(trains, threshold_min))
    return sorted(found, key=lambda a: a.severity != "alta")
