FROM node:22-alpine AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PW_API_HOST=0.0.0.0 PW_API_PORT=8000
WORKDIR /app/backend
COPY backend/pyproject.toml ./
COPY backend/pricewatch ./pricewatch
RUN pip install --no-cache-dir .
COPY --from=frontend /build/frontend/dist /app/frontend/dist
RUN mkdir -p /app/data && chmod 700 /app/data
EXPOSE 8000
CMD ["pricewatch", "serve"]
