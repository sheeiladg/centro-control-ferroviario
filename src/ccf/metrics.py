"""Métricas del sistema en formato Prometheus.

Se definen aquí, en un único sitio, y se importan donde haga falta.
La API las expone en /metrics y Grafana las muestra.
"""
from prometheus_client import Counter, Gauge, Histogram

# Sistema
HTTP_REQUESTS = Counter("ccf_http_requests_total", "Peticiones HTTP", ["path", "status"])
HTTP_LATENCY = Histogram("ccf_http_latency_seconds", "Latencia HTTP", ["path"])
LLM_LATENCY = Histogram("ccf_llm_latency_seconds", "Latencia de cada llamada al modelo",
                        buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160))
LLM_TOKENS = Counter("ccf_llm_tokens_total", "Tokens consumidos", ["kind"])
LLM_ERRORS = Counter("ccf_llm_errors_total", "Errores al llamar al modelo")
AGENT_TOOL_CALLS = Counter("ccf_agent_tool_calls_total", "Herramientas usadas por los agentes", ["tool"])
GUARDRAIL_BLOCKS = Counter("ccf_guardrail_blocks_total", "Peticiones bloqueadas por guardrails", ["reason"])

# Dato de la red
TRAINS_ACTIVE = Gauge("ccf_trains_active", "Trenes en circulación en la última ingesta")
TRAINS_DELAYED = Gauge("ccf_trains_delayed", "Trenes con retraso por encima del umbral")
DELAY_AVG = Gauge("ccf_delay_avg_minutes", "Retraso medio de la red")
ANOMALIES_ACTIVE = Gauge("ccf_anomalies_active", "Anomalías detectadas", ["kind"])
INGEST_RUNS = Counter("ccf_ingest_runs_total", "Ejecuciones de la ingesta", ["result"])
INGEST_DISCARDED = Counter("ccf_ingest_discarded_total", "Registros descartados en limpieza")
DATA_AGE = Gauge("ccf_data_age_seconds", "Antigüedad del último dato bueno")
