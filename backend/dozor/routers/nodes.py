"""Узлы карты: паспорт и размещение (только администратор). Контракт — contracts/http.md «Узлы»."""

from datetime import UTC, datetime
from ipaddress import IPv4Address
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.deps import DbDep, current_user, require_admin, require_edit
from dozor.errors import FieldError
from dozor.map_schemas import NodeIn, NodeOut, PositionIn, node_out
from dozor.models import AppUser, Level, Node, NodeState
from dozor.rooms import assign_node_room
from dozor.routers.map import visible_map

router = APIRouter(
    prefix="/api/nodes", dependencies=[Depends(require_admin), Depends(require_edit)]
)
monitoring_router = APIRouter(prefix="/api/nodes")

MSG_NODE_NOT_FOUND = "Узел не найден"
MSG_LEVEL_NOT_FOUND = "Уровень не найден"
MSG_IP_TAKEN = "Узел с таким IP-адресом уже есть"
MSG_STAND_TAKEN = "Узел с таким именем узла стенда уже есть"
MSG_NO_PLAN = "У уровня нет плана: сначала загрузите план"


@monitoring_router.get("/{node_id}/monitoring/history")
async def read_monitoring_history(
    node_id: int, request: Request, db: DbDep, user: Annotated[AppUser, Depends(current_user)]
) -> dict:
    monitor = request.app.state.icmp
    async with monitor.writer:
        if not monitor.available:
            raise HTTPException(503, "Состояние мониторинга обновляется")
        data = await visible_map(db, user.id)
        node = next((node for node in data["nodes"] if node["id"] == node_id), None)
        if node is None:
            raise HTTPException(404, MSG_NODE_NOT_FOUND)
        address = node["ip_address"]
        now = datetime.now(UTC)
        return {
            "node_id": node_id,
            "ip_address": address,
            "epoch": monitor.epoch,
            "revision": monitor.revision,
            "as_of": now.isoformat(),
            **monitor.history.snapshot((node_id, address), now),
        }


async def _get_node(db: AsyncSession, node_id: int) -> Node:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, MSG_NODE_NOT_FOUND)
    return node


async def _check_unique(db: AsyncSession, body: NodeIn, own_id: int | None = None) -> None:
    """Проверка IP-адреса и имени узла стенда перед записью (R-04)."""
    checks = [("ip_address", Node.ip_address, MSG_IP_TAKEN)]
    if body.stand_name is not None:
        checks.append(("stand_name", Node.stand_name, MSG_STAND_TAKEN))
    for field, column, message in checks:
        query = select(Node.id).where(column == getattr(body, field))
        if own_id is not None:
            query = query.where(Node.id != own_id)
        if (await db.execute(query.limit(1))).first() is not None:
            raise FieldError(409, field, message)


def _unique_error(exc: IntegrityError) -> FieldError:
    """Фиксация; гонка по уникальности → 409 с тем же текстом (R-04)."""
    if "stand_name" in str(exc.orig):
        return FieldError(409, "stand_name", MSG_STAND_TAKEN)
    return FieldError(409, "ip_address", MSG_IP_TAKEN)


async def _out(db: AsyncSession, node: Node) -> NodeOut:
    state = await db.scalar(select(NodeState.state).where(NodeState.node_id == node.id))
    return node_out(node, state)


def _apply(node: Node, body: NodeIn) -> None:
    node.name = body.name
    node.type = body.type
    node.ip_address = body.ip_address
    node.location = body.location
    node.responsible = body.responsible
    node.stand_name = body.stand_name


@router.post("", status_code=201)
async def create_node(body: NodeIn, db: DbDep, request: Request) -> NodeOut:
    try:
        async with request.app.state.icmp.edit_nodes(db):
            await _check_unique(db, body)
            node = Node(source="manual")
            _apply(node, body)
            db.add(node)
    except IntegrityError as exc:
        raise _unique_error(exc) from None
    return await _out(db, node)


@router.patch("/{node_id}")
async def update_node(node_id: int, body: NodeIn, db: DbDep, request: Request) -> NodeOut:
    try:
        async with request.app.state.icmp.edit_nodes(db):
            node = await _get_node(db, node_id)
            await _check_unique(db, body, own_id=node.id)
            if IPv4Address(node.ip_address) != IPv4Address(body.ip_address):
                await db.execute(delete(NodeState).where(NodeState.node_id == node_id))
            _apply(node, body)
    except IntegrityError as exc:
        raise _unique_error(exc) from None
    return await _out(db, node)


@router.delete("/{node_id}", status_code=204)
async def delete_node(node_id: int, db: DbDep, request: Request) -> None:
    async with request.app.state.icmp.edit_nodes(db):
        node = await _get_node(db, node_id)
        await db.delete(node)


@router.patch("/{node_id}/position")
async def place_node(node_id: int, body: PositionIn, db: DbDep, request: Request) -> NodeOut:
    async with request.app.state.icmp.edit_nodes(db):
        node = await _get_node(db, node_id)
        level = await db.get(Level, body.level_id)
        if level is None:
            raise HTTPException(404, MSG_LEVEL_NOT_FOUND)
        if level.plan_path is None:
            raise HTTPException(409, MSG_NO_PLAN)
        node.level_id, node.pos_x, node.pos_y = level.id, body.x, body.y
        await assign_node_room(db, node)
    return await _out(db, node)


@router.delete("/{node_id}/position")
async def unplace_node(node_id: int, db: DbDep, request: Request) -> NodeOut:
    async with request.app.state.icmp.edit_nodes(db):
        node = await _get_node(db, node_id)
        node.level_id = node.pos_x = node.pos_y = node.room_id = None
    return await _out(db, node)
