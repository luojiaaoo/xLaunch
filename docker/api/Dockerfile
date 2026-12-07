FROM node:22-bookworm-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm config set registry https://registry.npmmirror.com/
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
COPY docs/api-integration.md /build/docs/
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON=3.12 \
    UV_HTTP_TIMEOUT=200 \
    UV_PYTHON_INSTALL_DIR=/opt/uv/python \
    UV_INSTALL_DIR=/usr/local/bin \
    UV_NO_MODIFY_PATH=1 \
    UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple \
    UV_PYTHON_INSTALL_MIRROR=https://registry.npmmirror.com/-/binary/python-build-standalone/

WORKDIR /opt/xlaunch

COPY xlaunch/pyproject.toml xlaunch/uv.lock ./xlaunch/
RUN UV_PROJECT_ENVIRONMENT=/opt/xlaunch/.venv uv sync --project xlaunch --frozen --no-dev
COPY xlaunch/ ./xlaunch/
COPY harness_worker/__init__.py harness_worker/protocol.py ./harness_worker/
COPY --from=frontend /build/frontend/dist ./frontend/dist/

CMD ["/opt/xlaunch/.venv/bin/python", "-m", "xlaunch"]
