#!/usr/bin/env bash
# Таблица узлов стенда: контейнер и ответ на ping через mon0.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

require_running
ip link show mon0 >/dev/null 2>&1 || die "Интерфейс mon0 не найден. Поднимите стенд: bash stand/up.sh" 2

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

for n in $(lab_nodes); do
    (
        st=$(docker inspect -f '{{.State.Status}}' "$(container "$n")" 2>/dev/null || echo "")
        case "$st" in
            running) c="работает" ;;
            "") c="нет" ;;
            *) c="остановлен" ;;
        esac
        if ping -c 1 -W 1 -I mon0 "$(node_ip "$n")" >/dev/null 2>&1; then p="есть"; else p="нет"; fi
        echo "$c $p" >"$TMP/$n"
    ) &
done
wait

printf '%-10s %-13s %-11s %s\n' "Узел" "Адрес" "Контейнер" "Ping"
total=0; running=0; pinged=0
for n in $(lab_nodes); do
    read -r c p <"$TMP/$n"
    printf '%-10s %-13s %-11s %s\n' "$n" "$(node_ip "$n")" "$c" "$p"
    total=$((total + 1))
    [ "$c" = "работает" ] && running=$((running + 1))
    [ "$p" = "есть" ] && pinged=$((pinged + 1))
done
echo "Итого: контейнеров $running из $total, отвечают $pinged из $total"
