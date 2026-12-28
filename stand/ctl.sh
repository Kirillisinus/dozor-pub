#!/usr/bin/env bash
# Имитация отказов на стенде: bash stand/ctl.sh <действие> [аргументы]
# Контракт — specs/004-containerlab-stand/contracts/cli.md.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

# Символьная ширина колонок status (нужна UTF-8)
export LC_ALL=C.UTF-8 2>/dev/null || true

usage_text() {
    cat <<'EOF'
Использование: bash stand/ctl.sh <действие> [аргументы]
Действия:
  node-down <узел>                          выключить все порты данных узла
  node-up <узел>                            включить все порты данных узла
  link-down <узел> <ethN>                   выключить порт
  link-up <узел> <ethN>                     включить порт
  degrade <узел> <ethN> <потери> <задержка> потери 0–100 %, задержка 0–10000 мс
  clear <узел> <ethN>                       снять ухудшение порта
  load <узел> <сек> [<Мбит/с>]              поток iperf3 к srv-1
  bg-on                                     включить фоновый трафик
  bg-off                                    выключить фоновый трафик
  connect-new                               подключить новое оборудование
  hang <узел>                               «зависание» узла
  unhang <узел>                             снять «зависание»
  reboot <коммутатор> [<сек>]               имитация перезагрузки (5–300 с, по умолчанию 20)
  errors <коммутатор> <ethN> <в сек>        рост ошибок приёма порта
  lldp-off <коммутатор> <ethN>              выключить LLDP на порту
  lldp-on <коммутатор> <ethN>               включить LLDP на порту
  restore-all [--demo]                      вернуть исходное состояние
  status                                    состояние узлов и линий
EOF
}

# Ошибка аргументов: сообщение и подсказка в stderr, код 1
fail() {
    echo "$1" >&2
    usage_text >&2
    exit 1
}

# Контейнер узла: dx <узел> <команда…>
dx() {
    local n="$1"
    shift
    docker exec "$(container "$n")" "$@"
}

# Строка результата: время берётся перед изменением (T), report <действие и аргументы> <что сделано>
T=""
stamp() { T="$(now)"; }
report() { echo "$T  $1 — $2"; }

need_args() { # need_args <получено> <нужно> <образец>
    [ "$1" -eq "$2" ] || fail "Неверное число аргументов: $3"
}

check_node() {
    node_exists "$1" || fail "Неизвестный узел: $1"
}

check_iface() { # check_iface <узел> <ethN>
    if [ "$2" = "eth0" ]; then
        fail "eth0 — служебный интерфейс Containerlab, действие над ним запрещено"
    fi
    local ifs
    ifs="$(node_data_ifaces "$1" | tr '\n' ' ')"
    ifs="${ifs% }"
    case " $ifs " in
        *" $2 "*) ;;
        *) fail "Узел $1 не имеет порта $2 (порты данных: $ifs)" ;;
    esac
}

check_int() { # check_int <значение> <мин> <макс> <сообщение>
    if ! [[ "$1" =~ ^[0-9]{1,9}$ ]] || [ $((10#$1)) -lt "$2" ] || [ $((10#$1)) -gt "$3" ]; then
        fail "$4: $1"
    fi
}

is_rebooting() { dx "$1" test -e /run/dozor-reboot 2>/dev/null; }
is_hung() { dx "$1" test -e /run/dozor-hang 2>/dev/null; }

check_not_rebooting() {
    if is_rebooting "$1"; then
        fail "Узел $1 перезагружается, повторите позже"
    fi
}

# Порты данных узла, административно включённые (флаг UP)
up_ifaces() {
    dx "$1" ip -o link show | awk '{
        n = $2; sub(/[@:].*/, "", n)
        if (n !~ /^eth[1-9][0-9]*$/) next
        if (match($0, /<[^>]*>/) && substr($0, RSTART, RLENGTH) ~ /[<,]UP[,>]/) print n
    }' | sort -V
}

iface_up() {
    local ups
    ups="$(up_ifaces "$1" | tr '\n' ' ')"
    case " $ups " in
        *" $2 "*) return 0 ;;
        *) return 1 ;;
    esac
}

set_ifaces() { # set_ifaces <узел> up|down <порт…>
    local n="$1" st="$2"
    shift 2
    dx "$n" sh -c 'st=$1; shift; for i in "$@"; do ip link set "$i" "$st"; done' sh "$st" "$@"
}

# ---------- действия ----------

act_node_ud() { # act_node_ud down|up <узел>
    local dir="$1" n="$2" all ups todo count
    all="$(node_data_ifaces "$n")"
    count=$(echo "$all" | grep -c . || true)
    ups="$(up_ifaces "$n")"
    if [ "$dir" = down ]; then
        todo="$ups"
    else
        todo="$(comm -23 <(echo "$all" | sort) <(echo "$ups" | sort) | sort -V)"
    fi
    stamp
    if [ -z "$todo" ]; then
        if [ "$dir" = down ]; then report "node-$dir $n" "уже отключён"; else report "node-$dir $n" "уже включён"; fi
        return 0
    fi
    # shellcheck disable=SC2086
    set_ifaces "$n" "$dir" $todo
    if [ "$dir" = down ]; then
        report "node-$dir $n" "все порты данных отключены ($count)"
    else
        report "node-$dir $n" "все порты данных включены ($count)"
    fi
}

act_link_ud() { # act_link_ud down|up <узел> <ethN>
    local dir="$1" n="$2" i="$3" is_up=0
    iface_up "$n" "$i" && is_up=1
    stamp
    if [ "$dir" = down ] && [ "$is_up" = 0 ]; then
        report "link-down $n $i" "уже отключён"
        return 0
    fi
    if [ "$dir" = up ] && [ "$is_up" = 1 ]; then
        report "link-up $n $i" "уже включён"
        return 0
    fi
    set_ifaces "$n" "$dir" "$i"
    if [ "$dir" = down ]; then report "link-down $n $i" "порт отключён"; else report "link-up $n $i" "порт включён"; fi
}

# Зависший оконечный узел: eth1 держит netem зависания (R-21)
check_not_hung_host() { # <узел> <ethN>
    if ! node_is_switch "$1" && [ "$2" = eth1 ] && is_hung "$1"; then
        fail "Узел $1 завис, сначала unhang"
    fi
}

act_degrade() {
    local n="$1" i="$2" p="$3" d="$4"
    check_int "$p" 0 100 "Потери должны быть целым числом от 0 до 100"
    check_int "$d" 0 10000 "Задержка должна быть целым числом от 0 до 10000 мс"
    check_not_hung_host "$n" "$i"
    stamp
    dx "$n" dozor-shape "$i" "$((10#$p))" "$((10#$d))"
    report "degrade $n $i $p $d" "потери $((10#$p)) %, задержка $((10#$d)) мс"
}

act_clear() {
    local n="$1" i="$2"
    check_not_hung_host "$n" "$i"
    if ! dx "$n" tc qdisc show dev "$i" | grep -q netem; then
        stamp
        report "clear $n $i" "ухудшения не было"
        return 0
    fi
    stamp
    dx "$n" dozor-shape "$i"
    report "clear $n $i" "ухудшение снято"
}

act_hang() {
    local n="$1"
    if is_hung "$n"; then
        stamp
        report "hang $n" "уже завис"
        return 0
    fi
    stamp
    if node_is_switch "$n"; then
        dx "$n" sh -c 'ip link set br0 down; touch /run/dozor-hang'
        report "hang $n" "узел завис (порты включены)"
    else
        dx "$n" sh -c 'dozor-shape eth1 100 0; touch /run/dozor-hang'
        report "hang $n" "узел завис"
    fi
}

act_unhang() {
    local n="$1"
    if ! is_hung "$n"; then
        stamp
        report "unhang $n" "не был завис"
        return 0
    fi
    stamp
    if node_is_switch "$n"; then
        dx "$n" sh -c 'ip link set br0 up; rm -f /run/dozor-hang'
    else
        dx "$n" sh -c 'dozor-shape eth1; rm -f /run/dozor-hang'
    fi
    report "unhang $n" "узел работает"
}

act_reboot() {
    local n="$1" sec="${2:-20}"
    check_int "$sec" 5 300 "Длительность перезагрузки должна быть целым числом от 5 до 300 с"
    sec=$((10#$sec))
    stamp
    docker exec -d "$(container "$n")" dozor-reboot "$sec"
    report "reboot $n${2:+ $2}" "перезагрузка на $sec с"
}

act_load() { # act_load <узел> <сек> [<Мбит/с>]
    local n="$1" sec="$2" rate="${3:-}" srv port pat mbit=""
    [ "$n" != srv-1 ] || fail "Источник совпадает с получателем: srv-1"
    check_int "$sec" 1 3600 "Длительность должна быть целым числом от 1 до 3600 с"
    if [ -n "$rate" ]; then
        check_int "$rate" 1 100 "Скорость должна быть целым числом от 1 до 100 Мбит/с"
        rate=$((10#$rate))
        mbit="-b ${rate}M"
    fi
    sec=$((10#$sec))
    srv="$(node_ip srv-1)"
    port=$((5200 + $(node_index "$n")))
    pat="^iperf3 -c $srv -p $port "
    dx "$n" pkill -f "$pat" 2>/dev/null || true
    stamp
    # shellcheck disable=SC2086
    docker exec -d "$(container "$n")" timeout -s KILL "$sec" iperf3 -c "$srv" -p "$port" -t "$sec" --connect-timeout 2000 $mbit
    sleep 2.5
    if ! dx "$n" pgrep -f "$pat" >/dev/null 2>&1; then
        sleep 1
        # shellcheck disable=SC2086
        docker exec -d "$(container "$n")" timeout -s KILL "$sec" iperf3 -c "$srv" -p "$port" -t "$sec" --connect-timeout 2000 $mbit
        sleep 2.5
        if ! dx "$n" pgrep -f "$pat" >/dev/null 2>&1; then
            echo "Поток не установлен: srv-1 недоступен" >&2
            return 1
        fi
    fi
    report "load $*" "поток к srv-1 (порт $port) на $sec с${rate:+ со скоростью $rate Мбит/с}"
}

# Пары фонового трафика: ПК сервер (data-model.md §5)
BG_PAIRS="pc-d1-1:srv-1 pc-d2-1:srv-2 pc-d3-1:srv-1 pc-d4-1:srv-2"

act_bg_on() {
    local tmp pair pc srv started=0 had=0
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' RETURN
    stamp
    for pair in $BG_PAIRS; do
        pc="${pair%%:*}"
        srv="${pair##*:}"
        (
            if dx "$pc" pgrep -f "[d]ozor-bg" >/dev/null 2>&1; then
                echo had >"$tmp/$pc"
            else
                docker exec -d "$(container "$pc")" dozor-bg "$(node_ip "$srv")" "$((5300 + $(node_index "$pc")))"
                echo started >"$tmp/$pc"
            fi
        ) &
    done
    wait
    for pair in $BG_PAIRS; do
        if [ "$(cat "$tmp/${pair%%:*}")" = started ]; then started=$((started + 1)); else had=$((had + 1)); fi
    done
    report "bg-on" "фоновый трафик включён (запущено $started, уже работало $had)"
}

act_bg_off() {
    local pair
    stamp
    for pair in $BG_PAIRS; do
        dx "${pair%%:*}" sh -c 'pkill -f "[d]ozor-bg"; pkill -f "[i]perf3 -c .* -p 53"; exit 0' &
    done
    wait
    report "bg-off" "фоновый трафик выключен"
}

act_errors() { # act_errors <коммутатор> <ethN> <в сек>
    local n="$1" i="$2" rate="$3" cur
    check_int "$rate" 0 10000 "Число ошибок должно быть целым числом от 0 до 10000 в секунду"
    rate=$((10#$rate))
    cur="$(dx "$n" sh -c "cat /run/dozor-errors/$i 2>/dev/null | cut -d' ' -f1" || true)"
    stamp
    if [ "$rate" = 0 ] && [ "${cur:-0}" = 0 ]; then
        report "errors $n $i 0" "имитации не было"
        return 0
    fi
    dx "$n" dozor-errors set "$i" "$rate"
    if [ "$rate" = 0 ]; then
        report "errors $n $i 0" "рост ошибок остановлен"
    else
        report "errors $n $i $rate" "ошибки приёма $rate/с"
    fi
}

# Подключение нового оборудования: узлы и порты — из DOZOR_DOWN_IFACES в lab.clab.yml
act_connect_new() {
    local tmp n env ports ups p todo any=0 sw list="" summary=""
    # проверки до изменений (FR-026)
    for n in $lab_list; do
        env="$(node_env "$n" DOZOR_DOWN_IFACES)"
        [ -n "$env" ] || continue
        node_is_switch "$n" && check_not_rebooting "$n"
    done
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' RETURN
    for n in $lab_list; do
        env="$(node_env "$n" DOZOR_DOWN_IFACES)"
        [ -n "$env" ] || continue
        if [ "$env" = all ]; then
            ports="$(node_data_ifaces "$n" | tr '\n' ' ')"
        else
            ports="$env"
        fi
        ports="${ports% }"
        ups=" $(up_ifaces "$n" | tr '\n' ' ') "
        todo=""
        for p in $ports; do
            case "$ups" in *" $p "*) ;; *) todo="$todo $p" ;; esac
        done
        todo="${todo# }"
        echo "$ports" >"$tmp/all-$n"
        echo "$todo" >"$tmp/todo-$n"
        list="$list $n"
    done
    stamp
    for n in $list; do
        todo="$(cat "$tmp/todo-$n")"
        [ -n "$todo" ] || continue
        any=1
        # shellcheck disable=SC2086
        set_ifaces "$n" up $todo &
    done
    wait
    if [ "$any" = 0 ]; then
        report "connect-new" "уже подключено"
        return 0
    fi
    for n in $list; do
        ports="$(cat "$tmp/all-$n")"
        if [ "$(wc -w <"$tmp/all-$n")" -gt 1 ] && [ "$(node_env "$n" DOZOR_DOWN_IFACES)" = all ]; then
            p="${ports%% *}…${ports##* }"
        else
            p="${ports// /, }"
        fi
        if node_is_switch "$n" && [ "$(node_env "$n" DOZOR_DOWN_IFACES)" = all ]; then
            summary="${summary:+$summary, }$n ($p)"
        elif node_is_switch "$n"; then
            summary="${summary:+$summary, }$n:${ports// /, $n:}"
        else
            summary="${summary:+$summary, }$n ($p)"
        fi
    done
    report "connect-new" "включены $summary"
}

act_lldp_off() { # <коммутатор> <ethN>
    local n="$1" i="$2"
    stamp
    if dx "$n" test -e "/run/dozor-lldp-off/$i" 2>/dev/null; then
        report "lldp-off $n $i" "уже выключен"
        return 0
    fi
    dx "$n" sh -c 'lldpcli configure ports "$1" lldp status disabled && touch "/run/dozor-lldp-off/$1"' sh "$i"
    report "lldp-off $n $i" "LLDP на порту выключен (линия работает)"
}

act_lldp_on() { # <коммутатор> <ethN>
    local n="$1" i="$2"
    stamp
    if ! dx "$n" test -e "/run/dozor-lldp-off/$i" 2>/dev/null; then
        report "lldp-on $n $i" "уже включён"
        return 0
    fi
    dx "$n" sh -c 'lldpcli configure ports "$1" lldp status rx-and-tx && rm -f "/run/dozor-lldp-off/$1"' sh "$i"
    report "lldp-on $n $i" "LLDP на порту включён"
}

# Дождаться окончания идущих reboot (не дольше момента окончания + 10 с)
wait_reboots() {
    local n end deadline
    for n in $(lab_nodes); do
        node_is_switch "$n" || continue
        end="$(dx "$n" cat /run/dozor-reboot 2>/dev/null || true)"
        [ -n "$end" ] || continue
        echo "Ожидание перезагрузки $n…"
        deadline=$((end + 10))
        while is_rebooting "$n" && [ "$(date +%s)" -lt "$deadline" ]; do
            sleep 0.5
        done
    done
}

act_restore_all() {
    local demo="$1" tmp n down_env down up all i failed=""
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' RETURN
    wait_reboots
    stamp
    for n in $lab_list; do
        (
            all="$(node_data_ifaces "$n" | tr '\n' ' ')"
            down=""
            up="$all"
            if [ "$demo" = 1 ]; then
                down_env="$(node_env "$n" DOZOR_DOWN_IFACES)"
                if [ "$down_env" = all ]; then
                    down="$all"
                    up=""
                elif [ -n "$down_env" ]; then
                    down=""
                    up=""
                    for i in $all; do
                        case " $down_env " in
                            *" $i "*) down="$down $i" ;;
                            *) up="$up $i" ;;
                        esac
                    done
                fi
            fi
            sw=0
            node_is_switch "$n" && sw=1
            rc=0
            dx "$n" sh -c '
                down="$1"; up="$2"; sw="$3"
                for i in $down; do ip link set "$i" down; done
                for i in $up; do ip link set "$i" up; done
                for i in $down $up; do dozor-shape "$i"; done
                if [ "$sw" = 1 ]; then
                    ip link set br0 up
                    for i in $down $up; do dozor-errors set "$i" 0; done
                    for f in /run/dozor-lldp-off/*; do
                        [ -e "$f" ] || continue
                        lldpcli configure ports "$(basename "$f")" lldp status rx-and-tx
                        rm -f "$f"
                    done
                fi
                rm -f /run/dozor-hang
                pkill -f "[d]ozor-bg"
                pkill -f "[i]perf3 -c"
                exit 0
            ' sh "$down" "$up" "$sw" >"$tmp/$n.out" 2>&1 || rc=$?
            echo "$rc" >"$tmp/$n.rc"
        ) &
    done
    wait
    for n in $lab_list; do
        if [ "$(cat "$tmp/$n.rc" 2>/dev/null || echo 1)" != 0 ]; then
            failed="$failed $n"
        fi
    done
    if [ -n "$failed" ]; then
        echo "Ошибка restore-all на узлах:$failed" >&2
        for n in $failed; do
            sed "s/^/  $n: /" "$tmp/$n.out" >&2 || true
        done
        return 1
    fi
    if [ "$demo" = 1 ]; then
        report "restore-all --demo" "исходное состояние: ухудшения, зависания, ошибки и нагрузка сняты; acc5, pc-d5-1, dist2:eth4 отключены"
    else
        report "restore-all" "все порты включены, ухудшения, зависания, ошибки и нагрузка сняты, LLDP включён"
    fi
}

# ---------- status ----------

# Состояние порта: ↑ ↓ ⇣ ○ ⊘ — по строке «имя adm car brstate»
port_symbol() { # <узел> <ethN> <adm> <car> <brstate>
    if [ "$3" = 0 ]; then
        echo "↓"
    elif [ "$5" = 4 ]; then
        echo "⊘"
    elif [ "$4" = 0 ]; then
        if [[ $'\n'"$LINKED"$'\n' == *$'\n'"$1:$2"$'\n'* ]]; then echo "⇣"; else echo "○"; fi
    else
        echo "↑"
    fi
}

pad() { # pad <строка> <ширина>
    local s="$1" w="$2" k
    k=$((w - ${#s}))
    [ "$k" -lt 0 ] && k=0
    printf '%s%*s' "$s" "$k" ''
}

node_status() { # node_status <узел> <каталог>
    local n="$1" tmp="$2" st raw label feats="" ports="" line sym i adm car br
    st="$(docker inspect -f '{{.State.Status}}' "$(container "$n")" 2>/dev/null || echo "")"
    case "$st" in
        running) label="работает" ;;
        "") label="нет" ;;
        *) label="остановлен" ;;
    esac
    : >"$tmp/p-$n"
    if [ "$st" = running ]; then
        raw="$(dx "$n" sh -c '
            ip -o link show | sed "s/^/L /"
            tc qdisc show | sed "s/^/Q /"
            for s in /sys/class/net/eth*/brport/state; do
                [ -e "$s" ] || continue
                echo "B $(echo "$s" | cut -d/ -f5) $(cat "$s")"
            done
            [ -e /run/dozor-hang ] && echo H
            [ -e /run/dozor-reboot ] && echo "R $(cat /run/dozor-reboot)"
            for f in /run/dozor-errors/*; do [ -e "$f" ] && echo "E $(basename "$f") $(cat "$f")"; done
            for f in /run/dozor-lldp-off/*; do [ -e "$f" ] && echo "O $(basename "$f")"; done
            pgrep -f "[d]ozor-bg" >/dev/null && echo G
            exit 0
        ' 2>/dev/null || true)"
        local hung=0 reb="" bg=0
        grep -qx H <<<"$raw" && hung=1
        reb="$(sed -n 's/^R //p' <<<"$raw")"
        grep -qx G <<<"$raw" && bg=1
        if [ -n "$reb" ]; then label="перезагр."; elif [ "$hung" = 1 ]; then label="завис"; fi
        # порты
        while read -r i adm car; do
            br="$(sed -n "s/^B $i //p" <<<"$raw" | head -n1)"
            sym="$(port_symbol "$n" "$i" "$adm" "$car" "${br:-}")"
            echo "$i $sym" >>"$tmp/p-$n"
        done < <(awk '$1 == "L" {
            nm = $3; sub(/[@:].*/, "", nm)
            if (nm !~ /^eth[1-9][0-9]*$/) next
            fl = ""
            if (match($0, /<[^>]*>/)) fl = substr($0, RSTART, RLENGTH)
            print nm, (fl ~ /[<,]UP[,>]/ ? 1 : 0), (fl ~ /LOWER_UP/ ? 1 : 0)
        }' <<<"$raw" | sort -V)
        # особенности
        if [ "$(node_env "$n" DOZOR_SNMP_VERSION)" = 3 ]; then feats="SNMPv3"; fi
        add() { feats="${feats:+$feats; }$1"; }
        if [ -n "$reb" ]; then add "до $(date -d "@$reb" +%T)"; fi
        while read -r dev loss delay; do
            [ -n "$dev" ] || continue
            if [ "$hung" = 1 ] && [ "$dev" = eth1 ] && ! node_is_switch "$n"; then continue; fi
            add "$dev: потери $loss, задержка $delay мс"
        done < <(awk '$1 == "Q" && $3 == "netem" {
            dev = ""; delay = "0"; loss = "0%"
            for (i = 1; i <= NF; i++) {
                if ($i == "dev") dev = $(i + 1)
                if ($i == "delay") delay = $(i + 1)
                if ($i == "loss") loss = $(i + 1)
            }
            if (delay ~ /ms$/) sub(/ms$/, "", delay)
            else if (delay ~ /us$/) { sub(/us$/, "", delay); delay = delay / 1000 }
            else if (delay ~ /s$/) { sub(/s$/, "", delay); delay = delay * 1000 }
            print dev, loss, delay
        }' <<<"$raw")
        while read -r _ dev rate _; do
            if [ "${rate:-0}" != 0 ]; then add "$dev: ошибки $rate/с"; fi
        done < <(grep '^E ' <<<"$raw" || true)
        while read -r _ dev; do add "$dev: LLDP выкл."; done < <(grep '^O ' <<<"$raw" || true)
        if [ "$bg" = 1 ]; then add "фон"; fi
        echo "$bg" >"$tmp/g-$n"
    else
        echo 0 >"$tmp/g-$n"
    fi
    echo "$label" >"$tmp/c-$n"
    echo "$feats" >"$tmp/f-$n"
}

act_status() {
    local tmp n line a b sa sb ends off st g any=0 syms
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' RETURN
    LINKED="$(lab_links | tr ' ' '\n')"
    for n in $lab_list; do
        node_status "$n" "$tmp" &
    done
    wait

    echo "Узлы:"
    echo "  $(pad Узел 9) $(pad Контейнер 10) $(pad Порты 47) Особенности"
    declare -A SYM=()
    for n in $lab_list; do
        syms=""
        while read -r i s; do
            SYM["$n:$i"]="$s"
            syms="${syms:+$syms }$i$s"
        done <"$tmp/p-$n"
        echo "  $(pad "$n" 9) $(pad "$(cat "$tmp/c-$n")" 10) $(pad "$syms" 47) $(cat "$tmp/f-$n")" | sed 's/ *$//'
        if [ "$(cat "$tmp/g-$n")" = 1 ]; then any=1; fi
    done

    if ip -o link show mon0 2>/dev/null | grep -q '<[^>]*[<,]UP[,>]'; then SYM["host:mon0"]="↑"; else SYM["host:mon0"]="↓"; fi

    echo "Линии:"
    while read -r a b; do
        sa="${SYM[$a]:-↓}"
        sb="${SYM[$b]:-↓}"
        if [ "$sa$sb" = "↑↑" ]; then
            st="работает"
        elif [[ "$sa$sb" != *↓* && "$sa$sb" != *⇣* ]]; then
            st="работает (резерв)"
        else
            off=""
            if [ "$sa" = "↓" ]; then off="$a"; fi
            if [ "$sb" = "↓" ]; then off="${off:+$off, }$b"; fi
            st="нет связи (выключен: $off)"
        fi
        echo "  $(pad "$a" 12) ↔ $(pad "$b" 12) $st"
    done < <(lab_links)

    if [ "$any" = 1 ]; then echo "Фоновый трафик: включён"; else echo "Фоновый трафик: выключен"; fi
}

# Доступные действия панели из текущего состояния контейнеров.
panel_node_actions() {
    local n="$1" ups srv port
    ups="$(up_ifaces "$n")" || return 1
    if [ -z "$ups" ]; then
        echo node_up
        return
    fi
    echo node_down
    [ "$n" != srv-1 ] || return 0
    srv="$(node_ip srv-1)"
    port=$((5200 + $(node_index "$n")))
    if dx "$n" pgrep -f "^iperf3 -c $srv -p $port " >/dev/null; then
        echo load_running
    else
        echo node_load
    fi
}

panel_link_actions() {
    local pair n iface ups qdisc shape shaped=0 selected_shape=""
    for pair in "$@"; do
        n="${pair%:*}"; iface="${pair#*:}"
        ups="$(up_ifaces "$n")" || return 1
        if ! grep -Fxq "$iface" <<<"$ups"; then
            echo link_up
            return
        fi
    done
    echo link_down
    for pair in "$@"; do
        n="${pair%:*}"; iface="${pair#*:}"
        qdisc="$(dx "$n" tc qdisc show dev "$iface")" || return 1
        shape="$(awk '$2 == "netem" {
            loss = 0; delay = ""
            for (i = 1; i < NF; i++) {
                if ($i == "loss") loss = $(i + 1) + 0
                if ($i == "delay") delay = $(i + 1)
            }
            if (loss == 30 && (delay == "" || delay ~ /^0(ms|us|s)$/)) print "link_loss"
            else if (loss == 0 && delay ~ /^200(\.0+)?ms$/) print "link_delay"
            else print "other"
        }' <<<"$qdisc")"
        if [ "$pair" = "$1" ]; then selected_shape="$shape"; fi
        if [ -n "$shape" ]; then shaped=1; fi
    done
    if [ "$selected_shape" != link_loss ]; then echo link_loss; fi
    if [ "$selected_shape" != link_delay ]; then echo link_delay; fi
    if [ "$shaped" = 1 ]; then echo link_clear; fi
    return 0
}

panel_general_actions() {
    local pair n env ports ups p bg=0
    echo restore_all
    for pair in $BG_PAIRS; do
        if dx "${pair%:*}" pgrep -f '[d]ozor-bg' >/dev/null; then
            bg=1
            break
        fi
    done
    if [ "$bg" = 1 ]; then echo bg_off; else echo bg_on; fi

    for n in $lab_list; do
        env="$(node_env "$n" DOZOR_DOWN_IFACES)"
        [ -n "$env" ] || continue
        ports="$env"
        if [ "$env" = all ]; then ports="$(node_data_ifaces "$n")" || return 1; fi
        ups="$(up_ifaces "$n")" || return 1
        for p in $ports; do
            if ! grep -Fxq "$p" <<<"$ups"; then
                echo connect_new
                return
            fi
        done
    done
}

# ---------- разбор действия ----------

action="${1:-help}"
[ $# -gt 0 ] && shift

case "$action" in
    help | -h | --help)
        usage_text
        exit 0
        ;;
esac

require_running
lab_list="$(lab_nodes)"

case "$action" in
    node-down | node-up)
        need_args $# 1 "$action <узел>"
        check_node "$1"
        check_not_rebooting "$1"
        act_node_ud "${action#node-}" "$1"
        ;;
    link-down | link-up)
        need_args $# 2 "$action <узел> <ethN>"
        check_node "$1"
        check_iface "$1" "$2"
        check_not_rebooting "$1"
        act_link_ud "${action#link-}" "$1" "$2"
        ;;
    degrade)
        need_args $# 4 "degrade <узел> <ethN> <потери> <задержка>"
        check_node "$1"
        check_iface "$1" "$2"
        check_not_rebooting "$1"
        act_degrade "$@"
        ;;
    clear)
        need_args $# 2 "clear <узел> <ethN>"
        check_node "$1"
        check_iface "$1" "$2"
        check_not_rebooting "$1"
        act_clear "$@"
        ;;
    hang | unhang)
        need_args $# 1 "$action <узел>"
        check_node "$1"
        check_not_rebooting "$1"
        "act_$action" "$1"
        ;;
    reboot)
        [ $# -ge 1 ] && [ $# -le 2 ] || fail "Неверное число аргументов: reboot <коммутатор> [<сек>]"
        check_node "$1"
        require_switch "$1"
        check_not_rebooting "$1"
        act_reboot "$@"
        ;;
    restore-all)
        demo=0
        if [ $# -eq 1 ] && [ "$1" = "--demo" ]; then
            demo=1
        elif [ $# -ne 0 ]; then
            fail "Неверные аргументы: restore-all [--demo]"
        fi
        act_restore_all "$demo"
        ;;
    status)
        need_args $# 0 "status"
        act_status
        ;;
    panel-actions)
        case "${1:-}" in
            node) panel_node_actions "$2" ;;
            link) shift; panel_link_actions "$@" ;;
            general) panel_general_actions ;;
            *) fail "Неверные аргументы: panel-actions" ;;
        esac
        ;;
    load)
        [ $# -ge 2 ] && [ $# -le 3 ] || fail "Неверное число аргументов: load <узел> <сек> [<Мбит/с>]"
        check_node "$1"
        check_not_rebooting "$1"
        act_load "$@"
        ;;
    bg-on | bg-off)
        need_args $# 0 "$action"
        "act_${action//-/_}"
        ;;
    errors)
        need_args $# 3 "errors <коммутатор> <ethN> <в сек>"
        check_node "$1"
        require_switch "$1"
        check_iface "$1" "$2"
        check_not_rebooting "$1"
        act_errors "$@"
        ;;
    connect-new)
        need_args $# 0 "connect-new"
        act_connect_new
        ;;
    lldp-off | lldp-on)
        need_args $# 2 "$action <коммутатор> <ethN>"
        check_node "$1"
        require_switch "$1"
        check_iface "$1" "$2"
        check_not_rebooting "$1"
        "act_${action//-/_}" "$@"
        ;;
    *)
        fail "Неизвестное действие: $action"
        ;;
esac
