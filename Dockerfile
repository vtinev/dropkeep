FROM node:22-alpine AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Set the base path when a reverse proxy serves the app under a path.
ARG VITE_BASE_PATH=""
ENV VITE_BASE_PATH=$VITE_BASE_PATH
ARG VITE_PROXY_AUTH=""
ARG VITE_PROXY_LOGIN_URL=""
ENV VITE_PROXY_AUTH=$VITE_PROXY_AUTH VITE_PROXY_LOGIN_URL=$VITE_PROXY_LOGIN_URL
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.3 /uv /usr/local/bin/uv
ENV PYTHONUNBUFFERED=1 PW_API_HOST=0.0.0.0 PW_API_PORT=8000
ENV PATH="/app/backend/.venv/bin:$PATH"
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
COPY backend/pricewatch ./pricewatch
RUN uv sync --locked --no-dev --no-editable
ARG INSTALL_WEB_PUSH=false
COPY backend/requirements-webpush.txt ./
RUN if [ "$INSTALL_WEB_PUSH" = "true" ]; then uv pip install -r requirements-webpush.txt; fi
COPY --from=frontend /build/frontend/dist /app/frontend/dist
RUN useradd --uid 10001 --create-home pricewatch && mkdir -p /app/data && chown pricewatch:pricewatch /app/data && chmod 700 /app/data
COPY scripts/container-entrypoint.py /app/entrypoint.py
EXPOSE 8000
CMD ["python", "/app/entrypoint.py"]
