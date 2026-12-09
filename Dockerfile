FROM node:22-bookworm-slim AS web
WORKDIR /web
RUN corepack enable
COPY web/package.json web/pnpm-lock.yaml ./
RUN corepack pnpm install --frozen-lockfile
COPY web/index.html web/tsconfig.json web/vite.config.ts ./
COPY web/src ./src
COPY web/public ./public
COPY web/scripts ./scripts
RUN corepack pnpm build -- --outDir /web-dist

FROM ghcr.io/astral-sh/uv:0.10.11 AS uv
FROM python:3.12-slim-bookworm AS runtime
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable
COPY --from=web /web-dist ./web/dist
RUN groupadd --gid 10001 harbor && useradd --uid 10001 --gid harbor --no-create-home harbor \
    && mkdir /data && chown harbor:harbor /data
USER harbor
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONDONTWRITEBYTECODE=1
ENV HARBOR_DATA_DIR=/data
EXPOSE 8010
CMD ["harbor", "serve", "--host", "0.0.0.0"]
