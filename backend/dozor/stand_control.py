"""Панель управления стендом: вызов stand/ctl.sh, разбор вывода, журнал и рассылка.

Решения — specs/005-stand-control-panel/research.md. Логика действий остаётся в ctl.sh;
здесь — очередь, запуск, перевод ошибок, запись в stand_action и публикация в шину.
"""

import asyncio
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dozor.bus import EventBus
from dozor.models import AppUser, Link, Node, StandAction
from dozor.stand_measurements import (
    LINK_DIRECTIONS,
    NODE_DIRECTIONS,
    StandMeasurements,
    duration_seconds,
)
from dozor.stand_schemas import StandActionOut

logger = logging.getLogger(__name__)

# Технические пределы модуля, не параметры мониторинга (II.8 касается опроса)
CTL_PATH = "/opt/dozor/stand/ctl.sh"
CALL_TIMEOUT_S = 330
DIAG_TIMEOUT_S = 10

NODE_RE = re.compile(r"^[a-z0-9-]{1,50}$")
IFACE_RE = re.compile(r"^eth[0-9]{1,3}$")
_REPORT_RE = re.compile(r"^(\S+)  .+? — (.+)$")

MSG_NO_DOCKER = "Нет доступа к Docker"
MSG_NODE_UNKNOWN = "Узел стенда {} не найден"
MSG_NO_CONTAINER = "Контейнер clab-dozor-{} не найден — стенд запущен?"
MSG_NO_STAND = "Стенд не запущен: контейнеры clab-dozor-* не найдены"
MSG_CTL_CODE = "Ошибка ctl.sh (код {})"
MSG_UNEXPECTED = "Неожиданный ответ ctl.sh: {}"
MSG_TIMEOUT = "Нет ответа от стенда за 330 с"
MSG_NO_CTL = "Нет файла стенда /opt/dozor/stand/ctl.sh"

_UNKNOWN_NODE_RE = re.compile(r"^Неизвестный узел: (\S+)")

# (вызовы ctl.sh, узел стенда, порт, наименование объекта)
Built = tuple[list[list[str]], str | None, str | None, str | None]
# Построитель вызовов действия: (node, link, nodes_by_id) -> Built; наполняется в историях 005
Builder = Callable[[Node | None, Link | None, dict[int, Node]], Built]
BUILDERS: dict[str, Builder] = {}

# Команды ctl.sh над портом: в результате действия порт ставится впереди (acc1:eth1 — …)
PORT_CALLS = {"link-down", "link-up", "degrade", "clear"}

MSG_NO_STAND_NAME = "У узла не указано имя узла стенда"
MSG_NO_LINK_ENDS = "У линии не указаны интерфейсы концов и имена узлов стенда"
MSG_BAD_NODE = "Недопустимое имя узла стенда: {}"
MSG_BAD_IFACE = "Недопустимый интерфейс: {}"


class ActionRejected(Exception):
    """Действие отклонено без запуска ctl.sh (409, в журнал не пишется)."""


def _stand_name(node: Node) -> str:
    name = node.stand_name
    if not name:
        raise ActionRejected(MSG_NO_STAND_NAME)
    if not NODE_RE.match(name):
        raise ActionRejected(MSG_BAD_NODE.format(name))
    return name


def node_object_name(node: Node) -> str:
    return f"{node.name} ({node.stand_name})" if node.stand_name else node.name


def _end_name(node: Node | None, iface: str | None) -> str:
    if node is None:
        return "—"
    inner = ":".join(p for p in (node.stand_name, iface) if p)
    return f"{node.name} ({inner})" if inner else node.name


def link_object_name(link: Link, node_a: Node | None, node_b: Node | None) -> str:
    return f"{_end_name(node_a, link.iface_a_name)} — {_end_name(node_b, link.iface_b_name)}"


def usable_ends(link: Link, node_a: Node | None, node_b: Node | None) -> list[tuple[str, str]]:
    """Концы линии (узел стенда, порт), у которых есть и имя узла, и интерфейс."""
    ends = []
    for node, iface in ((node_a, link.iface_a_name), (node_b, link.iface_b_name)):
        if node is None or not node.stand_name or not iface:
            continue
        if not NODE_RE.match(node.stand_name):
            raise ActionRejected(MSG_BAD_NODE.format(node.stand_name))
        if not IFACE_RE.match(iface):
            raise ActionRejected(MSG_BAD_IFACE.format(iface))
        ends.append((node.stand_name, iface))
    if not ends:
        raise ActionRejected(MSG_NO_LINK_ENDS)
    return ends


def _node_builder(command: str) -> Builder:
    def build(node, link, nodes_by_id):
        if node is None:
            raise ActionRejected(MSG_NO_STAND_NAME)
        s = _stand_name(node)
        return [[command, s]], s, None, node_object_name(node)

    return build


def _link_builder(command: str, all_ends: bool, extra: list[str] | None = None) -> Builder:
    def build(node, link, nodes_by_id):
        if link is None:
            raise ActionRejected(MSG_NO_LINK_ENDS)
        node_a, node_b = nodes_by_id.get(link.node_a_id), nodes_by_id.get(link.node_b_id)
        ends = usable_ends(link, node_a, node_b)
        if not all_ends:
            ends = ends[:1]
        calls = [[command, s, eth, *(extra or [])] for s, eth in ends]
        return calls, ends[0][0], ends[0][1], link_object_name(link, node_a, node_b)

    return build


def _general_builder(*args: str) -> Builder:
    """Общее действие стенда: без объекта, поля объекта пустые."""

    def build(node, link, nodes_by_id):
        return [list(args)], None, None, None

    return build


LOAD_SINK = "srv-1"  # получатель нагрузки в ctl.sh load
LOAD_SECONDS = "60"
MSG_LOAD_SINK = "Источник совпадает с получателем: {}"


def _load_builder(node, link, nodes_by_id):
    if node is None:
        raise ActionRejected(MSG_NO_STAND_NAME)
    s = _stand_name(node)
    if s == LOAD_SINK:
        raise ActionRejected(MSG_LOAD_SINK.format(s))
    return [["load", s, LOAD_SECONDS]], s, None, node_object_name(node)


BUILDERS.update(
    {
        "node_down": _node_builder("node-down"),
        "node_up": _node_builder("node-up"),
        "node_load": _load_builder,
        "link_down": _link_builder("link-down", all_ends=False),
        "link_up": _link_builder("link-up", all_ends=True),
        "link_loss": _link_builder("degrade", False, ["30", "0"]),
        "link_delay": _link_builder("degrade", False, ["0", "200"]),
        "link_clear": _link_builder("clear", all_ends=True),
        "bg_on": _general_builder("bg-on"),
        "bg_off": _general_builder("bg-off"),
        "connect_new": _general_builder("connect-new"),
        "restore_all": _general_builder("restore-all", "--demo"),
    }
)

BACKGROUND_ACTIONS = ("bg_on", "bg_off", "restore_all")


async def background(db: AsyncSession) -> bool:
    """Фоновый трафик включён, если последнее успешное из bg_on/bg_off/restore_all — bg_on."""
    last = await db.scalar(
        select(StandAction.action)
        .where(StandAction.ok.is_(True), StandAction.action.in_(BACKGROUND_ACTIONS))
        .order_by(StandAction.at.desc(), StandAction.id.desc())
        .limit(1)
    )
    return last == "bg_on"


def build_calls(action: str, node: Node | None, link: Link | None, nodes_by_id: dict[int, Node]):
    """Вызовы ctl.sh для действия; None — действие неизвестно."""
    builder = BUILDERS.get(action)
    return None if builder is None else builder(node, link, nodes_by_id)


@dataclass
class CallResult:
    code: int
    at: datetime
    text: str
    ok: bool


def parse_report(stdout: str) -> tuple[datetime, str] | None:
    """Последняя строка «<момент>  <действие> — <текст>» вывода ctl.sh (R-04)."""
    for line in reversed(stdout.splitlines()):
        match = _REPORT_RE.match(line.strip("\r"))
        if match is None:
            continue
        try:
            at = datetime.fromisoformat(match.group(1))
        except ValueError:
            continue
        if at.tzinfo is None:
            continue
        return at, match.group(2)
    return None


def explain_failure(
    code: int,
    stderr: str,
    docker_ok: bool,
    container_state: str | None,
    node: str | None,
) -> str:
    """Перевод ошибки ctl.sh в текст спецификации (R-05, пп. 1–6)."""
    if not docker_ok:
        return MSG_NO_DOCKER
    first = next((ln.strip() for ln in stderr.splitlines() if ln.strip()), "")
    unknown = _UNKNOWN_NODE_RE.match(first)
    if unknown:
        return MSG_NODE_UNKNOWN.format(unknown.group(1))
    if node is not None and container_state != "running":
        return MSG_NO_CONTAINER.format(node)
    if code == 2:
        return MSG_NO_STAND
    return first or MSG_CTL_CODE.format(code)


async def _exec(
    args: list[str], env: dict[str, str] | None = None, timeout: float = DIAG_TIMEOUT_S
):
    """Запуск без оболочки. Возвращает (код, stdout, stderr); таймаут — kill и TimeoutError."""
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def _docker_ok() -> bool:
    try:
        code, _, _ = await _exec(["docker", "version", "--format", "{{.Server.Version}}"])
    except (OSError, TimeoutError):
        return False
    return code == 0


async def _container_state(node: str) -> str | None:
    try:
        code, out, _ = await _exec(
            ["docker", "inspect", "-f", "{{.State.Status}}", f"clab-dozor-{node}"]
        )
    except (OSError, TimeoutError):
        return None
    return out.strip() if code == 0 else None


async def run_ctl(args: list[str], node: str | None = None) -> CallResult:
    """Один вызов ctl.sh. Ошибки не выбрасываются — только ok = False (FR-015)."""
    started = datetime.now(UTC)
    if not Path(CTL_PATH).is_file():
        return CallResult(-1, started, MSG_NO_CTL, False)
    try:
        code, out, err = await _exec(
            ["bash", CTL_PATH, *args],
            env={**os.environ, "DOZOR_CTL_UTC": "1"},
            timeout=CALL_TIMEOUT_S,
        )
    except TimeoutError:
        return CallResult(-1, started, MSG_TIMEOUT, False)
    except OSError as exc:
        logger.warning("Не удалось запустить ctl.sh: %s", exc)
        return CallResult(-1, started, MSG_NO_CTL, False)
    report = parse_report(out)
    if code == 0:
        if report is None:
            first = next((ln for ln in out.splitlines() if ln.strip()), "")
            return CallResult(code, started, MSG_UNEXPECTED.format(first), False)
        return CallResult(code, report[0], report[1], True)
    docker_ok = await _docker_ok()
    state = await _container_state(node) if docker_ok and node else None
    return CallResult(code, started, explain_failure(code, err, docker_ok, state, node), False)


async def available_controls(*args: str) -> list[str] | None:
    """Прочитать доступные действия из состояния стенда."""
    try:
        code, out, _ = await _exec(["bash", CTL_PATH, "panel-actions", *args])
    except (OSError, TimeoutError):
        return None
    return out.splitlines() if code == 0 else None


class StandControl:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bus: EventBus,
        measurements: StandMeasurements,
    ) -> None:
        self._session_factory = session_factory
        self._bus = bus
        self._measurements = measurements
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    async def check_startup(self) -> None:
        """Проверка при старте: неудача только предупреждение, сервер работает (R-12)."""
        if not Path(CTL_PATH).is_file():
            logger.warning(MSG_NO_CTL)
        if not await _docker_ok():
            logger.warning(MSG_NO_DOCKER)

    async def perform(
        self,
        action: str,
        calls: list[list[str]],
        user: AppUser,
        node_id: int | None,
        link_id: int | None,
        object_name: str | None,
        stand_node: str | None,
        stand_iface: str | None,
    ) -> StandActionOut:
        """Выполнить действие по очереди; обрыв запроса действие не прерывает (R-08)."""
        task = asyncio.create_task(
            self._perform(
                action,
                calls,
                user.id,
                user.full_name,
                node_id,
                link_id,
                object_name,
                stand_node,
                stand_iface,
            )
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await asyncio.shield(task)

    async def _perform(
        self,
        action: str,
        calls: list[list[str]],
        user_id: int,
        user_name: str,
        node_id: int | None,
        link_id: int | None,
        object_name: str | None,
        stand_node: str | None,
        stand_iface: str | None,
    ) -> StandActionOut:
        async with self._lock:
            measurements = self._measurements
            measured_node = node_id if action in NODE_DIRECTIONS else None
            measured_link = link_id if action in LINK_DIRECTIONS else None
            pending = measurements.pending if measured_link is None else measurements.pending_links
            measured_id = measured_link if measured_link is not None else measured_node
            started_at = None
            if measured_id is not None:
                async with measurements.writer:
                    pending.add(measured_id)
                    if measured_link is not None:
                        started_at = datetime.now(UTC)
            try:
                results = [await run_ctl(c, node=_call_node(c)) for c in calls]
                result = "; ".join(
                    f"{c[1]}:{c[2]} — {r.text}" if r.ok and c[0] in PORT_CALLS else r.text
                    for c, r in zip(calls, results, strict=True)
                )
                row = StandAction(
                    at=started_at or (results[0].at if results else datetime.now(UTC)),
                    user_id=user_id,
                    action=action,
                    stand_node=stand_node,
                    stand_iface=stand_iface,
                    node_id=node_id,
                    link_id=link_id,
                    object_name=object_name,
                    ok=all(r.ok for r in results),
                    result=result,
                )
                async with measurements.writer, self._session_factory() as db:
                    db.add(row)
                    await db.flush()
                    updated = []
                    if measured_id is not None:
                        pending.discard(measured_id)
                        updated = await measurements.reconcile(
                            db, measured_node, link_id=measured_link
                        )
                    await db.commit()
                    out = stand_action_out(row, user_name)
                    async with self._bus.lock:
                        for changed, name in updated:
                            if changed.id != row.id:
                                publish_stand_action(self._bus, stand_action_out(changed, name))
                        publish_stand_action(self._bus, out)
                    return out
            finally:
                if measured_id is not None and measured_id in pending:
                    async with measurements.writer:
                        pending.discard(measured_id)

    async def recent(self, db: AsyncSession, limit: int = 50) -> list[StandActionOut]:
        """Последние записи журнала, новые сверху."""
        rows = await db.execute(
            select(StandAction, AppUser.full_name)
            .outerjoin(AppUser, AppUser.id == StandAction.user_id)
            .order_by(StandAction.at.desc(), StandAction.id.desc())
            .limit(limit)
        )
        return [stand_action_out(row, name) for row, name in rows.all()]


def _call_node(call: list[str]) -> str | None:
    """Узел вызова для диагностики контейнера: второй аргумент узловых команд ctl.sh."""
    if len(call) >= 2 and call[0] in {
        "node-down",
        "node-up",
        "load",
        "link-down",
        "link-up",
        "degrade",
        "clear",
    }:
        return call[1] if NODE_RE.match(call[1]) else None
    return None


def publish_stand_action(bus: EventBus, action: StandActionOut) -> None:
    bus.publish(
        {"type": "stand_action", "admin_only": True, "data": action.model_dump(mode="json")}
    )


def stand_action_out(row: StandAction, user_name: str | None) -> StandActionOut:
    return StandActionOut(
        id=row.id,
        at=row.at,
        action=row.action,
        object_name=row.object_name,
        node_id=row.node_id,
        link_id=row.link_id,
        stand_node=row.stand_node,
        stand_iface=row.stand_iface,
        ok=row.ok,
        result=row.result,
        user_name=user_name,
        detected_at=row.detected_at,
        duration_s=duration_seconds(row.at, row.detected_at),
    )
