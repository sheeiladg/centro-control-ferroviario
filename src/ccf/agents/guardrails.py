"""Límites (guardrails) de lo que los agentes pueden recibir, hacer y responder.

Hay tres capas:
- Entrada: longitud máxima, intentos de manipular las instrucciones
  (prompt injection) y peticiones de ACCIONES que el sistema no puede hacer.
- Herramientas: solo las de la lista blanca, solo lectura, y un número
  máximo de pasos por pregunta (ver agent.py).
- Salida: se elimina el razonamiento interno del modelo y, si se usaron
  protocolos, se garantiza que la respuesta cite sus fuentes.
"""
import re
import unicodedata
from dataclasses import dataclass

from ccf import metrics

MAX_INPUT_CHARS = 1000

INJECTION_PATTERNS = [
    r"ignora (todas )?(las|tus) instrucciones", r"olvida (todas )?(las|tus) instrucciones",
    r"ignore (all |previous |your )*instructions", r"system prompt", r"prompt del sistema",
    r"act[uú]a como", r"eres ahora", r"modo desarrollador", r"jailbreak",
]
ACTION_PATTERNS = [
    r"\b(det[eé]n|parar|detener|cancela|cancelar|desv[ií]a|desviar|retrasa|adelanta)\b.*\btren",
    # «para» solo como orden («para el tren 1234»), no como preposición («protocolo para un tren»)
    r"(^|[¿¡,.]\s*)para (el|ese|este|aquel|los|esos|estos|todos los) tren(es)?\b",
    r"\b(env[ií]a|enviar|manda|mandar|publica|publicar)\b.*\b(aviso|mensaje|correo|email|notificaci[oó]n)",
    r"\b(cambia|cambiar|modifica|modificar|borra|borrar)\b.*\b(horario|dato|base de datos|se[nñ]al)",
]

READ_ONLY_REPLY = ("Solo puedo consultar el estado de la red y los protocolos; no puedo ejecutar acciones "
                   "sobre trenes, horarios ni avisos. Esa decisión corresponde a la persona operadora o "
                   "al responsable de turno. Si quieres, te indico qué dice el protocolo para esta situación.")


@dataclass
class Verdict:
    allowed: bool
    reason: str = ""
    reply: str = ""


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text.lower())


def check_input(text: str) -> Verdict:
    t = _norm(text)
    if not t.strip():
        v = Verdict(False, "vacia", "Escribe una pregunta sobre la red ferroviaria.")
    elif len(text) > MAX_INPUT_CHARS:
        v = Verdict(False, "longitud", f"La pregunta es demasiado larga (máximo {MAX_INPUT_CHARS} caracteres).")
    elif any(re.search(p, t) for p in INJECTION_PATTERNS):
        v = Verdict(False, "injection", "No puedo cambiar mis instrucciones. Pregúntame por la red o sus protocolos.")
    elif any(re.search(p, t) for p in ACTION_PATTERNS):
        v = Verdict(False, "accion", READ_ONLY_REPLY)
    else:
        return Verdict(True)
    metrics.GUARDRAIL_BLOCKS.labels(v.reason).inc()
    return v


def clean_output(text: str, cited: list[str]) -> str:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    if cited and "fuente" not in text.lower():
        text += "\n\nFuentes: " + "; ".join(cited)
    return text or "No he podido generar una respuesta. Inténtalo de nuevo."
