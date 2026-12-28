#!/usr/bin/env bash
# Общие функции скриптов стенда. Подключается через `source`, сам не запускается.
# Узлы, адреса, линии и переменные узлов берутся только из stand/lab.clab.yml
# (формат — specs/004-containerlab-stand/contracts/images.md).

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOPO="$ROOT/stand/lab.clab.yml"
LAB=dozor

# Ошибка: сообщение в stderr и выход. die <сообщение> [код]
die() {
    echo "$1" >&2
    exit "${2:-1}"
}

# Текущее время ЧЧ:ММ:СС.ммм; при DOZOR_CTL_UTC=1 (сервер dozor) — RFC 3339 UTC с датой
now() {
    if [ "${DOZOR_CTL_UTC:-}" = "1" ]; then
        date -u +%FT%T.%3NZ
    else
        date +%T.%3N
    fi
}

# Имена узлов по порядку файла (ключи с отступом 4 пробела внутри раздела nodes)
lab_nodes() {
    awk '
        /^  nodes:[ ]*$/ { in_nodes = 1; next }
        in_nodes && /^  [^ ]/ { in_nodes = 0 }
        in_nodes && /^    [^ #][^:]*:[ ]*$/ { sub(/^    /, ""); sub(/:[ ]*$/, ""); print }
    ' "$TOPO"
}

# Номер узла N (1…27) — порядок в файле
node_index() {
    lab_nodes | awk -v n="$1" '$0 == n { print NR; exit }'
}

node_exists() {
    [ -n "$(node_index "$1")" ]
}

# Значение поля узла из блока nodes.<узел> (без кавычек): _node_field <узел> <отступ> <ключ>
_node_field() {
    awk -v node="$1" -v key="$2" '
        /^  nodes:[ ]*$/ { in_nodes = 1; next }
        in_nodes && /^  [^ ]/ { in_nodes = 0 }
        !in_nodes { next }
        /^    [^ #]/ { cur = $0; sub(/^    /, "", cur); sub(/:[ ]*$/, "", cur); next }
        cur == node && index($0, key ":") > 0 {
            line = $0
            sub(/^ +/, "", line)
            if (index(line, key ":") != 1) next
            sub(/^[^:]*:[ ]*/, "", line)
            sub(/[ ]+#.*$/, "", line)
            gsub(/^"|"$/, "", line)
            print line
            exit
        }
    ' "$TOPO"
}

node_ip() { _node_field "$1" DOZOR_IP; }

# node_env <узел> <ПЕРЕМЕННАЯ> — значение переменной узла (пусто, если нет)
node_env() { _node_field "$1" "$2"; }

node_image() { _node_field "$1" image; }

node_is_switch() {
    case "$(node_image "$1")" in
        dozor-stand-switch*) return 0 ;;
        *) return 1 ;;
    esac
}

# Линии: строки «узел:порт узел:порт»
lab_links() {
    sed -n 's/^ *- endpoints: *\["\([^"]*\)", *"\([^"]*\)"\].*/\1 \2/p' "$TOPO"
}

# Порт подключён линией (иначе — свободный): port_linked <узел> <ethN>
port_linked() {
    lab_links | awk -v p="$1:$2" '$1 == p || $2 == p { found = 1 } END { exit !found }'
}

require_switch() {
    node_is_switch "$1" || die "Узел $1 — не коммутатор"
}

container() {
    echo "clab-$LAB-$1"
}

stand_running() {
    [ -n "$(docker ps --filter "name=^clab-$LAB-" --filter status=running -q 2>/dev/null)" ]
}

require_running() {
    stand_running || die "Стенд не запущен. Поднимите его: bash stand/up.sh" 2
}

# Порты данных живого контейнера (eth1+) по порядку номера: node_data_ifaces <узел>
node_data_ifaces() {
    docker exec "$(container "$1")" ip -o link show 2>/dev/null \
        | sed -n 's/^[0-9]*: \(eth[1-9][0-9]*\)[@:].*/\1/p' \
        | sort -V
}
