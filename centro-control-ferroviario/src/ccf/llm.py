"""Acceso al modelo de lenguaje.

Usamos la API "compatible con OpenAI", que ofrecen Ollama, OpenAI, Groq,
LM Studio y otros. Cambiar de proveedor = cambiar CCF_LLM_BASE_URL y
CCF_LLM_MODEL en el .env, sin tocar código.

Cada llamada registra latencia y tokens en `ccf.metrics` para el panel
de monitorización.
"""
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, Protocol

from openai import OpenAI

from ccf import metrics
from ccf.config import get_settings


class LLM(Protocol):
    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> Any: ...
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OpenAICompatibleLLM:
    def __init__(self) -> None:
        s = get_settings()
        self.model, self.embed_model = s.llm_model, s.embed_model
        self.reasoning_effort, self.max_tokens = s.llm_reasoning_effort, s.llm_max_tokens
        # max_retries=0: si el modelo no responde, se informa del error en vez de repetir la
        # llamada (con un modelo en CPU, 2 reintentos podían dejar una pregunta esperando 6 minutos).
        self.client = OpenAI(base_url=s.llm_base_url, api_key=s.llm_api_key,
                             timeout=s.llm_timeout_s, max_retries=0)
        # El tiempo se pasa como número: las versiones recientes de la librería openai usan
        # su propio cliente HTTP y rechazan un objeto httpx.Timeout.
        self.timeout_s = s.llm_timeout_s
        # Modelo local (Ollama) o en la nube: en la nube no hace falta precargarlo ni mantenerlo
        # "despierto", y hacerlo gastaría la cuota gratuita del proveedor.
        self.local = any(h in s.llm_base_url for h in ("localhost", "127.0.0.1", "host.docker.internal", ":11434"))
        if s.embed_base_url:
            self.embed_client = OpenAI(base_url=s.embed_base_url, api_key=s.embed_api_key,
                                       timeout=s.llm_timeout_s, max_retries=0)
        else:
            self.embed_client = self.client

    def _kwargs(self, messages: list[dict], tools: list[dict] | None, tool_choice: str | None = None) -> dict:
        kwargs = {"model": self.model, "messages": messages, "temperature": 0.1, "max_tokens": self.max_tokens}
        if self.reasoning_effort:
            kwargs["reasoning_effort"] = self.reasoning_effort
        if tools:
            kwargs["tools"] = tools
            if tool_choice:
                kwargs["tool_choice"] = tool_choice
        return kwargs

    def warmup(self, messages: list[dict] | None = None, tools: list[dict] | None = None) -> None:
        """Llamada mínima (1 token) para que Ollama cargue el modelo en memoria y lo mantenga.
        Si se le pasan las instrucciones y herramientas del agente, Ollama las deja ya procesadas."""
        kwargs = self._kwargs(messages or [{"role": "user", "content": "ok"}], tools)
        kwargs["max_tokens"] = 1
        self.client.chat.completions.create(**kwargs)

    def chat(self, messages: list[dict], tools: list[dict] | None = None, tool_choice: str | None = None):
        start = time.perf_counter()
        try:
            resp = self.client.chat.completions.create(**self._kwargs(messages, tools, tool_choice))
        except Exception:
            metrics.LLM_ERRORS.inc()
            raise
        finally:
            metrics.LLM_LATENCY.observe(time.perf_counter() - start)
        if resp.usage:
            metrics.LLM_TOKENS.labels("prompt").inc(resp.usage.prompt_tokens)
            metrics.LLM_TOKENS.labels("completion").inc(resp.usage.completion_tokens)
        return resp.choices[0].message

    def chat_stream(self, messages: list[dict], tools: list[dict] | None = None,
                    tool_choice: str | None = None) -> Iterator[tuple[str, Any]]:
        """Versión en streaming: va devolviendo ("token", texto) según se genera y termina con
        ("message", mensaje completo), igual que chat(). Así el panel puede mostrar la respuesta
        mientras se escribe, en lugar de esperar a que esté entera."""
        start = time.perf_counter()
        content, calls, n_chunks = [], {}, 0
        try:
            for chunk in self.client.chat.completions.create(**self._kwargs(messages, tools, tool_choice), stream=True):
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                n_chunks += 1
                if delta.content:
                    content.append(delta.content)
                    yield "token", delta.content
                for tc in delta.tool_calls or []:  # las llamadas a herramientas llegan troceadas
                    c = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                    c["id"] = tc.id or c["id"]
                    if tc.function:
                        c["name"] += tc.function.name or ""
                        c["arguments"] += tc.function.arguments or ""
        except Exception:
            metrics.LLM_ERRORS.inc()
            raise
        finally:
            metrics.LLM_LATENCY.observe(time.perf_counter() - start)
            metrics.LLM_TOKENS.labels("completion").inc(n_chunks)  # aproximado: un fragmento ≈ un token
        tool_calls = [SimpleNamespace(id=c["id"] or f"call_{i}", function=SimpleNamespace(name=c["name"], arguments=c["arguments"]))
                      for i, c in sorted(calls.items())]
        yield "message", SimpleNamespace(content="".join(content), tool_calls=tool_calls or None)

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = self.embed_client.embeddings.create(model=self.embed_model, input=texts)
        return [d.embedding for d in resp.data]
