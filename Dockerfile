FROM node:22-slim AS frontend-builder
WORKDIR /app/frontend
RUN corepack enable
COPY frontend/package.json frontend/pnpm-lock.yaml* frontend/pnpm-workspace.yaml* ./
RUN pnpm install
COPY frontend/ ./
RUN pnpm build

FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir uv
COPY backend/pyproject.toml backend/uv.lock* ./backend/
RUN cd backend && uv sync --no-dev
COPY backend/ ./backend/
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist
COPY scripts/start.sh ./scripts/start.sh
RUN chmod +x ./scripts/start.sh

ENV HOST=0.0.0.0
ENV PORT=8000
EXPOSE 8000

CMD ["./scripts/start.sh"]
