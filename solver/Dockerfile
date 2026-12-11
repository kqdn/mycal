# The hosted API (Milestone 11e), built by `fly deploy` from solver/. See fly.toml.
# Settings come from Fly secrets; nothing secret is in the image (.dockerignore keeps .env, data/ and weeks/ out).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

# Dependencies first, so a code-only change reuses this layer. --frozen: exactly uv.lock (OR-Tools pinned).
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev

RUN useradd --create-home mycal
USER mycal

ENV PATH="/app/.venv/bin:$PATH" \
    PORT=8080
EXPOSE 8080
CMD ["mycal-serve"]
