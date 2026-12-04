# Una sola imagen para los tres procesos (ingesta, API y panel);
# docker-compose decide qué comando ejecuta cada contenedor.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[ui,api]"
COPY docs ./docs
COPY scripts ./scripts
RUN useradd --create-home app && mkdir -p data && chown app data
USER app
