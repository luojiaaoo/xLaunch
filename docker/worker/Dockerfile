FROM node:22-bookworm-slim AS node_runtime
FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim

COPY --from=node_runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node_runtime /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

WORKDIR /opt/xlaunch
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY xlaunch/ ./xlaunch/
