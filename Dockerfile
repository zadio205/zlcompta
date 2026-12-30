# ZLCompta en mode serveur cabinet (voir deploy/serveur/compose.yml).
FROM node:22-slim AS interface
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
# OCR des factures scannées, entièrement hors ligne.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fra poppler-utils \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/requirements.txt backend/constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./
COPY --from=interface /src/dist /app/frontend/dist
RUN useradd --uid 10001 --create-home zlcompta && install -d -o zlcompta -g zlcompta -m 700 /data
# Numéro affiché dans l'application, donné par deploy/web/mise-a-jour.sh ; sans lui, celui du code source
ARG VERSION=""
RUN [ -z "$VERSION" ] || echo "$VERSION" > /app/backend/VERSION
USER zlcompta
ENV ZLCOMPTA_DATA_DIR=/data ZLCOMPTA_STATIC_DIR=/app/frontend/dist ZLCOMPTA_BUNDLED_DATA_DIR=/app/backend/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8443
CMD ["python", "server_entry.py", "server"]
