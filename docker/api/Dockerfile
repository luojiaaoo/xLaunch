FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /opt/xlaunch

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY xlaunch/ ./xlaunch/

CMD ["/opt/xlaunch/.venv/bin/uvicorn", "xlaunch.app:app", "--host", "0.0.0.0", "--port", "8000"]
