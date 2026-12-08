# SentinelGate broker container (CPU only, no internet needed at run time, configured by environment variables).
#
#   docker build -t sentinelgate .
#   docker run --rm -p 8200:8200 \
#     -e SENTINEL_BROKER_TOKEN=<broker token> \
#     -e SENTINEL_UPSTREAM_URL=http://<tool server>:8100/mcp \
#     -e SENTINEL_APPROVER_URL=http://<tool server>:8102/approve \
#     -e SENTINEL_CATALOG_DIR=/catalog -v <catalog dir>:/catalog:ro \
#     -v $PWD/audit:/var/log/sentinelgate -v $PWD/sg-state:/var/lib/sentinelgate \
#     sentinelgate
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
# Dependencies first (cached layer). The sandbox broker kit is vendored, so the build needs only PyPI.
COPY vendor ./vendor
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY sentinelgate ./sentinelgate
COPY config ./config
RUN uv sync --frozen --no-dev

ENV SENTINEL_BROKER_HOST=0.0.0.0 \
    SENTINEL_BROKER_PORT=8200 \
    SENTINEL_UPSTREAM_URL=http://host.docker.internal:8100/mcp \
    SENTINEL_APPROVER_URL=http://host.docker.internal:8102/approve \
    SENTINELGATE_POLICY=/app/config/policy.yaml \
    SENTINELGATE_AUDIT_LOG=/var/log/sentinelgate/audit.jsonl \
    SENTINELGATE_AUDIT_KEY_FILE=/var/lib/sentinelgate/audit.key
RUN mkdir -p /var/log/sentinelgate /var/lib/sentinelgate
EXPOSE 8200
CMD ["sh", "-c", "exec uv run --no-sync sentinel broker --module sentinelgate.policy"]
