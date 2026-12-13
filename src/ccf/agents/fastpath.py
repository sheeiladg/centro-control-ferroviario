"""Respuestas directas, sin modelo de lenguaje, para las preguntas más habituales.

Con un modelo local en CPU, cada llamada al modelo tarda decenas de segundos. Muchas
preguntas del chat ("¿qué incidencias hay?", "trenes de Valencia", "¿qué trenes van
con más retraso?") se responden igual de bien consultando directamente las herramientas
y dando formato al resultado. Este "enrutador" lo detecta con palabras clave:

- si la pregunta encaja con una consulta de datos, responde en milisegundos usando
  las MISMAS herramientas de solo lectura que el agente;
- si no encaja (protocolos, explicaciones, preguntas abiertas), devuelve None y la
  pregunta la responde el agente con el modelo de IA.

Se puede desactivar con CCF_FAST_ANSWERS=false.
"""
from datetime import datetime

from ccf.agents.tools import STOPWORDS, NetworkTools, _words

INCIDENT_WORDS = {"incidencia", "incidencias", "aviso", "avisos", "alerta", "alertas", "anomalia", "anomalias",
                  "averia", "averias"}
DELAY_WORDS = {"retraso", "retrasos", "retrasado", "retrasados", "retrasada", "retrasadas", "demora", "demoras"}
STATUS_WORDS = {"estado", "resumen", "situacion"}
TRAIN_WORDS = {"tren", "trenes", "circulacion", "circulan", "circulando", "numero"}
# Si aparece alguna de estas, la pregunta pide criterio o procedimientos: mejor el modelo de IA.
LLM_WORDS = {"protocolo", "protocolos", "procedimiento", "procedimientos", "hacer", "hago", "hacemos", "actuar",
             "actuacion", "debo", "debemos", "deberia", "recomiendas", "recomienda", "recomendacion", "accion",
             "acciones", "explica", "explicame", "porque", "causa", "causas", "norma", "normativa", "medidas"}
FILLER = STOPWORDS | {"que", "hay", "ahora", "mismo", "estan", "esta", "cuales", "cual", "dime", "muestra", "muestrame",
                      "lista", "listame", "actualmente", "momento", "este", "hoy", "son", "me", "puedes", "favor", "mas",
                      "mayor", "peor", "peores", "tienen", "tiene", "van", "va", "llevan", "lleva", "algun", "alguno",
                      "algunos", "entre", "o", "salen", "sale", "llegan", "llega", "pasan", "pasa", "afectan",
                      "afecta", "afectados", "activas", "activos", "activa", "red", "ferroviaria", "como", "cuantos",
                      "cuantas", "ver", "quiero", "saber", "un", "una", "unos", "unas", "al", "lo", "se", "su", "sus",
                      "the", "general", "actual", "todos", "todas", "hora"}


def _status_label(minutes: int) -> str:
    return "en hora" if minutes < 5 else f"+{minutes} min"


def _train_line(t: dict) -> str:
    return f"- {t['producto']} {t['codigo']}: {t['origen']} → {t['destino']} ({_status_label(t['retraso_min'])})"


def _hhmm(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%H:%M") if iso else ""
    except ValueError:
        return ""


def quick_answer(tools: NetworkTools, question: str) -> tuple[str, list[str]] | None:
    """Devuelve (respuesta, herramientas usadas) o None si la pregunta necesita el modelo de IA."""
    words = _words(question)
    wset = set(words)
    if not words or wset & LLM_WORDS or len(words) > 25:
        return None
    content = [w for w in words if w not in FILLER and w not in INCIDENT_WORDS | DELAY_WORDS | STATUS_WORDS | TRAIN_WORDS]

    if wset & INCIDENT_WORDS and not content:
        return _incidents(tools)
    if wset & DELAY_WORDS and not content:
        return _most_delayed(tools)
    if not content and (wset & STATUS_WORDS or wset & TRAIN_WORDS or "red" in wset):
        return _status(tools)
    if content and (wset & TRAIN_WORDS or any(w.isdigit() for w in content)) and not wset & INCIDENT_WORDS:
        return _trains(tools, " ".join(content), only_delayed=bool(wset & DELAY_WORDS))
    return None


def _incidents(tools: NetworkTools) -> tuple[str, list[str]]:
    anomalies = tools.listar_anomalias()
    avisos = tools.incidencias_activas()
    lines = []
    total_an = anomalies.get("total", 0)
    if total_an:
        lines.append(f"Situaciones anómalas detectadas ahora: {total_an}. Las más relevantes:")
        lines += [f"- {a['titulo']}. {a['detalle']}" for a in anomalies["anomalias"][:5]]
    else:
        lines.append("Ahora mismo no se detectan situaciones anómalas en los trenes.")
    cerc = avisos.get("avisos_cercanias", [])
    if cerc:
        lines.append(f"\nAvisos de Cercanías activos: {avisos.get('total', len(cerc))}. Algunos:")
        lines += [f"- {a['nucleo']} ({', '.join(a['lineas']) or 'general'}): {a['texto'][:160]}" for a in cerc[:5]]
    lines.append("\nPara ver qué hacer en cada caso, pulsa «Analizar» en el panel de incidencias: "
                 "la IA lo explicará y propondrá acciones según los protocolos.")
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF) y Renfe Data (CC BY 4.0).")
    return "\n".join(lines), ["listar_anomalias", "incidencias_activas"]


def _most_delayed(tools: NetworkTools) -> tuple[str, list[str]]:
    trains = sorted(tools.storage.latest_trains(), key=lambda t: -t.delay_min)
    delayed = [t for t in trains if t.delay_min >= 5]
    if not delayed:
        return "Ahora mismo no hay trenes con retraso de 5 minutos o más.", ["resumen_red"]
    lines = [f"Hay {len(delayed)} trenes con 5 minutos o más de retraso. Los que más llevan:"]
    lines += [f"- {t.product} {t.train_code}: {t.origin} → {t.destination} (+{t.delay_min} min)" for t in delayed[:8]]
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF).")
    return "\n".join(lines), ["resumen_red"]


def _status(tools: NetworkTools) -> tuple[str, list[str]]:
    r = tools.resumen_red()
    if "error" in r:
        return r["error"], ["resumen_red"]
    an = tools.listar_anomalias()
    lines = [f"A las {_hhmm(r['datos_de'])} hay {r['trenes_en_circulacion']} trenes en circulación, "
             f"{r['trenes_con_retraso_relevante']} con retraso relevante y un retraso medio de {r['retraso_medio_min']} min."]
    if an.get("total"):
        lines.append(f"Se detectan {an['total']} situaciones anómalas. Las principales:")
        lines += [f"- {a['titulo']}" for a in an["anomalias"][:4]]
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF).")
    return "\n".join(lines), ["resumen_red", "listar_anomalias"]


def _trains(tools: NetworkTools, text: str, only_delayed: bool) -> tuple[str, list[str]]:
    res = tools.buscar_tren(text)
    found = [t for t in res["trenes"] if not only_delayed or t["retraso_min"] >= 5]
    if not found:
        extra = " con retraso" if only_delayed else ""
        return f"No he encontrado trenes{extra} en circulación que coincidan con «{text}».", ["buscar_tren"]
    total = res["total"] if not only_delayed else len(found)
    head = f"He encontrado {total} trenes{' con retraso' if only_delayed else ''} relacionados con «{text}»"
    head += ":" if total <= len(found) else f". Estos son los {len(found)} primeros:"
    return "\n".join([head, *map(_train_line, found), "Datos: RadarDeTrenes (Renfe y ADIF)."]), ["buscar_tren"]
