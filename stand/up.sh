#!/usr/bin/env bash
# Подъём стенда: образы → лаборатория → mon0 → ожидание готовности и связи.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

docker info >/dev/null 2>&1 || die "Docker недоступен в WSL"
sudo -n containerlab version >/dev/null 2>&1 || die "Нет прав sudo -n для containerlab: см. CLAUDE.md"
sudo -n ip -V >/dev/null 2>&1 || die "Нет прав sudo -n для ip: см. CLAUDE.md"

LOG="$(mktemp)"
TMP="$(mktemp -d)"
trap 'rm -rf "$LOG" "$TMP"' EXIT

echo -n "Сборка образов… "
for kind in switch host; do
    if ! docker build -q -t "dozor-stand-$kind:latest" -f "$ROOT/stand/images/$kind/Dockerfile" \
        "$ROOT/stand/images" >"$LOG" 2>&1; then
        echo "ошибка"
        tail -n 20 "$LOG" >&2
        exit 1
    fi
done
echo "готово"

n_nodes=$(lab_nodes | wc -l)
n_links=$(lab_links | wc -l)

echo -n "Развёртывание лаборатории $LAB… "
if ! sudo -n containerlab deploy -t "$TOPO" --reconfigure >"$LOG" 2>&1; then
    echo "ошибка"
    tail -n 20 "$LOG" >&2
    exit 1
fi
echo "готово ($n_nodes узлов, $n_links линий)"

sudo -n ip addr replace 10.10.0.254/24 dev mon0
sudo -n ip link set mon0 up
echo "mon0: 10.10.0.254/24"

# Готовность узлов: /run/dozor-ready, не дольше 120 с
check_ready() {
    local n
    for n in $(lab_nodes); do
        ( docker exec "$(container "$n")" test -e /run/dozor-ready 2>/dev/null && : >"$TMP/ready.$n" ) &
    done
    wait
}
deadline=$((SECONDS + 120))
while :; do
    rm -f "$TMP"/ready.*
    check_ready
    ready=$(ls "$TMP" | grep -c '^ready\.' || true)
    echo "Ожидание готовности узлов… $ready из $n_nodes"
    [ "$ready" -ge "$n_nodes" ] && break
    if [ "$SECONDS" -ge "$deadline" ]; then
        echo "Не готовы:" >&2
        for n in $(lab_nodes); do
            [ -e "$TMP/ready.$n" ] || echo "  $n (docker logs $(container "$n"))" >&2
        done
        exit 1
    fi
    sleep 2
done

# Связь: ping через mon0 узлов без DOZOR_DOWN_IFACES: all, не дольше 60 с
targets=()
for n in $(lab_nodes); do
    [ "$(node_env "$n" DOZOR_DOWN_IFACES)" = "all" ] || targets+=("$n")
done
deadline=$((SECONDS + 60))
while :; do
    rm -f "$TMP"/ping.*
    for n in "${targets[@]}"; do
        ( ping -c 1 -W 1 -I mon0 "$(node_ip "$n")" >/dev/null 2>&1 && : >"$TMP/ping.$n" ) &
    done
    wait
    ok=$(ls "$TMP" | grep -c '^ping\.' || true)
    echo "Ожидание связи (STP)… $ok из ${#targets[@]}"
    [ "$ok" -ge "${#targets[@]}" ] && break
    if [ "$SECONDS" -ge "$deadline" ]; then
        echo "Не отвечают:" >&2
        for n in "${targets[@]}"; do
            [ -e "$TMP/ping.$n" ] || echo "  $n ($(node_ip "$n"))" >&2
        done
        exit 1
    fi
    sleep 1
done

# Трапы linkDown/linkUp включаются только теперь: линии при развёртывании поднимаются
# вразнобой, этих событий в трапах быть не должно (contracts/snmp.md)
sleep 1
for n in $(lab_nodes); do
    node_is_switch "$n" && docker exec "$(container "$n")" touch /run/dozor-armed &
done
wait

echo "Стенд запущен. Проверка: bash stand/status.sh"
