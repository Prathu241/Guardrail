# Build the officer interface, then serve it with the API from one container.
FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MAVRYX_DB=/data/mavryx.db
WORKDIR /app
COPY backend/ /app/backend/
COPY --from=ui /backend/mavryx/static /app/backend/mavryx/static
RUN pip install --no-cache-dir -e "/app/backend[dev]" && mkdir -p /data /app/results
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["uvicorn", "mavryx.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
