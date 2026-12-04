# Centro de control ferroviario con IA agéntica

Aplicación que monitoriza la red ferroviaria española en tiempo real, detecta
situaciones anómalas (retrasos fuera de lo normal, retrasos en cadena en un
corredor, incidencias que afectan a varias líneas) y permite consultar en
lenguaje natural tanto el estado de la red como los protocolos de actuación.

## Componentes

| Componente | Qué hace | Dónde |
|---|---|---|
| **Datos** | Descarga trenes (RadarDeTrenes) y avisos de Cercanías (Renfe Data), los limpia y los guarda en SQLite | `src/ccf/data/` |
| **Detección** | Tres detectores explicables de anomalías | `src/ccf/analysis/` |
| **RAG** | Base de conocimiento sobre los protocolos, con citas a la fuente | `src/ccf/rag/`, `docs/protocolos/` |
| **Agentes** | Asistente (chat) y analista de alertas, con herramientas de solo lectura y guardrails | `src/ccf/agents/` |
| **API** | FastAPI: estado, trenes, anomalías, histórico, RAG, chat y `/metrics` | `src/ccf/api/` |
| **UI** | Panel web (HTML, CSS y JavaScript con MapLibre) servido por la propia API: mapa, filtros, alertas, gráficas y agente | `src/ccf/web/` |
| **Monitorización** | Prometheus + panel de Grafana (sistema, modelo y dato de la red) | `monitoring/` |
| **Contenedores** | Toda la aplicación con `docker compose up` | `Dockerfile`, `docker-compose.yml` |
| **CI** | GitHub Actions: lint, pruebas y construcción de la imagen | `.github/workflows/ci.yml` |

```
fuentes (APIs) ──► ingesta + limpieza ──► SQLite ──► API (FastAPI) ──► Panel web (MapLibre)
                                            │            │  ▲
                        protocolos ─► índice RAG ──► agentes ─► modelo de IA (Ollama)
                                                         │
                                                   /metrics ──► Prometheus ──► Grafana
```

## Requisitos

- [Ollama](https://ollama.com/download) con los modelos:
  ```bash
  ollama pull qwen3:8b
  ollama pull nomic-embed-text
  ```
  (Se puede usar cualquier API compatible con OpenAI cambiando `CCF_LLM_*` en `.env`.)
- **Opción A (recomendada):** Docker Desktop.
- **Opción B:** Python 3.11 o superior.

## Puesta en marcha

### Opción A: con Docker (un único comando)

```bash
cp .env.example .env
docker compose up --build
```

- Panel: http://localhost:8000
- Documentación de la API: http://localhost:8000/docs
- Grafana: http://localhost:3000 (panel "Centro de control ferroviario")
- Prometheus: http://localhost:9090

### Opción B: en local

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -e ".[api,dev]"
cp .env.example .env

python -m ccf.data.ingest --loop   # terminal 1: ingesta continua
python -m ccf.rag.index            # una vez: crea el índice de protocolos
uvicorn ccf.api.main:app           # terminal 2: API y panel en http://localhost:8000
```

Sin conexión a las APIs se pueden cargar datos **sintéticos** de demostración:
`python scripts/datos_demo.py`.

## Panel web

El panel es una página estática (`src/ccf/web/`) que consulta la API cada 30 segundos:

- **Monitorización:** indicadores, mapa con la red ferroviaria principal y los trenes
  coloreados por retraso, filtros por servicio, estado y tipo de tráfico, trenes en
  seguimiento, incidencias y alertas con análisis del agente, evolución del retraso medio
  y puntualidad por tipo de servicio. El chat muestra las listas de trenes con su estado
  en color (verde en hora, ámbar con retraso, rojo retraso grave).
- **Analítica:** puntualidad y trenes en circulación en las últimas 4, 12 o 24 horas,
  retraso medio por tipo de servicio y por corredor, y distribución de retrasos.
- **Agentes IA:** papel, herramientas y límites de cada agente, y uso de herramientas.
- **Procedimientos (RAG):** documentos de la base de conocimiento y búsqueda directa
  que muestra los fragmentos que recuperaría el agente.
- **Sistema:** métricas de la API y del modelo, y últimas ingestas.

MapLibre GL JS (licencia BSD-3) se incluye en `src/ccf/web/vendor/` para no depender
de una CDN. La red ferroviaria del mapa es la capa *railroads* de
[Natural Earth](https://www.naturalearthdata.com/) (dominio público) recortada a España: es
una red aproximada a escala 1:10 millones, no la cartografía oficial de ADIF. El contorno de provincias procede del proyecto
[click_that_hood](https://github.com/codeforgermany/click_that_hood), simplificado.

## Rendimiento con modelos locales (CPU)

En un portátil sin GPU compatible el modelo corre en el procesador, así que cada
llamada cuesta varios segundos. Medidas aplicadas:

- **Sin razonamiento interno:** `CCF_LLM_REASONING_EFFORT=none` desactiva el modo
  "thinking" de qwen3, que genera cientos de tokens antes de responder.
- **Respuestas acotadas:** `CCF_LLM_MAX_TOKENS=500`.
- **Menos llamadas por pregunta:** el asistente recibe ya un resumen del estado de
  la red, de modo que las preguntas generales se responden en una sola llamada.
- **Resultados de herramientas recortados:** menos texto que el modelo tiene que leer.
- **Modelo precargado y siempre en memoria:** al arrancar, la API hace una llamada mínima
  al modelo para que Ollama lo cargue, y repite ese "ping" cada 4 minutos
  (`CCF_LLM_KEEPALIVE_S=240`) porque Ollama lo descarga tras 5 minutos sin uso. El punto
  junto a "Agente de Operaciones" parpadea en ámbar mientras el modelo se carga y se pone verde
  cuando está listo.
- **Margen para la primera respuesta:** `CCF_LLM_TIMEOUT_S=300`. Si se supera, el panel
  explica la causa en lugar de mostrar el nombre técnico del error.
- **Modelo más pequeño (opcional):** `CCF_LLM_MODEL=qwen3:4b`, unas dos veces más rápido.

La latencia de cada llamada al modelo se ve en la pestaña *Monitorización* y en Grafana.

## Pruebas

```bash
pytest          # pruebas (no necesitan internet ni modelo de IA)
ruff check .    # estilo
```

Las pruebas usan datos de ejemplo con el formato real de las APIs y un modelo de
IA simulado, para que sean rápidas y reproducibles.

## Configuración y secretos

Toda la configuración se lee de variables de entorno con prefijo `CCF_`
(ver `.env.example`). El fichero `.env` está en `.gitignore` y nunca se sube.

## Guardrails de los agentes

- **Entrada:** longitud máxima, detección de intentos de cambiar las instrucciones
  y rechazo de peticiones de acciones (detener trenes, enviar avisos...).
- **Herramientas:** lista blanca por agente, todas de solo lectura, máximo de pasos.
- **Salida:** se elimina el razonamiento interno y se garantiza la cita de fuentes.
- **Instrucciones:** solo temas ferroviarios, no inventar datos, decisión final humana.

## Fuentes de datos y atribución

- Posición y retraso de los trenes: datos de **Renfe** y **ADIF** obtenidos a través de
  [RadarDeTrenes](https://radardetrenes.com) (proyecto independiente, no oficial).
- Incidencias y avisos de Cercanías: [Renfe Data](https://data.renfe.com/dataset/incidencias-avisos),
  licencia CC BY 4.0.
- Mapa base: países de [Natural Earth](https://www.naturalearthdata.com/) (dominio público) y
  provincias de España (click_that_hood), servidos por la propia API: no depende de servicios externos.
- Los documentos de `docs/protocolos/01-03` son ejemplos redactados para este
  proyecto, no normativa oficial.
