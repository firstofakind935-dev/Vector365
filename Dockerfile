# Relay server image (Railway, or any Docker host).
# Settings come from environment variables set on the host, never from relay.env.
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir ".[relay]"
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "vector365.relay"]
