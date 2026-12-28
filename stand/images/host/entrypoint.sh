#!/usr/bin/env bash
# Запуск оконечного узла: адрес на eth1, серверы iperf3 (srv-1, srv-2), признак готовности.
set -uo pipefail

log() { echo "[$(hostname)] $*"; }

# Ждём eth1 не дольше 60 с
for _ in $(seq 1 120); do
    ip link show eth1 >/dev/null 2>&1 && break
    sleep 0.5
done
if ! ip link show eth1 >/dev/null 2>&1; then
    log "не дождался интерфейса eth1"
    exit 1
fi

# Исходно отключённые порты — сразу вниз
down_list=" ${DOZOR_DOWN_IFACES:-} "
if [ "${DOZOR_DOWN_IFACES:-}" = "all" ]; then
    for i in $(ip -o link show | sed -n 's/^[0-9]*: \(eth[1-9][0-9]*\)[@:].*/\1/p'); do
        ip link set "$i" down
        log "порт $i выключен"
    done
elif [ -n "${DOZOR_DOWN_IFACES:-}" ]; then
    for i in $DOZOR_DOWN_IFACES; do
        ip link set "$i" down
        log "порт $i выключен"
    done
fi

ip addr add "$DOZOR_IP/24" dev eth1
log "адрес $DOZOR_IP/24 на eth1"
if [ "${DOZOR_DOWN_IFACES:-}" != "all" ] && [[ "$down_list" != *" eth1 "* ]]; then
    ip link set eth1 up
    log "eth1 включён"
fi

if [ "${DOZOR_IPERF_SERVER:-}" = "1" ]; then
    for p in $(seq 5201 5230) $(seq 5301 5330); do
        iperf3 -s -D --rcv-timeout 5000 -p "$p"
    done
    log "серверы iperf3 запущены (5201–5230, 5301–5330)"
fi

# Gratuitous ARP раз в секунду — быстрое переучивание мостов после STP (R-25)
dozor-announce eth1 &

touch /run/dozor-ready
log "готов"
exec sleep infinity
