FROM node:22-alpine AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# The hub serves this app under a path; the SPA has to be built for it. Empty builds for
# the origin root exactly as before.
ARG VITE_BASE_PATH=""
ENV VITE_BASE_PATH=$VITE_BASE_PATH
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
RUN mkdir -p /app/data && chmod 700 /app/data
EXPOSE 8000
CMD ["pricewatch", "serve"]
