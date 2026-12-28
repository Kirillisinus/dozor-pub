#!/usr/bin/env bash
# Остановка стенда: удаление лаборатории.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

if ! stand_running && [ ! -d "$ROOT/stand/clab-$LAB" ]; then
    echo "Стенд не был запущен."
    exit 0
fi

sudo -n containerlab destroy -t "$TOPO" --cleanup >/dev/null 2>&1 \
    || die "Не удалось остановить стенд: sudo -n containerlab destroy -t stand/lab.clab.yml --cleanup"
echo "Стенд остановлен."
