FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock README.md LICENSE alembic.ini ./
COPY src ./src
COPY data ./data
COPY config.example.yaml ./config.example.yaml
RUN uv sync --frozen --no-dev

RUN useradd --system --uid 10001 effortlens
USER effortlens

EXPOSE 8000
CMD ["effortlens", "serve", "--host", "0.0.0.0", "--port", "8000"]
