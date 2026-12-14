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
import re
from datetime import datetime

from ccf.agents.geo import describe
from ccf.agents.tools import STOPWORDS, NetworkTools, _words
from ccf.analysis.anomalies import detect_all

INCIDENT_WORDS = {"incidencia", "incidencias", "aviso", "avisos", "alerta", "alertas", "anomalia", "anomalias",
                  "averia", "averias"}
DELAY_WORDS = {"retraso", "retrasos", "retrasado", "retrasados", "retrasada", "retrasadas", "demora", "demoras"}
STATUS_WORDS = {"estado", "resumen", "situacion"}
# «¿Dónde está el tren 04151?», «¿a qué altura va?»
TREND_WORDS = {"recuperando", "recupera", "recuperar", "perdiendo", "pierde", "evolucion", "evoluciona", "tendencia",
               "empeorando", "empeora", "mejorando", "aumentando", "aumenta", "bajando", "subiendo"}
NORMAL_WORDS = {"normal", "habitual", "comparado", "compara", "comparar", "comparacion", "anormal", "raro", "anomalo"}
NEAR_WORDS = {"cerca", "cercanos", "cercano", "cercanas", "alrededor", "vecinos", "rodean"}
LOCATION_TRIGGERS = {"donde", "altura", "ubicacion", "ubicado", "situado", "localiza", "localizacion", "posicion"}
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
    nxt = f", próxima parada: {t['proxima_estacion']}" if t.get("proxima_estacion") else ""
    return f"- {t['producto']} {t['codigo']}: {t['origen']} → {t['destino']} ({_status_label(t['retraso_min'])}{nxt})"


def _hhmm(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%H:%M") if iso else ""
    except ValueError:
        return ""


def quick_answer(tools: NetworkTools, question: str, history: list[dict] | None = None) -> tuple[str, list[str]] | None:
    """Devuelve (respuesta, herramientas usadas) o None si la pregunta necesita el modelo de IA."""
    words = _words(question)
    wset = set(words)
    if not words or wset & LLM_WORDS or len(words) > 25:
        return None
    # Preguntas sobre un tren concreto (el número va en la pregunta o salió antes en la conversación)
    if wset & TREND_WORDS:
        return _about_train(tools, words, history or [], _trend)
    if wset & NORMAL_WORDS:
        return _about_train(tools, words, history or [], _compare)
    if wset & NEAR_WORDS:
        return _about_train(tools, words, history or [], _nearby)
    if wset & LOCATION_TRIGGERS:
        return _location(tools, words, history or [])
    content = [w for w in words if w not in FILLER and w not in INCIDENT_WORDS | DELAY_WORDS | STATUS_WORDS | TRAIN_WORDS]

    if wset & INCIDENT_WORDS and not content:
        return _incidents(tools)
    if wset & DELAY_WORDS and not content:
        return _most_delayed(tools)
    if not content and (wset & STATUS_WORDS or wset & TRAIN_WORDS or "red" in wset):
        return _status(tools)
    # «¿Cómo está Valencia?», «situación en Sevilla»
    if content and not any(w.isdigit() for w in content) and wset & (STATUS_WORDS | {"como"}) \
            and not wset & (TRAIN_WORDS | INCIDENT_WORDS | DELAY_WORDS):
        return _city(tools, " ".join(content))
    if content and (wset & TRAIN_WORDS or any(w.isdigit() for w in content)) and not wset & INCIDENT_WORDS:
        return _trains(tools, " ".join(content), only_delayed=bool(wset & DELAY_WORDS))
    return None


# Avisos de accesibilidad (ascensores, escaleras mecánicas...): no afectan a la circulación de los trenes
ACCESS_RE = re.compile(r"ascensor|escalera|mec[aá]nica|accesibilidad|rampa|plataforma elevadora|salvaescaleras", re.I)


def _n(n: int, singular: str, plural: str) -> str:
    """«1 tren», «3 trenes»."""
    return f"{n} {singular if n == 1 else plural}"


def _incidents(tools: NetworkTools) -> tuple[str, list[str]]:
    trains = {t.id: t for t in tools.storage.latest_trains()}
    anomalies = detect_all(list(trains.values()), tools.threshold, tools._service_alerts())
    lines = []
    # 1) Primero, lo que afecta a los trenes: retrasos anómalos y retrasos en cadena, con los trenes por su nombre
    train_anoms = [a for a in anomalies if a.train_ids]
    if train_anoms:
        lines.append(f"Incidencias que afectan a trenes ahora: {len(train_anoms)}.")
        for a in train_anoms[:5]:
            affected = sorted((trains[i] for i in a.train_ids if i in trains), key=lambda t: -t.delay_min)
            if len(affected) == 1:
                t = affected[0]
                lines.append(f"- {a.title}. Recorrido: {t.origin} → {t.destination}.")
                continue
            names = ", ".join(f"{t.product} {t.train_code} (+{t.delay_min} min)" for t in affected[:4])
            more = f" y {len(affected) - 4} más" if len(affected) > 4 else ""
            lines.append(f"- {a.title}." + (f" Trenes: {names}{more}." if names else ""))
    else:
        worst = sorted((t for t in trains.values() if t.delay_min >= tools.threshold), key=lambda t: -t.delay_min)
        if worst:
            lines.append(f"No hay situaciones anómalas, pero {_n(len(worst), 'tren lleva', 'trenes llevan')} "
                         f"{tools.threshold} minutos o más de retraso:")
            lines += [f"- {t.product} {t.train_code}: {t.origin} → {t.destination} (+{t.delay_min} min)" for t in worst[:5]]
        else:
            lines.append("Ahora mismo no hay incidencias que afecten a los trenes.")
    # 2) Después, los avisos de Cercanías que afectan al servicio (sin los de ascensores y escaleras)
    avisos = tools.incidencias_activas().get("avisos_cercanias", [])
    service = [a for a in avisos if not ACCESS_RE.search(a["texto"])]
    skipped = len(avisos) - len(service)
    if service:
        lines.append(f"\nAvisos de Cercanías que afectan al servicio: {len(service)}.")
        lines += [f"- {a['nucleo']} ({', '.join(a['lineas']) or 'general'}): {a['texto'][:160]}" for a in service[:4]]
    if skipped:
        lines.append(f"(No incluyo {_n(skipped, 'aviso', 'avisos')} de ascensores o escaleras, que no afectan a la circulación.)")
    lines.append("\nPara ver qué hacer en cada caso, pulsa «Analizar» en la lista de incidencias: "
                 "la IA lo explicará y propondrá acciones según los protocolos.")
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF) y Renfe Data (CC BY 4.0).")
    return "\n".join(lines), ["listar_anomalias", "incidencias_activas"]


def _train_code(words: list[str], history: list[dict]) -> str | None:
    """Número de tren de la pregunta o, si no lo hay, el último nombrado en la conversación."""
    codes = [w for w in words if w.isdigit() and len(w) >= 3]
    if codes:
        return codes[0]
    for turn in reversed(history[-4:]):
        found = re.findall(r"\b\d{4,5}\b", turn.get("content", ""))
        if found:
            return found[0]
    return None


CHIP_OF = {"_trend": "¿Recupera tiempo?", "_compare": "¿Es normal su retraso?", "_nearby": "Trenes cercanos"}


def _about_train(tools: NetworkTools, words: list[str], history: list[dict], fn) -> tuple[str, list[str]] | None:
    code = _train_code(words, history)
    if not code or not tools._find(code):
        return None
    result = fn(tools, code)
    # no proponer como siguiente paso la pregunta que se acaba de responder
    tools.suggested = [a for a in tools.suggested if a["texto"] != CHIP_OF.get(fn.__name__)]
    return result


def _trend(tools: NetworkTools, code: str) -> tuple[str, list[str]]:
    r = tools.evolucion_tren(code)
    if "nota" in r:
        text = f"{r['tren']} lleva ahora {r['retraso_actual_min']} min de retraso. {r['nota']}"
    else:
        verb = {"perdiendo tiempo": "va perdiendo tiempo", "recuperando tiempo": "está recuperando tiempo",
                "estable": "mantiene un retraso estable"}[r["tendencia"]]
        text = (f"El {r['tren']} ({r['recorrido']}) {verb}: hace {r['minutos_observados']} min llevaba "
                f"{r['retraso_inicial_min']} min de retraso y ahora lleva {r['retraso_actual_min']} min "
                f"({'+' if r['cambio_min'] >= 0 else ''}{r['cambio_min']} min). El máximo en este tiempo ha sido "
                f"{r['maximo_min']} min.")
    return text + "\nDatos: RadarDeTrenes (Renfe y ADIF).", ["evolucion_tren"]


def _compare(tools: NetworkTools, code: str) -> tuple[str, list[str]]:
    r = tools.comparar_retraso(code)
    parts = [f"El {r['tren']} lleva {r['retraso_min']} min de retraso."]
    if "valoracion" in r:
        head = (f"Comparado con los otros {r['trenes_mismo_tipo']} {r['producto']} en circulación "
                f"(mediana {r['mediana_mismo_tipo_min']:g} min), ")
        if r["valoracion"] == "habitual":
            extra = (f" Ojo: los {r['producto']} van en general con bastante retraso ahora mismo."
                     if r["mediana_mismo_tipo_min"] >= 10 else "")
            parts.append(head + "su retraso está dentro de lo habitual." + extra)
        else:
            parts.append(head + f"su retraso es {r['valoracion']}: va peor que el {r['porcentaje_que_va_mejor']} % de ellos.")
    else:
        parts.append(f"Hay muy pocos {r['producto']} en circulación para compararlo.")
    if "corredor" in r and r["trenes_corredor"] != r.get("trenes_mismo_tipo"):
        med = r["mediana_corredor_min"]
        hint = " Todo el corredor va con retraso: puede ser un problema de la línea, no del tren." if med >= 10 else ""
        parts.append(f"En su corredor ({r['corredor']}), los otros {r['trenes_corredor']} trenes van con una "
                     f"mediana de {med:g} min.{hint}")
    return " ".join(parts) + "\nDatos: RadarDeTrenes (Renfe y ADIF).", ["comparar_retraso"]


def _nearby(tools: NetworkTools, code: str) -> tuple[str, list[str]]:
    r = tools.trenes_cercanos(code)
    lines = [f"Alrededor del {r['tren']} (+{r['retraso_min']} min), en un radio de {r['radio_km']:g} km, hay "
             f"{_n(r['trenes_cerca'], 'tren', 'trenes')}"
             + (f", {r['con_retraso']} con 5 min o más de retraso (media de la zona: {r['retraso_medio_zona_min']} min)."
                if r["trenes_cerca"] else ".")]
    lines += [f"- {c['tren']}: a {c['distancia_km']} km, {_status_label(c['retraso_min'])}" for c in r["cercanos"]]
    lines.append(f"Conclusión: {r['valoracion']}.")
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF).")
    return "\n".join(lines), ["trenes_cercanos"]


def _city(tools: NetworkTools, city: str) -> tuple[str, list[str]] | None:
    r = tools.estado_ciudad(city)
    if "error" in r:
        return None
    lines = [f"En {city.title()} hay ahora {_n(r['trenes'], 'tren', 'trenes')} que salen, llegan o paran allí"
             + (f": {r['con_retraso']} con 5 min o más de retraso (retraso medio {r['retraso_medio_min']} min)." if r["trenes"] else ".")]
    if r["mas_retrasados"]:
        lines.append("Los que más retraso llevan:")
        lines += [f"- {x['tren']}: {x['recorrido']} (+{x['retraso_min']} min)" for x in r["mas_retrasados"]]
    if r["total_avisos"]:
        lines.append(f"Avisos de Cercanías en la zona: {r['total_avisos']}.")
        lines += [f"- {a}" for a in r["avisos_cercanias"]]
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF) y Renfe Data (CC BY 4.0).")
    return "\n".join(lines), ["estado_ciudad"]


def _location(tools: NetworkTools, words: list[str], history: list[dict]) -> tuple[str, list[str]] | None:
    """¿Dónde está un tren? Toma el número de la pregunta o, si no lo hay («¿a qué altura va el tren?»),
    el último tren nombrado en la conversación."""
    codes = [w for w in words if w.isdigit() and len(w) >= 3]
    if not codes:
        for turn in reversed(history[-4:]):
            codes = re.findall(r"\b\d{4,5}\b", turn.get("content", ""))
            if codes:
                codes = codes[:1]
                break
    if not codes:
        return None  # no sabemos de qué tren habla: que lo resuelva el modelo
    lines, found = [], []
    for code in codes[:3]:
        hits = [t for t in tools.storage.latest_trains() if t.train_code.lstrip("0") == code.lstrip("0")]
        found += hits[:1]
        for t in hits[:1]:
            nxt = f" Su próxima parada es {t.next_station}." if t.next_station else ""
            lines.append(f"El {t.product} {t.train_code} ({t.origin} → {t.destination}) está ahora "
                         f"{describe(t.latitude, t.longitude)} (coordenadas {t.latitude:.3f}, {t.longitude:.3f}).{nxt} "
                         f"Va {_status_label(t.delay_min) if t.delay_min < 5 else f'con {t.delay_min} min de retraso'}.")
    if not lines:
        return None
    tools.locate(found)
    lines.append("La ubicación es aproximada: es la última posición recibida, medida en línea recta.")
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF).")
    return "\n".join(lines), ["buscar_tren"]


def _most_delayed(tools: NetworkTools) -> tuple[str, list[str]]:
    trains = sorted(tools.storage.latest_trains(), key=lambda t: -t.delay_min)
    delayed = [t for t in trains if t.delay_min >= 5]
    if not delayed:
        return "Ahora mismo no hay trenes con retraso de 5 minutos o más.", ["resumen_red"]
    lines = [f"Hay {_n(len(delayed), 'tren', 'trenes')} con 5 minutos o más de retraso. " + ("Los que más llevan:" if len(delayed) > 1 else "Es este:")]
    lines += [f"- {t.product} {t.train_code}: {t.origin} → {t.destination} (+{t.delay_min} min)" for t in delayed[:8]]
    tools.train_bars(delayed[:10], "Trenes con más retraso ahora (min)")
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF).")
    return "\n".join(lines), ["resumen_red"]


def _status(tools: NetworkTools) -> tuple[str, list[str]]:
    r = tools.resumen_red()
    if "error" in r:
        return r["error"], ["resumen_red"]
    an = tools.listar_anomalias()
    lines = [f"A las {_hhmm(r['datos_de'])} hay {_n(r['trenes_en_circulacion'], 'tren', 'trenes')} en circulación, "
             f"{r['trenes_con_retraso_relevante']} con retraso relevante y un retraso medio de {r['retraso_medio_min']} min."]
    if an.get("total"):
        lines.append(f"Se detectan {_n(an['total'], 'situación anómala', 'situaciones anómalas')}. "
                     + ("Las principales:" if an["total"] > 1 else "Es esta:"))
        lines += [f"- {a['titulo']}" for a in an["anomalias"][:4]]
    lines.append("Datos: RadarDeTrenes (Renfe y ADIF).")
    return "\n".join(lines), ["resumen_red", "listar_anomalias"]


def _trains(tools: NetworkTools, text: str, only_delayed: bool) -> tuple[str, list[str]] | None:
    res = tools.buscar_tren(text)
    found = [t for t in res["trenes"] if not only_delayed or t["retraso_min"] >= 5]
    if not found:
        # Sin coincidencias: seguramente no es una búsqueda (p. ej. «¿a qué altura está el tren?», que
        # se refiere a un tren de la conversación). Mejor que lo responda el modelo, que ve el historial.
        return None
    total = res["total"] if not only_delayed else len(found)
    head = f"He encontrado {_n(total, 'tren', 'trenes')}{' con retraso' if only_delayed else ''} " \
           f"{'relacionado' if total == 1 else 'relacionados'} con «{text}»"
    head += ":" if total <= len(found) else f". Estos son los {len(found)} primeros:"
    return "\n".join([head, *map(_train_line, found), "Datos: RadarDeTrenes (Renfe y ADIF)."]), ["buscar_tren"]
