#!/usr/bin/env bash
# Журналы системы: bash scripts/logs.sh [nginx|dozor|postgres]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

exec docker compose logs -f --tail=200 "$@"
