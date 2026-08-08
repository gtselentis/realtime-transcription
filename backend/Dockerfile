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
#
# --no-sync: the venv above is already frozen/complete at build time - `uv
# run` without this flag re-syncs on every container start, which (a) is
# unnecessary work and (b) tries to install the `dev` dependency group from
# PyPI since only `--no-dev` was passed at build time, not persisted as a
# preference. That silently worked when the task had general internet
# egress via a NAT Gateway; it hard-fails now that egress is limited to
# specific VPC endpoints (see terraform/vpc-endpoints.tf) - which is the
# correct outcome, this container has no legitimate reason to be reaching
# PyPI at runtime at all.
CMD ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
