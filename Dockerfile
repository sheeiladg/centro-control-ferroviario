# Una sola imagen para los dos procesos (ingesta y API, que también sirve el panel web);
# docker-compose decide qué comando ejecuta cada contenedor.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[api]"
COPY docs ./docs
COPY scripts ./scripts
RUN useradd --create-home app && mkdir -p data && chown app data
USER app
# Arranque por defecto (lo usan Render y cualquier servicio de un solo contenedor; docker-compose
# lo sustituye por su propio comando). Render indica el puerto en la variable PORT.
EXPOSE 8000
CMD ["sh", "-c", "python -m ccf.rag.index || echo 'Sin indice RAG'; exec uvicorn ccf.api.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
