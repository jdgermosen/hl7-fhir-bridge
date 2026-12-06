# Local image for the HTTP API and the MLLP listener. (AWS runs the same code as a Lambda zip.)
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9.18 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH"
WORKDIR /app

# Dependencies first, so editing the code does not reinstall them on every build.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra server --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --extra server

USER nobody
EXPOSE 8000 2575
CMD ["uvicorn", "hl7_fhir_bridge.api:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000"]
