FROM node:22-bookworm-slim AS node_runtime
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

COPY --from=node_runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node_runtime /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

WORKDIR /opt/xlaunch
COPY harness_worker/pyproject.toml harness_worker/uv.lock ./harness_worker/
RUN UV_PROJECT_ENVIRONMENT=/opt/xlaunch/.venv uv sync --project harness_worker --frozen --no-dev
COPY harness_worker/ ./harness_worker/

RUN sed -i 's|^URIs: http://deb\.debian\.org/|URIs: https://mirrors.ustc.edu.cn/|' \
    /etc/apt/sources.list.d/debian.sources

RUN groupadd --system xlaunch-shell \
    && useradd --system --gid xlaunch-shell --create-home xlaunch-shell \
    && install -d -m 2775 -g xlaunch-shell /runtime/workspace

WORKDIR /runtime/workspace
