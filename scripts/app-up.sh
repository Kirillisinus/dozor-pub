#!/usr/bin/env bash
# Запуск системы dozor одной командой.
# --dozor-only обновляет бэкенд запущенного стенда при прежней схеме БД.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

wait_for_health() {
    local deadline=$((SECONDS + 60))
    while ((SECONDS < deadline)); do
        if curl -fsS --max-time 2 -o /dev/null http://127.0.0.1/api/health 2>/dev/null; then
            return 0
        fi
        sleep 2
    done
    return 1
}

case "$#:${1:-}" in
    0:) echo "[1/8] Проверка .env" ;;
    1:--dozor-only) echo "Проверка .env" ;;
    *) echo "Использование: bash scripts/app-up.sh [--dozor-only]" >&2; exit 2 ;;
esac
if [ ! -f .env ]; then
    echo "Нет файла .env (образец — .env.example)"
    exit 1
fi
set -a
# shellcheck disable=SC1091
. ./.env
set +a
missing=""
for name in DOZOR_DB_NAME DOZOR_DB_USER DOZOR_DB_PASSWORD DOZOR_ADMIN_LOGIN DOZOR_ADMIN_PASSWORD; do
    if [ -z "${!name:-}" ]; then
        missing="$missing $name"
    fi
done
if [ -n "$missing" ]; then
    echo "Не заданы переменные в .env:$missing"
    exit 1
fi

if [ "${1:-}" = "--dozor-only" ]; then
    echo "Сборка образа dozor"
    docker compose build dozor
    echo "Обновление контейнера dozor"
    docker compose up -d --no-deps dozor
    echo "Ожидание ответа /api/health (до 60 с)"
    if ! wait_for_health; then
        echo "Система не ответила, см. bash scripts/logs.sh dozor" >&2
        exit 1
    fi
    echo "Контейнер dozor обновлён, API отвечает."
    exit 0
fi

echo "[2/8] Папка планов data/plans"
mkdir -p data/plans

echo "[3/8] Сборка образов"
docker compose build

echo "[4/8] Запуск БД"
docker compose up -d --wait postgres || { echo "БД не запустилась"; exit 1; }

echo "[5/8] Применение миграций"
docker compose run --rm dozor alembic upgrade head || { echo "Ошибка применения миграций"; exit 1; }

echo "[6/8] Запуск приложения и веб-сервера"
docker compose up -d --force-recreate dozor nginx

echo "[7/8] Ожидание ответа /api/health (до 60 с)"
if ! wait_for_health; then
    docker compose ps nginx dozor || true
    if [ "$(docker compose ps --status running --services nginx 2>/dev/null)" != "nginx" ]; then
        echo "Веб-сервер не запустился, см. bash scripts/logs.sh nginx"
    else
        echo "Система не ответила, см. bash scripts/logs.sh dozor"
    fi
    exit 1
fi

echo "[8/8] Готово"
echo "Система запущена: http://vkr-dozor.ru"
