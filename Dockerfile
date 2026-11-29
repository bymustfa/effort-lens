# Stage 1: Python environment, plus the API's OpenAPI schema (the web build needs it).
FROM python:3.12-slim AS app

COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock README.md LICENSE alembic.ini ./
COPY src ./src
COPY data ./data
COPY config.example.yaml ./config.example.yaml
RUN uv sync --frozen --no-dev
RUN effortlens openapi > /app/openapi.json

# Stage 2: build the web UI. The generated API types are not in git, so they are
# produced here from the schema above.
FROM node:22-slim AS web

WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
COPY --from=app /app/openapi.json ./openapi.json
RUN npx openapi-typescript openapi.json -o src/api/schema.d.ts \
    && npm run build

# Stage 3: runtime image, the API plus the built UI.
FROM app

COPY --from=web /web/dist ./web/dist
ENV EFFORTLENS_WEB_DIST=/app/web/dist

RUN useradd --system --uid 10001 effortlens
USER effortlens

EXPOSE 8000
CMD ["effortlens", "serve", "--host", "0.0.0.0", "--port", "8000"]
