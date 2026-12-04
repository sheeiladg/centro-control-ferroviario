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
from dataclasses import dataclass, field

from ccf import metrics
from ccf.agents.guardrails import check_input, clean_output
from ccf.agents.tools import NetworkTools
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
- Responde en español, de forma breve y clara.
"""

ASSISTANT_PROMPT = "Eres el asistente del centro de control ferroviario. Ayudas a la persona operadora a entender el estado de la red." + BASE_RULES

ANALYST_PROMPT = ("Eres el analista de alertas del centro de control ferroviario. Recibes una anomalía detectada "
                  "automáticamente. Explica en 2-3 frases qué está pasando y por qué es relevante, y propone "
                  "como máximo 4 acciones concretas basadas en los protocolos." + BASE_RULES)


@dataclass
class AgentResult:
    answer: str
    tools_used: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    blocked: bool = False


class Agent:
    def __init__(self, llm: LLM, tools: NetworkTools, system_prompt: str, allowed_tools: list[str] | None = None) -> None:
        s = get_settings()
        self.llm, self.tools, self.system_prompt = llm, tools, system_prompt
        self.max_steps = s.agent_max_steps
        registry = tools.registry()
        self.registry = {k: v for k, v in registry.items() if allowed_tools is None or k in allowed_tools}

    def run(self, question: str, history: list[dict] | None = None, context: str = "") -> AgentResult:
        verdict = check_input(question)
        if not verdict.allowed:
            return AgentResult(verdict.reply, blocked=True)

        self.tools.cited = []
        system = self.system_prompt + (f"\n\nEstado actual de la red (ya consultado, no hace falta pedirlo de nuevo):\n{context}" if context else "")
        messages = [{"role": "system", "content": system}, *(history or [])[-4:],
                    {"role": "user", "content": question}]
        schemas = [schema for schema, _ in self.registry.values()]
        used: list[str] = []

        for _ in range(self.max_steps):
            msg = self.llm.chat(messages, tools=schemas)
            calls = getattr(msg, "tool_calls", None) or []
            if not calls:
                return AgentResult(clean_output(msg.content, self.tools.cited), used, list(self.tools.cited))
            messages.append({"role": "assistant", "content": msg.content or "",
                             "tool_calls": [{"id": c.id, "type": "function",
                                             "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                            for c in calls]})
            for call in calls:
                result = self._execute(call.function.name, call.function.arguments)
                used.append(call.function.name)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result, ensure_ascii=False, default=str)})

        return AgentResult("He alcanzado el límite de pasos sin una respuesta clara. Reformula la pregunta, por favor.",
                           used, list(self.tools.cited))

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


def network_assistant(llm: LLM, tools: NetworkTools) -> Agent:
    return Agent(llm, tools, ASSISTANT_PROMPT)


def alert_analyst(llm: LLM, tools: NetworkTools) -> Agent:
    return Agent(llm, tools, ANALYST_PROMPT,
                 allowed_tools=["buscar_protocolo", "buscar_tren", "incidencias_activas"])


def explain_anomaly(agent: Agent, anomaly: Anomaly) -> AgentResult:
    return agent.run(f"Anomalía detectada ({anomaly.severity}): {anomaly.title}. {anomaly.detail}")


def network_context(tools: NetworkTools) -> str:
    """Resumen compacto de la red que se mete en las instrucciones del asistente.

    Así el modelo puede contestar las preguntas generales ("¿cómo va la red?")
    en UNA sola llamada, sin tener que pedir herramientas. En CPU cada llamada
    cuesta varios segundos, por lo que ahorrar llamadas es lo que más acelera.
    """
    resumen = tools.resumen_red()
    if "error" in resumen:
        return ""
    anomalias = tools.listar_anomalias()
    lineas = [f"Datos de {resumen['datos_de']}: {resumen['trenes_en_circulacion']} trenes, "
              f"{resumen['trenes_con_retraso_relevante']} con retraso relevante, retraso medio {resumen['retraso_medio_min']} min."]
    lineas += [f"- {a['gravedad']}: {a['titulo']}" for a in anomalias["anomalias"][:5]]
    return "\n".join(lineas)
