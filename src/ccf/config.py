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
    api_url: str = "http://localhost:8000"          # usada por el panel web
    grafana_url: str = "http://localhost:3000"
    llm_api_key: str = "ollama"  # Ollama ignora la clave, pero el cliente necesita una
    llm_model: str = "qwen3:8b"
    embed_model: str = "nomic-embed-text"
    llm_timeout_s: float = 120.0
    agent_max_steps: int = 5
    # qwen3 "piensa" en voz alta antes de responder; desactivarlo lo hace mucho más rápido en CPU
    llm_disable_thinking: bool = True
    docs_dir: str = "docs/protocolos"
    index_path: str = "data/rag_index.npz"


@lru_cache
def get_settings() -> Settings:
    return Settings()
