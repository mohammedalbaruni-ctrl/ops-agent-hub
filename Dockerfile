FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY pyproject.toml ./
COPY ops_hub ./ops_hub
COPY scripts ./scripts
RUN pip install --no-cache-dir .

COPY agents ./agents
COPY evals ./evals

# Run as a non-root user
RUN useradd --create-home appuser && mkdir -p data && chown -R appuser /app
USER appuser

EXPOSE 8000
CMD ["uvicorn", "ops_hub.api:app", "--host", "0.0.0.0", "--port", "8000"]
