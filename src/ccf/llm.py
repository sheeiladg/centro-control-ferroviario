"""Acceso al modelo de lenguaje.

Usamos la API "compatible con OpenAI", que ofrecen Ollama, OpenAI, Groq,
LM Studio y otros. Cambiar de proveedor = cambiar CCF_LLM_BASE_URL y
CCF_LLM_MODEL en el .env, sin tocar código.

Cada llamada registra latencia y tokens en `ccf.metrics` para el panel
de monitorización.
"""
import time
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
        self.client = OpenAI(base_url=s.llm_base_url, api_key=s.llm_api_key, timeout=s.llm_timeout_s)

    def chat(self, messages: list[dict], tools: list[dict] | None = None):
        start = time.perf_counter()
        try:
            kwargs = {"model": self.model, "messages": messages, "temperature": 0.1, "max_tokens": self.max_tokens}
            if self.reasoning_effort:
                kwargs["reasoning_effort"] = self.reasoning_effort
            if tools:
                kwargs["tools"] = tools
            resp = self.client.chat.completions.create(**kwargs)
        except Exception:
            metrics.LLM_ERRORS.inc()
            raise
        finally:
            metrics.LLM_LATENCY.observe(time.perf_counter() - start)
        if resp.usage:
            metrics.LLM_TOKENS.labels("prompt").inc(resp.usage.prompt_tokens)
            metrics.LLM_TOKENS.labels("completion").inc(resp.usage.completion_tokens)
        return resp.choices[0].message

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = self.client.embeddings.create(model=self.embed_model, input=texts)
        return [d.embedding for d in resp.data]
