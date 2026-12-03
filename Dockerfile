# One container: builds the web UI, then serves it and the API from the same port.
#   docker build -t lightforge .
#   docker run --rm -p 7860:7860 lightforge        ->  http://localhost:7860

# --- build the frontend; an empty API URL makes it call the API on its own origin
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ENV VITE_API_URL=
RUN npm run build

# --- backend runtime
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    LIGHTFORGE_DATA_DIR=/tmp/lightforge \
    LIGHTFORGE_STATIC_DIR=/app/static \
    LIGHTFORGE_TRUSTED_PROXIES=1
# Hugging Face Spaces and many hosts run containers as uid 1000
RUN useradd --create-home --uid 1000 app
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/app ./app
COPY --from=web /web/dist ./static
USER app
EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
