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
| **API** | FastAPI: estado, trenes, anomalías, chat y `/metrics` | `src/ccf/api/` |
| **UI** | Streamlit: mapa, alertas, chat y monitorización | `src/ccf/ui/` |
| **Monitorización** | Prometheus + panel de Grafana (sistema, modelo y dato de la red) | `monitoring/` |
| **Contenedores** | Toda la aplicación con `docker compose up` | `Dockerfile`, `docker-compose.yml` |
| **CI** | GitHub Actions: lint, pruebas y construcción de la imagen | `.github/workflows/ci.yml` |

```
fuentes (APIs) ──► ingesta + limpieza ──► SQLite ──► API (FastAPI) ──► Panel (Streamlit)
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
  En Windows sobre ARM (Snapdragon) Streamlit no tiene todas sus dependencias
  compiladas para ARM: usa la opción A o instala Python x64.

## Puesta en marcha

### Opción A: con Docker (un único comando)

```bash
cp .env.example .env
docker compose up --build
```

- Panel: http://localhost:8501
- API: http://localhost:8000/docs
- Grafana: http://localhost:3000 (panel "Centro de control ferroviario")
- Prometheus: http://localhost:9090

### Opción B: en local

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -e ".[api,ui,dev]"
cp .env.example .env

python -m ccf.data.ingest --loop   # terminal 1: ingesta continua
python -m ccf.rag.index            # una vez: crea el índice de protocolos
uvicorn ccf.api.main:app           # terminal 2: API
streamlit run src/ccf/ui/app.py    # terminal 3: panel
```

Sin conexión a las APIs se pueden cargar datos **sintéticos** de demostración:
`python scripts/datos_demo.py`.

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
- Cartografía © colaboradores de OpenStreetMap, © CARTO.
- Los documentos de `docs/protocolos/01-03` son ejemplos redactados para este
  proyecto, no normativa oficial.
