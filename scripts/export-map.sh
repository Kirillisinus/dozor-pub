#!/usr/bin/env bash
# Выгрузка текущей карты (уровни, планы, помещения, узлы, линии) в новый файл exports/map-<время>.zip.
# Незавершённая правка в файл не попадает. Использование: bash scripts/export-map.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! docker compose ps --status running --services | grep -qx dozor; then
    echo "Система не запущена: выполните bash scripts/app-up.sh"
    exit 1
fi

mkdir -p exports
OUT="exports/map-$(date +%Y%m%d-%H%M%S).zip"
ERR_TMP="$OUT.err"
trap 'rm -f "$ERR_TMP"' EXIT

set +e
docker compose exec -T dozor python -m dozor.seed export-map > "$OUT" 2> "$ERR_TMP"
code=$?
set -e

if [ "$code" -ne 0 ]; then
    rm -f "$OUT"
    cat "$ERR_TMP"
    exit 1
fi
echo "Выгружено в $OUT: $(tr -d '\r' < "$ERR_TMP")"
