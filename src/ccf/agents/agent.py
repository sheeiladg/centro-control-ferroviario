"""Agentes del centro de control.

Un agente es un bucle sencillo:
  1. El modelo recibe las instrucciones, la pregunta y la lista de herramientas.
  2. Si pide usar una herramienta, la ejecutamos y le devolvemos el resultado.
  3. Repetimos hasta que responde sin pedir herramientas, o hasta llegar al
     máximo de pasos (guardrail contra bucles infinitos).

Hay dos agentes, que comparten el bucle pero tienen distinto papel:
- AsistenteRed: responde las preguntas de la persona operadora en el chat.
- AnalistaAlertas: para cada anomalía detectada, la explica y propone
  acciones según los protocolos.
"""
import json
import logging
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field

from ccf import metrics
from ccf.agents.fastpath import KNOWN, LLM_WORDS, quick_answer
from ccf.agents.guardrails import check_input, clean_output
from ccf.agents.tools import NetworkTools, _words
from ccf.analysis.anomalies import Anomaly
from ccf.config import get_settings
from ccf.llm import LLM

log = logging.getLogger("ccf.agent")

BASE_RULES = """
Reglas obligatorias:
- Solo hablas de la red ferroviaria española, su estado y sus protocolos. Si te preguntan otra cosa, dilo amablemente y no respondas.
- Usa las herramientas para obtener datos; nunca inventes trenes, cifras ni procedimientos.
- Si un dato no está disponible, dilo.
- Cuando recomiendes una actuación, consulta antes buscar_protocolo y cita la fuente así: (Fuente: documento › apartado).
- Tus recomendaciones son orientativas: la decisión final es siempre de la persona operadora.
- Responde en español, de forma breve y clara, en frases y, si hace falta, listas con guiones. No uses tablas.
- No repitas una herramienta con los mismos datos: si ya tienes el resultado, responde con él.
- Si preguntan por un tren concreto, por comparar trenes, por cómo evoluciona un retraso, por los trenes de alrededor,
  por una ciudad, por una línea o corredor (C-1, Madrid-Sevilla) o por los trenes más retrasados, usa la herramienta
  específica (buscar_tren, comparar_retraso, comparar_trenes, evolucion_tren, trenes_cercanos, estado_ciudad,
  estado_linea, comparar_ciudades,
  trenes_mas_retrasados con su filtro de tipo de servicio) aunque el resumen ya
  traiga datos: el panel muestra su resultado con mapa y gráficos.
- Si la pregunta se refiere a «ese tren», «el anterior» o similar, usa el número de tren que salió en la conversación.
"""

ASSISTANT_PROMPT = "Eres el asistente del centro de control ferroviario. Ayudas a la persona operadora a entender el estado de la red." + BASE_RULES

ANALYST_PROMPT = ("Eres el analista de alertas del centro de control ferroviario. Recibes una anomalía detectada "
                  "automáticamente. Explica en 2-3 frases qué está pasando y por qué es relevante, y propone "
                  "como máximo 4 acciones concretas basadas en los protocolos." + BASE_RULES)


STEP_LABELS = {
    "resumen_red": "Consultando el estado de la red",
    "listar_anomalias": "Revisando las anomalías detectadas",
    "buscar_tren": "Buscando el tren",
    "incidencias_activas": "Consultando incidencias y avisos",
    "buscar_protocolo": "Buscando en los procedimientos",
    "trenes_mas_retrasados": "Buscando los trenes con más retraso",
    "comparar_trenes": "Comparando los dos trenes",
    "comparar_ciudades": "Comparando las dos ciudades",
    "estado_linea": "Consultando la línea",
}


def _retry_wait(exc: Exception) -> float | None:
    """Segundos de espera antes de reintentar, o None si no merece la pena (clave mal, modelo caído...)."""
    name = type(exc).__name__
    if name == "RateLimitError":
        try:
            wait = float(exc.response.headers.get("retry-after", "0"))
        except (AttributeError, TypeError, ValueError):
            wait = 0.0
        return max(wait, 2.0) if wait <= 10 else None  # límite por minuto: se espera; por día, no
    if name in ("APIError", "BadRequestError", "InternalServerError", "UnprocessableEntityError"):
        return 0.5
    return None


class _ThinkFilter:
    """Oculta el razonamiento interno <think>...</think> si el modelo lo emite en streaming."""

    def __init__(self) -> None:
        self.buf, self.inside, self.decided = "", False, False

    def feed(self, text: str) -> str:
        if self.decided and not self.inside:
            return text
        self.buf += text
        if not self.decided:
            stripped = self.buf.lstrip()
            if not stripped:
                return ""
            if "<think>".startswith(stripped[:7]) and len(stripped) < 7:
                return ""  # aún no sabemos si empieza por <think>
            self.decided = True
            self.inside = stripped.startswith("<think>")
            if not self.inside:
                out, self.buf = self.buf, ""
                return out
        if "</think>" in self.buf:
            self.inside, out, self.buf = False, self.buf.split("</think>", 1)[1].lstrip(), ""
            return out
        return ""


@dataclass
class AgentResult:
    answer: str
    tools_used: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    blocked: bool = False
    direct: bool = False  # True = respondida con las herramientas, sin el modelo de IA
    ubicaciones: list[dict] = field(default_factory=list)  # trenes para el minimapa del chat
    serie: dict | None = None                             # evolución del retraso (minigráfica del chat)
    acciones: list[dict] = field(default_factory=list)     # botones de «siguiente paso»
    graficos: list[dict] = field(default_factory=list)     # gráficos de barras o de reparto


class Agent:
    def __init__(self, llm: LLM, tools: NetworkTools, system_prompt: str, allowed_tools: list[str] | None = None) -> None:
        s = get_settings()
        self.llm, self.tools, self.system_prompt = llm, tools, system_prompt
        self.max_steps = s.agent_max_steps
        registry = tools.registry()
        self.registry = {k: v for k, v in registry.items() if allowed_tools is None or k in allowed_tools}

    def tools_extras(self) -> dict:
        """Lo que las herramientas dejaron para el panel: minimapa, minigráfica y botones."""
        return {"ubicaciones": list(self.tools.located), "serie": self.tools.series, "acciones": list(self.tools.suggested),
                "graficos": list(self.tools.charts)}

    def run(self, question: str, history: list[dict] | None = None, context: str = "") -> AgentResult:
        """Ejecuta el agente y devuelve la respuesta completa."""
        result = AgentResult("No he podido generar una respuesta.")
        for event in self.run_stream(question, history, context):
            if event["type"] == "done":
                result = event["result"]
        return result

    def run_stream(self, question: str, history: list[dict] | None = None, context: str = "") -> Iterator[dict]:
        """Ejecuta el agente emitiendo eventos para el panel:
        {"type": "step", "text"}  → qué está haciendo (consultar datos, buscar en protocolos...)
        {"type": "token", "text"} → trozo de la respuesta final según se escribe
        {"type": "done", "result"} → AgentResult final (ya pasado por los guardrails de salida)
        """
        verdict = check_input(question)
        if not verdict.allowed:
            yield {"type": "done", "result": AgentResult(verdict.reply, blocked=True)}
            return

        # Las instrucciones (y la lista de herramientas) son SIEMPRE iguales: Ollama reutiliza
        # lo que ya ha leído de ellas y solo procesa lo nuevo. Los datos que cambian (contexto)
        # van junto a la pregunta, al final.
        user = f"{context}\n\nPregunta: {question}" if context else question
        messages = [{"role": "system", "content": self.system_prompt}, *(history or [])[-4:],
                    {"role": "user", "content": user}]
        schemas = [schema for schema, _ in self.registry.values()]
        used: list[str] = []

        for _ in range(self.max_steps):
            yield {"type": "step", "text": "Redactando la respuesta" if used else "Analizando la pregunta"}
            msg = None
            filt = _ThinkFilter()
            for kind, value in self._chat(messages, schemas):
                if kind == "token":
                    if text := filt.feed(value):
                        yield {"type": "token", "text": text}
                elif kind == "reset":  # se repite la llamada: lo escrito hasta ahora no vale
                    filt = _ThinkFilter()
                    yield {"type": "reset"}
                else:
                    msg = value
            calls = getattr(msg, "tool_calls", None) or []
            if not calls:
                sources = used_sources(msg.content, self.tools)
                answer = clean_output(msg.content, sources)
                yield {"type": "done", "result": AgentResult(answer, used, sources, **self.tools_extras())}
                return
            yield {"type": "reset"}  # lo que se haya escrito era un paso intermedio, no la respuesta
            messages.append({"role": "assistant", "content": msg.content or "",
                             "tool_calls": [{"id": c.id, "type": "function",
                                             "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                            for c in calls]})
            for call in calls:
                yield {"type": "step", "text": STEP_LABELS.get(call.function.name, f"Usando {call.function.name}")}
                result = self._execute(call.function.name, call.function.arguments)
                used.append(call.function.name)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result, ensure_ascii=False, default=str)})

        # Límite de pasos alcanzado: en vez de rendirnos, pedimos una respuesta final con lo
        # ya consultado y SIN permitir más herramientas (guardrail contra bucles).
        yield {"type": "step", "text": "Redactando la respuesta"}
        messages.append({"role": "user", "content": "Responde ya con la información que has consultado, sin usar más herramientas."})
        msg, filt = None, _ThinkFilter()
        try:
            for kind, value in self._chat(messages, schemas, force_answer=True):
                if kind == "token":
                    if text := filt.feed(value):
                        yield {"type": "token", "text": text}
                elif kind == "reset":  # se repite la llamada: lo escrito hasta ahora no vale
                    filt = _ThinkFilter()
                    yield {"type": "reset"}
                else:
                    msg = value
        except Exception:
            log.exception("Fallo en la respuesta final forzada")
        if msg is not None and (msg.content or "").strip() and not getattr(msg, "tool_calls", None):
            sources = used_sources(msg.content, self.tools)
            answer = clean_output(msg.content, sources)
        else:
            sources = list(self.tools.cited)
            answer = "He alcanzado el límite de pasos sin una respuesta clara. Reformula la pregunta, por favor."
        yield {"type": "done", "result": AgentResult(answer, used, sources, **self.tools_extras())}

    def _chat(self, messages: list[dict], schemas: list[dict], force_answer: bool = False) -> Iterator[tuple[str, object]]:
        """Usa streaming si el modelo lo ofrece; si no (p. ej. el modelo simulado de las pruebas), una llamada normal.

        Si el proveedor corta la respuesta con un error puntual (p. ej. Groq devuelve «tool_use_failed» cuando
        el modelo escribe mal una llamada a herramienta, o un límite por minuto que se libera en segundos),
        se repite UNA vez sin streaming antes de dar la pregunta por fallida."""
        choice = "none" if force_answer else None
        if not hasattr(self.llm, "chat_stream"):
            yield "message", self.llm.chat(messages, tools=schemas)
            return
        wrote = False
        try:
            for kind, value in self.llm.chat_stream(messages, tools=schemas, tool_choice=choice):
                wrote = wrote or kind == "token"
                yield kind, value
            return
        except Exception as exc:
            wait = _retry_wait(exc)
            if wait is None:
                raise
            log.warning("El modelo falló (%s: %s). Reintento en %.0f s sin streaming.", type(exc).__name__, exc, wait)
            if wrote:
                yield "reset", None
            time.sleep(wait)
        yield "message", self.llm.chat(messages, tools=schemas, tool_choice=choice)

    def _execute(self, name: str, raw_args: str) -> dict:
        if name not in self.registry:  # guardrail: herramienta no permitida
            metrics.GUARDRAIL_BLOCKS.labels("herramienta").inc()
            return {"error": f"La herramienta '{name}' no existe o no está permitida."}
        try:
            args = json.loads(raw_args or "{}")
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            return {"error": "Argumentos no válidos."}
        metrics.AGENT_TOOL_CALLS.labels(name).inc()
        try:
            return self.registry[name][1](**args)
        except TypeError:
            return {"error": "Argumentos no válidos para esta herramienta."}
        except Exception as exc:
            log.exception("Fallo en herramienta %s", name)
            return {"error": f"Fallo interno: {exc}"}


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", (text or "").lower()) if not unicodedata.combining(c))


def used_sources(answer: str, tools: NetworkTools) -> list[str]:
    """Fuentes que la IA ha usado de verdad, para mostrarlas en «Fuentes consultadas».

    - Las que buscó ella misma con la herramienta buscar_protocolo: cuentan siempre.
    - Las que se le pasaron de antemano en el contexto (network_context): solo si la respuesta
      las nombra (el documento o el apartado). Si no las nombra, no las ha usado.
    """
    text = _plain(answer)

    def named(citation: str) -> bool:
        doc, _, section = citation.partition(" › ")
        doc = _plain(doc).removesuffix(".md")
        return doc in text or doc.split("_", 1)[-1].replace("_", " ") in text or \
            (len(section) >= 8 and _plain(section) in text)

    return list(tools.cited) + [c for c in tools.preloaded if c not in tools.cited and named(c)]


def fast_result(tools: NetworkTools, question: str, history: list[dict] | None = None,
                fallback: bool = False) -> AgentResult | None:
    """Respuesta directa con las herramientas (sin modelo) si la pregunta es una consulta de datos clara.
    Con fallback=True es el plan B cuando el modelo falla o se agota la cuota: responde lo que pueda."""
    if not (get_settings().fast_answers or fallback) or not check_input(question).allowed:
        return None  # las preguntas bloqueadas las gestiona el agente con su mensaje habitual
    asks_protocol = fallback and bool(set(_words(question)) & LLM_WORDS)
    found = None if asks_protocol else quick_answer(tools, question, history, strict=not fallback)
    if found is None and fallback and not asks_protocol:  # plan B: se queda con las palabras que entiende («... por la lluvia» → sin «lluvia»)
        known = " ".join(w for w in _words(question) if w in KNOWN or w.isdigit())
        found = quick_answer(tools, known, history, strict=False) if known else None
    if found is None and fallback:  # plan B para preguntas de protocolo: los fragmentos del RAG, con su cita
        res = tools.buscar_protocolo(question)["resultados"]
        if isinstance(res, list) and res:
            text = "\n\n".join(f"Según {r['fuente']}:\n{r['texto'][:500]}" for r in res)
            return AgentResult("La IA no está disponible en este momento. Esto es lo que dicen los procedimientos "
                               "más relacionados con tu pregunta:\n\n" + text, ["buscar_protocolo"],
                               list(tools.cited), direct=True)
    if found is None:
        return None
    answer, used = found
    if fallback:
        answer = "La IA no está disponible en este momento, así que te respondo directamente con los datos:\n" + answer
    for name in used:
        metrics.AGENT_TOOL_CALLS.labels(name).inc()
    return AgentResult(answer, used, [], direct=True, ubicaciones=list(tools.located), serie=tools.series,
                       acciones=list(tools.suggested), graficos=list(tools.charts))


def network_assistant(llm: LLM, tools: NetworkTools) -> Agent:
    return Agent(llm, tools, ASSISTANT_PROMPT)


def alert_analyst(llm: LLM, tools: NetworkTools) -> Agent:
    return Agent(llm, tools, ANALYST_PROMPT,
                 allowed_tools=["buscar_protocolo", "buscar_tren", "incidencias_activas", "trenes_cercanos",
                                "evolucion_tren", "comparar_retraso", "trenes_mas_retrasados"])


def anomaly_question(anomaly: Anomaly) -> str:
    return f"Anomalía detectada ({anomaly.severity}): {anomaly.title}. {anomaly.detail}"


def explain_anomaly(agent: Agent, anomaly: Anomaly) -> AgentResult:
    q = anomaly_question(anomaly)
    return agent.run(q, context=network_context(agent.tools, q))


def network_context(tools: NetworkTools, question: str = "") -> str:
    """Contexto precargado que se mete en las instrucciones del agente.

    Incluye un resumen de la red, las anomalías y los fragmentos de protocolo más
    parecidos a la pregunta. Así el modelo puede contestar la mayoría de preguntas
    en UNA sola llamada, sin pedir herramientas. En CPU cada llamada cuesta varios
    segundos, por lo que ahorrar llamadas es lo que más acelera.
    """
    tools.cited, tools.preloaded = [], []
    partes = []
    resumen = tools.resumen_red()
    if "error" not in resumen:
        anomalias = tools.listar_anomalias()
        top = tools.trenes_mas_retrasados(5)["mas_retrasados"]
        lineas = [f"Datos de {resumen['datos_de']}: {resumen['trenes_en_circulacion']} trenes, "
                  f"{resumen['trenes_con_retraso_relevante']} con retraso relevante, retraso medio {resumen['retraso_medio_min']} min."]
        lineas += [f"- {a['gravedad']}: {a['titulo']}. {a['detalle']}" for a in anomalias["anomalias"][:3]]
        if top:
            lineas.append("Trenes con más retraso: " + "; ".join(
                f"{t['producto']} {t['codigo']} {t['recorrido']} +{t['retraso_min']} min" for t in top))
        partes.append("Estado actual de la red (ya consultado):\n" + "\n".join(lineas))
    # El contexto precargado no debe dejar gráficos ni mapas: solo los ponen las herramientas que use el agente
    tools.charts, tools.located, tools.suggested = [], [], []
    # Los fragmentos de protocolo solo se añaden cuando la pregunta pide criterio o procedimientos
    # (o es una anomalía a analizar): menos texto que leer = respuesta antes.
    words = set(_words(question))
    if question and (words & LLM_WORDS or words & {"anomalia", "retraso", "incidencia", "averia"}):
        res = tools.buscar_protocolo(question)["resultados"]
        if isinstance(res, list) and res:
            frag = "\n\n".join(f"[{r['fuente']}]\n{r['texto'][:450]}" for r in res)
            partes.append("Fragmentos de procedimientos relacionados (cítalos si los usas):\n" + frag)
        # Se le dan a leer, pero no cuentan como «consultados» salvo que la respuesta los use (used_sources)
        tools.preloaded, tools.cited = list(tools.cited), []
    return "\n\n".join(partes)
