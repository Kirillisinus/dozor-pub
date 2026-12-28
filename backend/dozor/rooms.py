"""Помещения уровня: чтение из SVG-плана, поиск помещения по точке, привязка узлов.

Помещение — прямоугольник в долях плана (0…1). Источник — SVG-план (элементы
`<rect data-room="…">`) или разметка администратора на карте. Узел, поставленный
на план, получает помещение, в которое попала его точка; место установки
выводится из уровня и помещения.
Вычислительное ядро (parse_svg_rooms, find_room) — без ввода-вывода.
"""

import html
import re
from dataclasses import dataclass

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.models import Node, Room

ROOM_NAME_MAX = 100
# Меньше этой доли плана по любой стороне — не помещение, а случайный щелчок
MIN_ROOM_SIDE = 0.005

SOURCE_PLAN = "plan"
SOURCE_MANUAL = "manual"

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_SVG_TAG_RE = re.compile(r"<svg\b[^>]*>", re.DOTALL | re.IGNORECASE)
_ROOM_TAG_RE = re.compile(r"<rect\b[^>]*\sdata-room\s*=[^>]*>", re.DOTALL | re.IGNORECASE)
_UNIT_RE = re.compile(rf"\s*({_NUM})\s*(px)?\s*")


@dataclass(frozen=True)
class RoomRect:
    name: str
    x1: float
    y1: float
    x2: float
    y2: float


def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf"""\s{name}\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag, re.IGNORECASE)
    return (m.group(1) if m.group(1) is not None else m.group(2)) if m else None


def _num(value: str | None) -> float | None:
    if value is None:
        return None
    m = _UNIT_RE.fullmatch(value)
    return float(m.group(1)) if m else None


def _view_box(text: str) -> tuple[float, float, float, float] | None:
    """Область рисования SVG: viewBox, иначе 0, 0, width, height (только px)."""
    tag_match = _SVG_TAG_RE.search(text)
    if not tag_match:
        return None
    tag = tag_match.group(0)
    view_box = _attr(tag, "viewBox")
    if view_box:
        nums = [float(n) for n in re.findall(_NUM, view_box)]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            return nums[0], nums[1], nums[2], nums[3]
    width, height = _num(_attr(tag, "width")), _num(_attr(tag, "height"))
    if width and height and width > 0 and height > 0:
        return 0.0, 0.0, width, height
    return None


def normalize_rect(x1: float, y1: float, x2: float, y2: float) -> tuple[float, ...]:
    """Углы в любом порядке → (левый, верхний, правый, нижний) в пределах 0…1."""

    def clamp(v: float) -> float:
        return min(1.0, max(0.0, v))

    xs = sorted((clamp(x1), clamp(x2)))
    ys = sorted((clamp(y1), clamp(y2)))
    return xs[0], ys[0], xs[1], ys[1]


def parse_svg_rooms(data: bytes) -> list[RoomRect]:
    """Помещения SVG-плана: `<rect data-room="название" x y width height>` без transform.

    Координаты — в единицах viewBox; переводятся в доли плана. Пустые названия,
    вырожденные прямоугольники и повторы названий (без учёта регистра) пропускаются.
    """
    text = data.decode("utf-8-sig", errors="ignore")
    box = _view_box(text)
    if box is None:
        return []
    min_x, min_y, width, height = box
    result: list[RoomRect] = []
    seen: set[str] = set()
    for tag in _ROOM_TAG_RE.findall(text):
        raw = _attr(tag, "data-room")
        name = " ".join(html.unescape(raw or "").split())[:ROOM_NAME_MAX]
        if not name or name.lower() in seen or _attr(tag, "transform") is not None:
            continue
        x = _num(_attr(tag, "x")) or 0.0
        y = _num(_attr(tag, "y")) or 0.0
        w, h = _num(_attr(tag, "width")), _num(_attr(tag, "height"))
        if not w or not h or w <= 0 or h <= 0:
            continue
        x1, y1, x2, y2 = normalize_rect(
            (x - min_x) / width,
            (y - min_y) / height,
            (x + w - min_x) / width,
            (y + h - min_y) / height,
        )
        if x2 - x1 < MIN_ROOM_SIDE or y2 - y1 < MIN_ROOM_SIDE:
            continue
        seen.add(name.lower())
        result.append(RoomRect(name, x1, y1, x2, y2))
    return result


def find_room[T: RoomRect | Room](rooms: list[T], x: float, y: float) -> T | None:
    """Помещение, в которое попадает точка; при вложенных — наименьшее по площади."""
    best = None
    for room in rooms:
        if room.x1 <= x <= room.x2 and room.y1 <= y <= room.y2:
            area = (room.x2 - room.x1) * (room.y2 - room.y1)
            if best is None or area < best[0]:
                best = (area, room)
    return best[1] if best else None


# --- ввод-вывод ---


async def level_rooms(db: AsyncSession, level_id: int) -> list[Room]:
    return list(await db.scalars(select(Room).where(Room.level_id == level_id).order_by(Room.id)))


async def assign_node_room(db: AsyncSession, node: Node) -> None:
    """Помещение узла по его точке на плане (без фиксации)."""
    if node.level_id is None or node.pos_x is None or node.pos_y is None:
        node.room_id = None
        return
    room = find_room(await level_rooms(db, node.level_id), node.pos_x, node.pos_y)
    node.room_id = room.id if room else None


async def assign_level_rooms(db: AsyncSession, level_id: int) -> None:
    """Пересчёт помещений всех узлов уровня (после изменения помещений; без фиксации)."""
    await db.flush()
    rooms = await level_rooms(db, level_id)
    nodes = await db.scalars(select(Node).where(Node.level_id == level_id))
    for node in nodes:
        room = find_room(rooms, node.pos_x, node.pos_y) if node.pos_x is not None else None
        node.room_id = room.id if room else None


async def replace_plan_rooms(db: AsyncSession, level_id: int, rooms: list[RoomRect]) -> int:
    """Помещения из плана заменяются помещениями нового плана; размеченные вручную остаются.

    Помещение из плана с названием, уже занятым размеченным вручную, пропускается.
    Возвращает число добавленных помещений (без фиксации).
    """
    await db.execute(
        update(Node)
        .where(Node.room_id.in_(select(Room.id).where(Room.level_id == level_id)))
        .values(room_id=None)
    )
    await db.execute(delete(Room).where(Room.level_id == level_id, Room.source == SOURCE_PLAN))
    taken = {r.name.lower() for r in await level_rooms(db, level_id)}
    added = 0
    for r in rooms:
        if r.name.lower() in taken:
            continue
        db.add(
            Room(
                level_id=level_id,
                name=r.name,
                x1=r.x1,
                y1=r.y1,
                x2=r.x2,
                y2=r.y2,
                source=SOURCE_PLAN,
            )
        )
        added += 1
    await assign_level_rooms(db, level_id)
    return added
