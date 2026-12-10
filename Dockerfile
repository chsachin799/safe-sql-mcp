FROM python:3.11-slim

WORKDIR /app

# Install uv for deterministic dependency sync from uv.lock.
RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY configs/ configs/
COPY db/ db/
COPY guardrails/ guardrails/
COPY server/ server/
COPY agent/ agent/
COPY eval/ eval/
COPY .env.example ./

# Build the Chinook SQLite database deterministically during image build.
RUN uv run --no-sync python -m db.build_db --overwrite

# Default to stdio MCP server; override with --transport streamable-http for HTTP mode.
ENTRYPOINT ["uv", "run", "--no-sync", "python", "-m", "server.main"]
CMD ["--transport", "stdio"]
