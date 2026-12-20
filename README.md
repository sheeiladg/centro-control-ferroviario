# Centro de control ferroviario con IA agéntica

**Demo en directo: [centro-control-ferroviario.onrender.com](https://centro-control-ferroviario.onrender.com)**

Panel de control de la red ferroviaria española en tiempo real con un asistente de IA. Muestra dónde está
cada tren y cuánto retraso lleva, detecta situaciones anómalas y responde preguntas en lenguaje natural
sobre la red y sobre los protocolos de actuación, citando siempre la fuente.

Es un proyecto académico de la asignatura *Programación Avanzada y Entornos de Desarrollo para la IA*.

> La demo usa el plan gratuito de Render: si nadie la ha visitado en los últimos 15 minutos, la primera
> carga tarda alrededor de un minuto mientras el servidor arranca.

![Pantalla del mapa](docs/capturas/mapa.png)

## Qué hace

**Mapa.** Los trenes de larga distancia, media distancia y Cercanías que circulan en ese momento aparecen sobre la red
ferroviaria, coloreados según su retraso:

- verde: en hora (menos de 5 min);
- ámbar: retraso leve (de 5 a 14 min);
- rojo: retraso relevante o grave (15 min o más).

Los cortes siguen criterios oficiales: la UE considera puntual un tren con 5 min o menos de retraso
(Reglamento de Ejecución (UE) 2015/1100), la CNMC mide la puntualidad con menos de 15 min y Renfe
escalona sus compensaciones a partir de 15 y 30 min.

No se muestran los trenes con datos poco creíbles: los que llevan más de 3 horas de retraso, los que
siguen con retraso en el mismo punto durante 30 minutos y los que llevan una hora con exactamente el mismo
retraso de 60 minutos o más (un retraso real sube o baja algún minuto). Suelen ser trenes que ya han llegado
o se han suprimido y que la fuente sigue dando por activos. Si un tren llega por dos fuentes con el mismo
número, se cuenta una sola vez. El filtro se aplica en un solo sitio (`Storage.latest_trains`),
así que el mapa, los indicadores, las incidencias y el chat usan los mismos trenes. La pestaña Sistema
muestra cuántos se han ocultado.

Se pueden filtrar por tipo de servicio, estado, tipo de tráfico y corredor o línea. Arriba hay
indicadores con su tendencia y abajo un resumen del estado de la red. Los datos se actualizan cada minuto.

**Agente IA.** Un chat para preguntar por la red en lenguaje natural:

- *«¿Qué incidencias hay ahora y a qué trenes afectan?»*
- *«¿Dónde está el tren 04151?»*: ubicación aproximada («a unos 20 km al noroeste de Valladolid»),
  próxima parada y un minimapa con el tren resaltado.
- *«¿Está recuperando o perdiendo tiempo?»*: evolución de su retraso con una minigráfica.
- - *«¿Es normal su retraso?»*: comparación con los trenes de su mismo tipo y corredor. Si el retraso es
  grande pero los datos son fiables, explica por qué el tren se sigue mostrando.
- *«¿Qué trenes tiene cerca?»*: indica si el retraso es aislado o si afecta a toda la zona, lo que
  apuntaría a una incidencia en la vía.
- *«¿Cómo está Valencia?»*: trenes que salen, llegan o paran allí, retrasos y avisos de Cercanías.
- *«¿Qué dice el protocolo ante un retraso grave?»*: respuesta basada en los procedimientos, con cita.

Cuando ayuda a entender la respuesta, el chat la acompaña de un gráfico: barras con los trenes que
más retraso llevan, la comparación de un tren con lo habitual, el retraso de los trenes cercanos, el
reparto de una ciudad entre trenes en hora y con retraso, o la puntualidad por tipo de servicio.

Debajo de cada respuesta hay botones con el siguiente paso lógico: seguir el tren, verlo en el mapa,
compararlo o consultar el protocolo.

![Chat con minimapa y minigráfica](docs/capturas/chat-tren.png)

**Analítica.** Indicadores de la red, trenes con mayor retraso (se pueden marcar para seguirlos),
incidencias y avisos, evolución del retraso medio, puntualidad por tipo de servicio y estado del sistema.
Cada incidencia tiene un botón *Analizar* que pide a la IA una explicación y una propuesta de actuación
según los protocolos.

![Analítica](docs/capturas/analitica.png)

**Procedimientos (RAG).** Los documentos de la base de conocimiento y un buscador que muestra exactamente
qué fragmentos recuperaría el agente.

**Sistema.** Métricas de la API y del modelo, uso de las herramientas del agente y registro de ingestas.

## Cómo funciona

```
RadarDeTrenes ─┐
               ├─► ingesta y limpieza ─► SQLite ─► API (FastAPI) ─► panel web (MapLibre)
Renfe Data ────┘                                       │
                                                       ├─► detección de anomalías
           protocolos ─► índice RAG ─────────► agentes de IA ─► modelo de lenguaje
                                                       │
                                                 /metrics ─► Prometheus ─► Grafana
```

| Parte | Qué hace | Código |
|---|---|---|
| **Datos** | Descarga cada minuto la posición y el retraso de los trenes y los avisos de Cercanías, los limpia y los guarda en SQLite | `src/ccf/data/` |
| **Detección** | Tres detectores explicables: retraso anómalo respecto a los trenes del mismo tipo (puntuación z robusta), retrasos en cadena en un corredor e incidencias que afectan a varias líneas | `src/ccf/analysis/` |
| **RAG** | Protocolos de ejemplo y extractos de normativa oficial troceados por apartados, búsqueda semántica con vectores (o BM25 sin modelo de vectores) y cita del documento y apartado | `src/ccf/rag/`, `docs/protocolos/` |
| **Agentes** | Asistente de operaciones y analista de alertas, con 13 herramientas de solo lectura y guardrails | `src/ccf/agents/` |
| **API** | FastAPI: datos, histórico, RAG, chat en streaming y métricas | `src/ccf/api/` |
| **Panel** | HTML, CSS y JavaScript con MapLibre GL, servido por la propia API | `src/ccf/web/` |
| **Monitorización** | Métricas del sistema, del modelo y del dato con Prometheus y Grafana | `monitoring/` |
| **Despliegue** | Docker Compose en local, Render en Internet y GitHub Actions para la integración continua | `Dockerfile`, `docker-compose.yml`, `render.yaml`, `.github/` |

### Agentes y herramientas

El agente decide qué herramientas usar y combina sus resultados para responder. Todas son de solo
lectura: consultan datos, pero no pueden cambiar nada.

| Herramienta | Para qué sirve |
|---|---|
| `resumen_red` | Estado general: trenes, retrasos y retraso medio por tipo de servicio |
| `listar_anomalias` | Situaciones anómalas detectadas ahora |
| `trenes_mas_retrasados` | Los N trenes con más retraso ahora mismo, en general o de un tipo de servicio (AVE, Cercanías...) |
| `buscar_tren` | Trenes por número, ciudad o estación, con su ubicación y próxima parada |
| `incidencias_activas` | Avisos de Cercanías y de estaciones |
| `evolucion_tren` | Si un tren recupera o pierde tiempo en las últimas 2 horas |
| `comparar_retraso` | Si el retraso de un tren es normal respecto a su tipo y su corredor |
| `comparar_trenes` | Compara dos trenes concretos: cuál va peor y si su retraso es normal |
| `trenes_cercanos` | Trenes a menos de 30 km, para distinguir un retraso aislado de uno propagado |
| `estado_ciudad` | Situación de una ciudad o estación |
| `estado_linea` | Cómo va una línea de Cercanías (*«¿cómo va la C-1?»*, *«C-4 de Madrid»*) o un corredor (*«corredor Madrid-Sevilla»*): trenes, retraso medio, los más retrasados y avisos |
| `comparar_ciudades` | Compara la puntualidad y los avisos de dos ciudades |
| `buscar_protocolo` | Búsqueda en los protocolos de actuación (RAG) |

Las preguntas se reparten así:

1. **Respuesta directa.** Si la pregunta es una consulta de datos clara y se entienden todas sus palabras
   (*«¿Dónde está el tren 04151?»*, *«Compara el 15253 con el 77732»*), se responde con estas herramientas
   sin esperar al modelo, en menos de un segundo.
2. **Agente con el modelo de lenguaje.** Si queda alguna palabra que no encaja (*«¿El 15253 recupera más
   rápido que el 77732?»*) o la pregunta pide criterio, explicación o procedimientos, la responde el modelo,
   que elige las herramientas. Sus resultados también se muestran con mapa y gráficos.
3. **Plan B.** Si el modelo no está disponible o se ha agotado la cuota gratuita, el chat responde con los
   datos que puede y lo indica.

### Guardrails

- **Entrada:** longitud máxima, detección de intentos de cambiar las instrucciones del agente y rechazo de
  peticiones de acciones (detener trenes, enviar avisos…).
- **Herramientas:** lista cerrada para cada agente, todas de solo lectura, y un máximo de pasos por pregunta.
- - **Salida:** se elimina el razonamiento interno del modelo, las recomendaciones citan siempre su fuente
  y en «Fuentes consultadas» solo aparecen los documentos que la IA ha usado de verdad.
- **Ámbito:** solo responde sobre la red ferroviaria, no inventa datos y deja la decisión final a una persona.
- **Uso:** en la versión pública hay un límite de preguntas al modelo por visitante y por día.

## Tecnologías

| Tecnología | Uso | Por qué |
|---|---|---|
| Python 3.12 y FastAPI | Backend y API | Validación con pydantic, documentación automática y respuestas en streaming |
| SQLite (modo WAL) | Histórico y última posición | Sin servidor aparte; la ingesta escribe mientras la API lee |
| MapLibre GL y Natural Earth | Mapa | Código abierto y cartografía de dominio público, sin claves ni servicios externos |
| Groq (`openai/gpt-oss-120b`) | Modelo del chat | Gratuito, rápido (1-3 s por respuesta), entiende mejor las preguntas y usa bien las herramientas; compatible con la API de OpenAI |
| Ollama (`nomic-embed-text`) | Vectores del RAG en local | Gratuito y privado: los documentos no salen del ordenador |
| numpy | Índice vectorial | Con pocos documentos no hace falta una base de datos vectorial |
| Prometheus y Grafana | Monitorización | Estándar de la industria e integración directa con Docker |
| Docker, Render y GitHub Actions | Despliegue e integración continua | Arranque con un comando, publicación automática en cada push y pruebas en cada cambio |

El cliente del modelo es compatible con la API de OpenAI. Cambiar de proveedor (Ollama en local, Groq,
Gemini…) solo requiere tocar la configuración.

## Ejecutarlo en local

**Requisitos:** Docker Desktop, [Ollama](https://ollama.com/download) con el modelo de vectores
(`ollama pull nomic-embed-text`) y una clave gratuita de [Groq](https://console.groq.com/keys).
También funciona sin Groq usando un modelo local de Ollama, como `qwen3:4b`, aunque en un portátil sin
GPU las respuestas son mucho más lentas.

```bash
git clone https://github.com/sheeiladg/centro-control-ferroviario.git
cd centro-control-ferroviario
cp .env.example .env        # clave de Groq
docker compose up --build
```

- Panel: http://localhost:8000
- Documentación de la API: http://localhost:8000/docs
- Grafana: http://localhost:3000
- Prometheus: http://localhost:9090

Sin Docker: `pip install -e ".[api,dev]"`, después `python -m ccf.data.ingest --loop` en una terminal y
`uvicorn ccf.api.main:app` en otra. Para probarlo sin conexión hay datos de demostración:
`python scripts/datos_demo.py`.

## Publicación

La demo está en [Render](https://render.com), en el plan gratuito. `render.yaml` describe el servicio:
un solo contenedor con la API, el panel y la ingesta, y el modelo en Groq. La clave se guarda como
secreto en Render y nunca está en el repositorio. Cada push a `main` vuelve a publicar la web.

Diferencias con la versión local:

- La búsqueda en los protocolos usa BM25 (palabras clave), porque el plan gratuito no tiene memoria
  suficiente para un modelo de vectores.
- No incluye Grafana. Las métricas están en la pestaña *Sistema* y en `/metrics`.
- El histórico empieza de cero cada vez que el servidor se reinicia.

## Pruebas y calidad

```bash
pytest          # 71 pruebas: limpieza de datos, anomalías, RAG, agentes, guardrails y API
ruff check .    # estilo
```

Las pruebas no necesitan Internet ni un modelo real: usan datos de ejemplo con el formato de las APIs y
un modelo simulado. GitHub Actions las ejecuta en cada push y construye la imagen Docker.

## Configuración

Toda la configuración se lee de variables de entorno con prefijo `CCF_` (ver `.env.example`): fuentes de
datos, umbral de retraso, proveedor y modelo de IA, límites de uso, etc. El fichero `.env` con las claves
está en `.gitignore`.

## Fuentes y atribución

- Posición y retraso de los trenes: datos de **Renfe** y **ADIF** obtenidos a través de
  [RadarDeTrenes](https://radardetrenes.com) (proyecto independiente, no oficial).
- Avisos de Cercanías: [Renfe Data](https://data.renfe.com/dataset/incidencias-avisos), licencia CC BY 4.0.
- Cartografía: [Natural Earth](https://www.naturalearthdata.com) (dominio público) y contorno de provincias
  de [click_that_hood](https://github.com/codeforgermany/click_that_hood). Visor:
  [MapLibre GL JS](https://maplibre.org) (BSD-3).
- `docs/protocolos/` combina **documentos de ejemplo** redactados para este proyecto (01 a 03; los procedimientos
  internos de Adif no son públicos) con **extractos de normativa oficial** (04 a 06): Reglamento (UE) 2021/782
  sobre derechos de los viajeros, Reglamento de Ejecución (UE) 2015/1100 e indicadores de puntualidad de la CNMC
  y Renfe, y Reglamento de Circulación Ferroviaria (Real Decreto 664/2015). Cada extracto enlaza su texto oficial.

Este proyecto no tiene relación con Renfe ni con ADIF.
