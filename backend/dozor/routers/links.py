"""Линии связи между узлами (только администратор). Контракт — contracts/http.md «Линии»."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from dozor.deps import DbDep, require_admin, require_edit
from dozor.map_schemas import LinkIn, LinkOut, LinkUpdateIn, link_out
from dozor.models import Link, LinkState, Node

router = APIRouter(
    prefix="/api/links", dependencies=[Depends(require_admin), Depends(require_edit)]
)

MSG_NODE_NOT_FOUND = "Узел не найден"
MSG_LINK_NOT_FOUND = "Линия не найдена"
MSG_LINK_EXISTS = "Линия между этими узлами уже есть"


@router.post("", status_code=201)
async def create_link(body: LinkIn, db: DbDep, request: Request) -> LinkOut:
    ids = {body.node_a_id, body.node_b_id}
    found = (await db.scalars(select(Node.id).where(Node.id.in_(ids)))).all()
    if len(found) != len(ids):
        raise HTTPException(404, MSG_NODE_NOT_FOUND)
    a_id, b_id, a_iface, b_iface = body.node_a_id, body.node_b_id, body.iface_a, body.iface_b
    if a_id > b_id:  # CHECK node_a_id < node_b_id: концы и интерфейсы меняются местами
        a_id, b_id, a_iface, b_iface = b_id, a_id, b_iface, a_iface
    exists = await db.scalar(
        select(Link.id).where(Link.node_a_id == a_id, Link.node_b_id == b_id).limit(1)
    )
    if exists is not None:
        raise HTTPException(409, MSG_LINK_EXISTS)
    link = Link(
        node_a_id=a_id,
        node_b_id=b_id,
        iface_a_name=a_iface,
        iface_b_name=b_iface,
        source="manual",
    )
    try:
        async with request.app.state.icmp.edit_nodes(db):
            db.add(link)
    except IntegrityError:
        raise HTTPException(409, MSG_LINK_EXISTS) from None
    return link_out(link, None)


@router.patch("/{link_id}")
async def update_link(link_id: int, body: LinkUpdateIn, db: DbDep, request: Request) -> LinkOut:
    async with request.app.state.icmp.edit_nodes(db):
        link = await db.get(Link, link_id)
        if link is None:
            raise HTTPException(404, MSG_LINK_NOT_FOUND)
        link.iface_a_name = body.iface_a
        link.iface_b_name = body.iface_b
    state = await db.scalar(select(LinkState.state).where(LinkState.link_id == link.id))
    return link_out(link, state)


@router.delete("/{link_id}", status_code=204)
async def delete_link(link_id: int, db: DbDep, request: Request) -> None:
    async with request.app.state.icmp.edit_nodes(db):
        link = await db.get(Link, link_id)
        if link is None:
            raise HTTPException(404, MSG_LINK_NOT_FOUND)
        await db.delete(link)
