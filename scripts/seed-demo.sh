#!/usr/bin/env bash
# Загрузка демо-данных электронной карты: уровни, планы, узлы, линии.
# Использование: bash scripts/seed-demo.sh [--yes]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

YES=0
for arg in "$@"; do
    case "$arg" in
        --yes) YES=1 ;;
        *) echo "Неизвестный параметр: $arg (допустим только --yes)"; exit 1 ;;
    esac
done

if ! docker compose ps --status running --services | grep -qx dozor; then
    echo "Система не запущена: выполните bash scripts/app-up.sh"
    exit 1
fi

for file in scripts/seed_demo.sql demo/plans/floor1.svg demo/plans/floor2.svg; do
    if [ ! -f "$file" ]; then
        echo "Нет файла $file"
        exit 1
    fi
done

TMP=/tmp/dozor-seed
cleanup() {
    docker compose exec -T dozor rm -rf "$TMP" >/dev/null 2>&1 || true
}
trap cleanup EXIT

cleanup
docker compose exec -T dozor mkdir -p "$TMP/plans"
docker compose cp scripts/seed_demo.sql "dozor:$TMP/seed_demo.sql"
docker compose cp demo/plans/. "dozor:$TMP/plans/"

run_seed() {
    docker compose exec -T dozor python -m dozor.seed demo \
        --sql "$TMP/seed_demo.sql" --plans "$TMP/plans" "$@"
}

set +e
out="$(run_seed)"
code=$?
set -e

if [ "$code" -eq 3 ]; then
    levels="$(echo "$out" | sed -n 's/.*уровни \([0-9]*\).*/\1/p')"
    nodes="$(echo "$out" | sed -n 's/.*узлы \([0-9]*\).*/\1/p')"
    links="$(echo "$out" | sed -n 's/.*линии \([0-9]*\).*/\1/p')"
    if [ "$YES" -ne 1 ]; then
        if [ ! -t 0 ]; then
            echo "В системе уже есть данные карты; для замены запустите с --yes"
            exit 1
        fi
        echo "В системе уже есть уровни ($levels), узлы ($nodes), линии ($links)."
        echo "Они будут заменены демо-данными; учётные записи не затрагиваются."
        read -r -p "Продолжить? [y/N] " answer
        case "$answer" in
            y | Y) ;;
            *) echo "Отменено"; exit 1 ;;
        esac
    fi
    set +e
    out="$(run_seed --replace)"
    code=$?
    set -e
fi

if [ "$code" -ne 0 ]; then
    echo "$out"
    exit 1
fi
echo "$out"
