"""Панель управления стендом (только администратор). Контракт — contracts/http.md."""

import asyncio
import csv
from io import StringIO
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select

from dozor.deps import DbDep, require_admin
from dozor.models import AppUser, Link, Node, StandAction
from dozor.stand_control import (
    ActionRejected,
    StandControl,
    available_controls,
    background,
    build_calls,
)
from dozor.stand_measurements import duration_seconds
from dozor.stand_schemas import (
    StandActionIn,
    StandActionOut,
    StandControlsOut,
    StandOut,
    format_moment,
)

router = APIRouter(prefix="/api/stand", dependencies=[Depends(require_admin)])

MSG_DISABLED = "Панель управления выключена"
MSG_NODE_NOT_FOUND = "Узел не найден"
MSG_LINK_NOT_FOUND = "Линия не найдена"
MSG_UNKNOWN_ACTION = "Неизвестное действие"
MEASUREMENT_LABELS = {
    "node_down": "Отказ узла",
    "node_up": "Восстановить узел",
    "link_down": "Отключить линию",
    "link_up": "Включить линию",
}


@router.get("")
async def get_stand(request: Request, db: DbDep) -> StandOut:
    control: StandControl | None = request.app.state.stand_control
    if control is None:
        return StandOut(enabled=False, background=False, actions=[])
    return StandOut(enabled=True, background=await background(db), actions=await control.recent(db))


@router.get("/measurements.csv", response_class=Response)
async def get_measurements_csv(request: Request, db: DbDep) -> Response:
    if request.app.state.stand_control is None:
        raise HTTPException(409, MSG_DISABLED)
    rows = await db.scalars(
        select(StandAction)
        .where(
            StandAction.detected_at.is_not(None),
            StandAction.action.in_(MEASUREMENT_LABELS),
            StandAction.ok.is_(True),
        )
        .order_by(StandAction.at, StandAction.id)
    )
    body = StringIO(newline="")
    body.write("\ufeff")
    writer = csv.writer(body, delimiter=";")
    writer.writerow(
        ["Объект", "Действие", "Время действия", "Время обнаружения", "Длительность, с"]
    )
    for row in rows:
        duration = duration_seconds(row.at, row.detected_at)
        writer.writerow(
            [
                row.object_name,
                MEASUREMENT_LABELS[row.action],
                format_moment(row.at),
                format_moment(row.detected_at),
                f"{duration:.1f}".replace(".", ","),
            ]
        )
    return Response(
        body.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="measurements.csv"'},
    )


async def resolve_calls(
    db: DbDep,
    action: str,
    node_id: int | None,
    link_id: int | None,
):
    node = link = None
    nodes_by_id: dict[int, Node] = {}
    if node_id is not None:
        node = await db.get(Node, node_id)
        if node is None:
            raise HTTPException(404, MSG_NODE_NOT_FOUND)
    if link_id is not None:
        link = await db.get(Link, link_id)
        if link is None:
            raise HTTPException(404, MSG_LINK_NOT_FOUND)
        for node_id in (link.node_a_id, link.node_b_id):
            end = await db.get(Node, node_id)
            if end is not None:
                nodes_by_id[end.id] = end
    try:
        built = build_calls(action, node, link, nodes_by_id)
    except ActionRejected as exc:
        raise HTTPException(409, str(exc)) from exc
    if built is None:
        raise HTTPException(422, MSG_UNKNOWN_ACTION)
    return built


@router.get("/controls")
async def get_controls(
    request: Request, db: DbDep, node_id: int | None = None, link_id: int | None = None
) -> StandControlsOut:
    if request.app.state.stand_control is None:
        raise HTTPException(409, MSG_DISABLED)
    if node_id is not None and link_id is not None:
        raise HTTPException(422, "Выберите один объект управления")
    args = []
    try:
        if node_id is not None:
            calls, *_ = await resolve_calls(db, "node_down", node_id, None)
            args = ["node", calls[0][1]]
        elif link_id is not None:
            calls, *_ = await resolve_calls(db, "link_up", None, link_id)
            args = ["link", *(f"{node}:{port}" for _, node, port in calls)]
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
    await db.close()
    if not args:
        return StandControlsOut(general=await available_controls("general"), target=None)
    general, target = await asyncio.gather(available_controls("general"), available_controls(*args))
    return StandControlsOut(general=general, target=target)


@router.post("/actions")
async def post_action(
    body: StandActionIn,
    request: Request,
    db: DbDep,
    user: Annotated[AppUser, Depends(require_admin)],
) -> StandActionOut:
    control: StandControl | None = request.app.state.stand_control
    if control is None:
        raise HTTPException(409, MSG_DISABLED)
    built = await resolve_calls(db, body.action, body.node_id, body.link_id)
    calls, stand_node, stand_iface, object_name = built
    # Сеанс БД закрывается до выполнения: модуль пишет своим сеансом, ctl.sh может идти минуты
    await db.close()
    return await control.perform(
        body.action,
        calls,
        user,
        body.node_id,
        body.link_id,
        object_name,
        stand_node,
        stand_iface,
    )
