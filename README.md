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
  ollama pull qwen3:4b      # o qwen3:8b, más lento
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

- **Mapa:** mapa grande con la red ferroviaria y los trenes coloreados por retraso,
  filtros por servicio, estado, tipo de tráfico y corredor o línea, tres indicadores con
  su tendencia y una barra con el reparto de trenes por estado.
- **Agente IA:** chat con el agente, preguntas sugeridas, estado del modelo, incidencias
  que se pueden analizar con un clic, procedimientos citados en la última respuesta y
  herramientas y límites del agente. Las respuestas sobre trenes traen un **minimapa** con el
  tren resaltado, una **minigráfica** de su retraso y **botones de siguiente paso** (seguir el tren,
  verlo en el mapa, ¿recupera tiempo?, ¿es normal su retraso?, trenes cercanos, protocolo).
  El agente puede analizar la evolución de un tren (`evolucion_tren`), compararlo con los de su
  tipo y corredor (`comparar_retraso`), ver si el retraso es aislado o de la zona
  (`trenes_cercanos`) y resumir una ciudad (`estado_ciudad`).
- **Analítica:** indicadores, trenes con mayor retraso (con seguimiento), incidencias y
  avisos, evolución del retraso medio, puntualidad por tipo de servicio y estado del sistema.
- **Procedimientos (RAG):** documentos de la base de conocimiento y búsqueda directa
  que muestra los fragmentos que recuperaría el agente.
- **Sistema:** métricas de la API y del modelo, uso de herramientas y últimas ingestas.

MapLibre GL JS (licencia BSD-3) se incluye en `src/ccf/web/vendor/` para no depender
de una CDN. El contorno de provincias procede del proyecto
[click_that_hood](https://github.com/codeforgermany/click_that_hood), simplificado. La red ferroviaria del mapa son las vías de
[Natural Earth](https://www.naturalearthdata.com) (dominio público) recortadas a España, solo orientativa.

## Modelo en la nube (opción rápida)

Si el modelo local es demasiado lento, el chat puede usar un proveedor compatible con OpenAI
en la nube, por ejemplo la capa gratuita de [Groq](https://console.groq.com) con el modelo
`openai/gpt-oss-20b`, que suele responder en pocos segundos. Basta con cambiar `CCF_LLM_*` en `.env`
(ver `.env.example`). Los vectores del RAG siguen calculándose con Ollama en local
(`CCF_EMBED_BASE_URL`), y con un modelo en la nube la API no lo precarga para no gastar cuota.
Ten en cuenta que las preguntas del chat se envían a ese proveedor.

## Publicar en Internet (enlace fijo y gratuito)

El proyecto se puede publicar en [Render](https://render.com) con su plan gratuito, sin tarjeta.
El fichero `render.yaml` ya lo describe todo: un solo contenedor con la API, el panel web y la
ingesta de datos (`CCF_INGEST_IN_API=true`).

1. Crea una cuenta en Render entrando con GitHub.
2. *New* → *Blueprint* y elige este repositorio. Render lee `render.yaml`.
3. Cuando lo pida, escribe la clave de Groq en `CCF_LLM_API_KEY`. Se guarda como secreto y nunca está en el repositorio.
4. *Deploy Blueprint*. En unos minutos la web queda en `https://<nombre>.onrender.com`.

Cada `git push` vuelve a publicar la web automáticamente.

Diferencias con la versión local:

- **Sin Ollama:** el chat usa Groq y el RAG busca por palabras clave con BM25 (`CCF_EMBED_MODEL=none`),
  en vez de por vectores.
- **Sin Prometheus ni Grafana:** las métricas siguen en `/metrics` y en la pestaña *Sistema*.
- **El plan gratuito se duerme** tras 15 minutos sin visitas. La primera visita después tarda
  alrededor de un minuto en despertarlo, y el histórico empieza de cero porque el disco no se conserva.
- **Límite de preguntas a la IA:** como la web es pública, hay un máximo de 5 por visitante y minuto y de 300 al día
  (`CCF_CHAT_PER_MINUTE`, `CCF_CHAT_PER_DAY`). Así no se agota la cuota gratuita de Groq. Las respuestas
  directas con datos no cuentan.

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
- **Respuestas directas:** las preguntas de datos habituales (incidencias, trenes de una
  ciudad o con un número, trenes con más retraso, estado de la red) se responden al momento
  con las mismas herramientas de solo lectura, sin llamar al modelo (`CCF_FAST_ANSWERS=true`).
  Las preguntas sobre protocolos o que piden criterio siguen pasando por el agente.
- **Instrucciones fijas al principio:** el texto que cambia (estado de la red, fragmentos de
  protocolo) va junto a la pregunta, y el arranque precarga las instrucciones y herramientas.
  Así Ollama reutiliza lo ya procesado y solo lee lo nuevo.
- **Menos contexto:** 3 anomalías y fragmentos de protocolo solo si la pregunta los necesita.
- **Modelo más pequeño:** `CCF_LLM_MODEL=qwen3:4b` (por defecto en `.env.example`), unas dos
  veces más rápido que `qwen3:8b`.

La latencia de cada llamada al modelo se ve en la pestaña *Sistema* y en Grafana.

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
