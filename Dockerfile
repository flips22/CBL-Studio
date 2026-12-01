# CBL Studio in a container. Everything you keep (localcv.db, the indexes, learned.db,
# the config, exported lists, the light/dark setting) lives in the /data volume.
#
#   docker compose up -d        then open http://localhost:8080
#
# See the Docker section of README.md.

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

COPY cblstudio.example.toml ./
COPY docker/entrypoint.sh ./entrypoint.sh
RUN sed -i 's/\r$//' entrypoint.sh && chmod +x entrypoint.sh

ENV PATH="/app/.venv/bin:$PATH"

# Run from /data so NiceGUI's own storage (.nicegui, the light/dark setting) persists too.
WORKDIR /data
VOLUME /data
EXPOSE 8080

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["gui"]
