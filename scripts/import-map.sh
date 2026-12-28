#!/usr/bin/env bash
# Загрузка карты из файла .zip (выгруженного export-map.sh или кнопкой «Скачать» в интерфейсе).
# Текущая карта заменяется целиком; учётные записи и сохранённые карты не затрагиваются.
# Использование: bash scripts/import-map.sh <файл.zip> [--yes]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

FILE=""
YES=0
for arg in "$@"; do
    case "$arg" in
        --yes) YES=1 ;;
        -*) echo "Неизвестный параметр: $arg (допустим только --yes)"; exit 1 ;;
        *) FILE="$arg" ;;
    esac
done

if [ -z "$FILE" ]; then
    echo "Использование: bash scripts/import-map.sh <файл.zip> [--yes]"
    exit 1
fi
if [ ! -f "$FILE" ]; then
    echo "Нет файла $FILE"
    exit 1
fi

if ! docker compose ps --status running --services | grep -qx dozor; then
    echo "Система не запущена: выполните bash scripts/app-up.sh"
    exit 1
fi

TMP=/tmp/dozor-import.zip
cleanup() {
    docker compose exec -T dozor rm -f "$TMP" >/dev/null 2>&1 || true
}
trap cleanup EXIT
if ! docker compose cp "$FILE" "dozor:$TMP" >/dev/null 2>&1; then
    echo "Не удалось передать $FILE в контейнер dozor"
    exit 1
fi

run_import() {
    docker compose exec -T dozor python -m dozor.seed import-map --file "$TMP" "$@" 2>&1
}

set +e
out="$(run_import)"
code=$?
set -e

if [ "$code" -eq 3 ]; then
    if [ "$YES" -ne 1 ]; then
        if [ ! -t 0 ]; then
            echo "В системе уже есть данные карты; для замены запустите с --yes"
            exit 1
        fi
        echo "В системе уже есть карта ($(echo "$out" | tr -d '\r')). Она будет заменена картой из $FILE."
        read -r -p "Продолжить? [y/N] " answer
        case "$answer" in
            y | Y) ;;
            *) echo "Отменено"; exit 1 ;;
        esac
    fi
    set +e
    out="$(run_import --replace)"
    code=$?
    set -e
fi

echo "$out"
[ "$code" -eq 0 ]
