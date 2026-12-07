#!/usr/bin/env bash
# ==============================================================================
# build-web.sh — Build & Sync Static Web Frontend (`dist/`) untuk FastAPI Hub (:8765)
# Dijalankan pada Debian 12 (ASUS K31AM-J) atau mesin CI/Main Device.
# ==============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FRONTEND_DIR="$(cd "${SCRIPT_DIR}/../frontend" && pwd)"

printf '[build-web] Building Head Control static Web UI in %s...\n' "${FRONTEND_DIR}"
cd "${FRONTEND_DIR}"

if [[ ! -d node_modules ]]; then
    npm install --no-audit --no-fund
fi

npm run build
if [[ ! -f "${FRONTEND_DIR}/dist/index.html" ]]; then
    printf '[build-web][ERROR] dist/index.html tidak ditemukan setelah build!\n' >&2
    exit 1
fi
printf '[build-web] Sukses! Bundle tersedia di %s/dist (disajikan langsung oleh FastAPI di /).\n' "${FRONTEND_DIR}"
