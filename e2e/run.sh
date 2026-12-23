#!/bin/sh
# Run one end-to-end suite against a fresh stack: e2e/run.sh demo|visitor|default
set -eu
cd "$(dirname "$0")/.."
[ ! -e .env ] || { echo ".env exists, move it first" >&2; exit 1; }
cp "e2e/$1.env" .env
trap 'docker compose -f docker-compose.prod.yml down -v; rm -f .env' EXIT
docker compose -f docker-compose.prod.yml up -d ${E2E_BUILD_FLAG---build} --wait
npm --prefix frontend run test:e2e -- "$1"
