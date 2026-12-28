#!/usr/bin/env bash
# Остановка системы dozor. Том БД и data/plans сохраняются.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

docker compose down
echo "Система остановлена"
