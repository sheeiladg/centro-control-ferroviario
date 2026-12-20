"""Configuración centralizada.

Los valores se leen de variables de entorno (o de un fichero .env) para que
ninguna URL, ruta ni clave quede escrita dentro del código.
"""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CCF_", env_file=".env", extra="ignore")

    radar_base_url: str = "https://radardetrenes.com/api/v1"
    renfe_alerts_url: str = "https://gtfsrt.renfe.com/alerts.json"
    db_path: str = "data/red.db"
    ingest_interval_s: int = 60
    delay_alert_min: int = 15
    http_timeout_s: float = 15.0
    # Cualquier servidor compatible con la API de OpenAI. Por defecto, Ollama en local.
    llm_base_url: str = "http://localhost:11434/v1"
    grafana_url: str = "http://localhost:3000"
    llm_api_key: str = "ollama"  # Ollama ignora la clave, pero el cliente necesita una
    llm_model: str = "qwen3:4b"
    embed_model: str = "nomic-embed-text"  # "none" = sin vectores (búsqueda por palabras clave)
    # Los vectores del RAG pueden venir de otro servidor que el chat (p. ej. chat en Groq y
    # vectores en Ollama local). Vacío = el mismo servidor que el chat.
    embed_base_url: str = ""
    embed_api_key: str = "ollama"
    # En CPU, la primera pregunta puede tardar: Ollama carga el modelo (~5 GB) y lee todo el
    # contexto antes de escribir la primera palabra. 300 s deja margen para eso.
    llm_timeout_s: float = 300.0
    # Al arrancar la API se "despierta" el modelo y luego se le hace un ping cada N segundos
    # para que Ollama no lo descargue de memoria (lo hace tras 5 min sin uso). 0 = desactivado.
    llm_keepalive_s: int = 240
    # Preguntas de datos habituales (incidencias, trenes de una ciudad, retrasos, estado de la red)
    # se responden directamente con las herramientas, sin esperar al modelo. false = todo pasa por la IA.
    fast_answers: bool = True
    agent_max_steps: int = 4
    # Trenes «fantasma» que no se muestran: retraso inverosímil (min) o retraso y sin moverse N min. 0 = sin filtro.
    max_plausible_delay_min: int = 180
    frozen_train_minutes: int = 30
    stuck_delay_minutes: int = 60  # retraso ≥ 60 min idéntico durante 60 min: dato congelado
    # qwen3 "piensa" en voz alta antes de responder. En CPU eso multiplica el tiempo de respuesta.
    # "none" lo desactiva en Ollama; déjalo vacío si tu proveedor no admite reasoning_effort.
    llm_reasoning_effort: str = "none"
    llm_max_tokens: int = 500          # respuestas cortas = respuestas rápidas
    # ---- Publicación en Internet (un solo contenedor, p. ej. Render) ----
    # true = la API también descarga los datos cada CCF_INGEST_INTERVAL_S (sin servicio "ingest" aparte)
    ingest_in_api: bool = False
    # Límite de preguntas a la IA por visitante (IP) y minuto, y por día en total. 0 = sin límite.
    # Protege la cuota gratuita de Groq cuando la web es pública.
    chat_per_minute: int = 0
    chat_per_day: int = 0
    docs_dir: str = "docs/protocolos"
    index_path: str = "data/rag_index.npz"

    @property
    def embeddings_enabled(self) -> bool:
        return self.embed_model.strip().lower() not in ("", "none")


@lru_cache
def get_settings() -> Settings:
    return Settings()
