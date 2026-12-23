# Release image: React build served by FastAPI on Red Hat UBI 9.
FROM registry.access.redhat.com/ubi9/nodejs-24@sha256:7a5857ba446493c4df087b4fc1c60fa15232836b1eedd3f566615ca42106c4c3 AS web
WORKDIR /opt/app-root/src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src src
RUN npm run build

FROM registry.access.redhat.com/ubi9/python-312@sha256:f6bfdb78d6c235b35071ce01bbbc8ee88137942ad4f6283c237b732c16c91f83 AS base
WORKDIR /opt/app-root/src
COPY backend/requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY backend/alembic.ini backend/runtime_role.sql backend/prepare.sh ./
COPY backend/alembic alembic
COPY backend/app app
COPY fixtures/manifest.json fixtures/expected.json fixtures/assessment.pdf fixtures/findings.json \
     fixtures/inventory.xlsx fixtures/network.xml fixtures/patch-policy.yaml fixtures/
COPY --from=web /opt/app-root/src/dist static
RUN mkdir originals
ENV PORT=8000 STATIC_PATH=/opt/app-root/src/static FIXTURES_PATH=/opt/app-root/src/fixtures \
    LOCAL_STORAGE_PATH=/opt/app-root/src/originals
HEALTHCHECK --interval=5s --timeout=3s --retries=10 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://localhost:{os.environ[\"PORT\"]}/api/v1/health/live')"
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-proxy-headers"]

# Same build with injected provider fakes, for end-to-end tests only.
FROM base AS e2e
COPY e2e/server.py e2e_server.py
CMD ["sh", "-c", "exec uvicorn e2e_server:app --host 0.0.0.0 --port $PORT --no-proxy-headers"]

# Last stage, so a plain build is the release image.
FROM base AS release
ARG REVISION=unknown
LABEL org.opencontainers.image.revision=$REVISION
