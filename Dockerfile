FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim

WORKDIR /opt/xlaunch
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY xlaunch/ ./xlaunch/
