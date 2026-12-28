#!/usr/bin/env bash
# Запуск коммутатора: порты → свободные порты → мост со STP → очереди → готовность.
set -uo pipefail

log() { echo "[$(hostname)] $*"; }

data_ifaces() {
    ip -o link show | sed -n 's/^[0-9]*: \(eth[1-9][0-9]*\)[@:].*/\1/p' | sort -V
}

# Шаг 1. Ждём все порты линий не дольше 60 с
want="${CLAB_INTFS:-0}"
have=0
for _ in $(seq 1 120); do
    have=$(data_ifaces | wc -l)
    [ "$have" -ge "$want" ] && break
    sleep 0.5
done
if [ "$have" -lt "$want" ]; then
    log "не дождался интерфейсов: есть $have из $want"
    exit 1
fi
log "интерфейсов: $have"

# Шаг 2. Свободные порты (до DOZOR_PORTS)
if [ -n "${DOZOR_PORTS:-}" ]; then
    if [ "$DOZOR_PORTS" -lt "$want" ]; then
        log "DOZOR_PORTS меньше числа линий"
        exit 1
    fi
    for n in $(seq $((want + 1)) "$DOZOR_PORTS"); do
        ip link add "eth$n" type dummy
        ip link set "eth$n" up
        ip link set "eth$n" carrier off
    done
    log "свободных портов: $((DOZOR_PORTS - want))"
fi

# Шаг 3. Исходно отключённые порты — сразу вниз (до lldpd)
down_list=" ${DOZOR_DOWN_IFACES:-} "
is_down() {
    [ "${DOZOR_DOWN_IFACES:-}" = "all" ] || [[ "$down_list" == *" $1 "* ]]
}
for i in $(data_ifaces); do
    if is_down "$i"; then
        ip link set "$i" down
        log "порт $i выключен"
    fi
done

# Шаг 4. Мост со STP
ip link add br0 type bridge stp_state 1 priority "${DOZOR_STP_PRIORITY:-32768}" \
    forward_delay 200 hello_time 100 max_age 600
for i in $(data_ifaces); do
    ip link set "$i" master br0
    is_down "$i" || ip link set "$i" up
done
ip link set br0 up
ip addr add "$DOZOR_IP/24" dev br0
log "мост br0 со STP, адрес $DOZOR_IP/24"

# Шаг 5. Полоса 100 Мбит/с на каждом порту
for i in $(data_ifaces); do
    dozor-shape "$i"
done
mkdir -p /run/dozor-errors /run/dozor-lldp-off
log "очереди tbf настроены"

# Шаг 6. snmpd и lldpd
name=$(hostname)
mkdir -p /var/agentx /etc/snmp /etc/lldpd.d
{
    echo "agentaddress udp:$DOZOR_IP:161"
    echo "sysName $name"
    if [ -n "${DOZOR_LOCATION:-}" ]; then
        echo "sysLocation $DOZOR_LOCATION"
    else
        # пустая строка: sysLocation без значения оставляет «unknown»
        echo 'override .1.3.6.1.2.1.1.6.0 octet_str ""'
    fi
    echo "master agentx"
    echo "agentXSocket /var/agentx/master"
    for i in $(data_ifaces); do
        echo "interface $i 6 100000000"
    done
    echo "pass_persist -p 10 .1.3.6.1.2.1.2.2.1.14 /usr/local/bin/dozor-errors persist"
    if [ "${DOZOR_SNMP_VERSION:-2c}" = "3" ]; then
        echo "engineID $name"
        echo "createUser $DOZOR_SNMP_V3_USER SHA-256 \"$DOZOR_SNMP_V3_AUTH\" AES \"$DOZOR_SNMP_V3_PRIV\""
        echo "rouser $DOZOR_SNMP_V3_USER priv"
        echo "trapsess -v 3 -u $DOZOR_SNMP_V3_USER -l authPriv -a SHA-256 -A $DOZOR_SNMP_V3_AUTH -x AES -X $DOZOR_SNMP_V3_PRIV 10.10.0.254:162"
    else
        echo "rocommunity public 10.10.0.0/24"
        echo "trap2sink 10.10.0.254:162 public"
    fi
} > /etc/snmp/snmpd.conf
if [ "${DOZOR_SNMP_VERSION:-2c}" = "3" ]; then
    # Начальный engineBoots — время развёртывания (R-19): контейнер после up.sh новый, и без этого
    # счётчик снова 1, а приёмник USM помнит прежнее engineTime и молча отбрасывает трапы
    # («вне окна времени»). Так engineBoots растёт от развёртывания к развёртыванию, как у коммутатора
    # с энергонезависимой памятью; «перезагрузка» прибавляет 1. oldEngineID обязателен: без него snmpd
    # сбрасывает счётчик в 1.
    mkdir -p /var/lib/net-snmp
    printf 'engineBoots %s\noldEngineID 0x80001f8804%s\n' "$(date +%s)" \
        "$(printf '%s' "$name" | od -An -tx1 | tr -d ' \n')" > /var/lib/net-snmp/snmpd.conf
fi
cat > /etc/lldpd.d/dozor.conf <<EOF
configure system hostname $name
configure lldp tx-interval 5
configure lldp portidsubtype ifname
EOF
dozor-services &
services_pid=$!
log "snmpd (SNMP ${DOZOR_SNMP_VERSION:-2c}) и lldpd запущены"

# Шаг 7. Трапы linkDown/linkUp
linkwatch &
linkwatch_pid=$!

# Шаг 8. Gratuitous ARP раз в секунду — быстрое переучивание мостов после STP (R-25)
dozor-announce br0 &

touch /run/dozor-ready
log "готов"
wait "$services_pid" "$linkwatch_pid"
