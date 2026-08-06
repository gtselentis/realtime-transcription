# syntax=docker/dockerfile:1
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install deps first, separately from app code, so dependency layers are
# cached across rebuilds that only touch app/.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app/ ./app/
RUN uv sync --frozen --no-dev

EXPOSE 8000

# No AWS credentials here or anywhere in the image - the ECS task role
# supplies them at runtime via the standard AWS credential chain (IMDS).
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
