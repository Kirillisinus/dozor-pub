"""Планы уровней: определение формата, преобразование в PNG, хранение файлов.

Вычислительное ядро (detect_format, svg_size, convert_plan, aspect_*) — без ввода-вывода.
Ввод-вывод (save_plan, remove_plan_if_unused) — в конце модуля. R-07…R-11.
"""

import hashlib
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps
from sqlalchemy import Text, select
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.models import Level, MapSnapshot

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 10_485_760
SVG_LONG_SIDE = 4000
MAX_LONG_SIDE = 6000
ASPECT_WARN_PCT = 2

MSG_TOO_BIG = "Файл больше 10 МиБ"
MSG_BAD_FORMAT = "Формат не поддерживается: загрузите PNG, JPEG или SVG"
MSG_UNREADABLE = "Не удалось прочитать изображение"

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"
_SVG_RE = re.compile(
    r"\A\s*(?:<\?xml[^>]*\?>\s*)?(?:<!--.*?-->\s*)*(?:<!DOCTYPE[^>]*(?:\[.*?\])?\s*>\s*)?"
    r"(?:<!--.*?-->\s*)*<svg[\s>]",
    re.DOTALL | re.IGNORECASE,
)
_SVG_TAG_RE = re.compile(r"<svg\b[^>]*>", re.DOTALL | re.IGNORECASE)
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_UNIT_PX = {"": 1.0, "px": 1.0, "pt": 4 / 3, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0}


class PlanError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class PlanImage:
    png: bytes
    width: int
    height: int


def detect_format(data: bytes) -> str | None:
    """Формат по содержимому: "png", "jpeg", "svg" или None."""
    if data.startswith(_PNG_SIGNATURE):
        return "png"
    if data.startswith(_JPEG_SIGNATURE):
        return "jpeg"
    try:
        head = data[:4096].decode("utf-8-sig", errors="ignore")
    except Exception:  # noqa: BLE001 — decode с ignore не падает, страховка
        return None
    return "svg" if _SVG_RE.match(head) else None


def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf"""\s{name}\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag, re.IGNORECASE)
    return (m.group(1) if m.group(1) is not None else m.group(2)) if m else None


def _length_px(value: str | None) -> float | None:
    if value is None:
        return None
    m = re.fullmatch(rf"\s*({_NUM})\s*(px|pt|mm|cm|in)?\s*", value)
    if not m:
        return None
    return float(m.group(1)) * _UNIT_PX[m.group(2) or ""]


def svg_size(data: bytes) -> tuple[float, float]:
    """Размер области рисования SVG: viewBox, иначе width/height (без процентов)."""
    text = data[:65536].decode("utf-8-sig", errors="ignore")
    tag_match = _SVG_TAG_RE.search(text)
    if not tag_match:
        raise PlanError(422, MSG_UNREADABLE)
    tag = tag_match.group(0)
    view_box = _attr(tag, "viewBox")
    if view_box:
        nums = re.findall(_NUM, view_box)
        if len(nums) == 4 and float(nums[2]) > 0 and float(nums[3]) > 0:
            return float(nums[2]), float(nums[3])
    width = _length_px(_attr(tag, "width"))
    height = _length_px(_attr(tag, "height"))
    if width and height and width > 0 and height > 0:
        return width, height
    raise PlanError(422, MSG_UNREADABLE)


def _rasterize_svg(data: bytes) -> bytes:
    import cairosvg  # noqa: PLC0415 — в Windows нет libcairo, импорт только при растеризации

    w, h = svg_size(data)
    if w >= h:
        out_w, out_h = SVG_LONG_SIDE, max(1, round(SVG_LONG_SIDE * h / w))
    else:
        out_w, out_h = max(1, round(SVG_LONG_SIDE * w / h)), SVG_LONG_SIDE
    # unsafe=False: cairosvg сам подставляет safe_fetch — внешние ресурсы (сеть, файлы)
    # не загружаются, пропускаются только data:-адреса (R-09)
    return cairosvg.svg2png(
        bytestring=data,
        output_width=out_w,
        output_height=out_h,
        unsafe=False,
    )


def _has_alpha(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)


def _finish(img: Image.Image) -> PlanImage:
    """Общий путь: белый фон вместо прозрачности, RGB, длинная сторона ≤ 6000, PNG."""
    if _has_alpha(img):
        rgba = img.convert("RGBA")
        base = Image.new("RGB", rgba.size, "white")
        base.paste(rgba, mask=rgba.getchannel("A"))
        img = base
    else:
        img = img.convert("RGB")
    img.thumbnail((MAX_LONG_SIDE, MAX_LONG_SIDE), Image.Resampling.LANCZOS)
    buf = BytesIO()
    img.save(buf, "PNG", optimize=True)
    return PlanImage(buf.getvalue(), img.width, img.height)


def _convert_raster(data: bytes) -> PlanImage:
    img = Image.open(BytesIO(data))
    if img.format not in ("PNG", "JPEG"):
        raise PlanError(422, MSG_UNREADABLE)
    if img.width * img.height > Image.MAX_IMAGE_PIXELS:
        raise PlanError(422, MSG_UNREADABLE)
    img.load()
    img = ImageOps.exif_transpose(img)
    return _finish(img)


def convert_plan(data: bytes) -> PlanImage:
    """Исходный файл (PNG/JPEG/SVG) → PNG без метаданных. Ошибка → PlanError."""
    fmt = detect_format(data)
    if fmt is None:
        raise PlanError(415, MSG_BAD_FORMAT)
    try:
        if fmt == "svg":
            img = Image.open(BytesIO(_rasterize_svg(data)))
            img.load()
            return _finish(img)
        return _convert_raster(data)
    except PlanError:
        raise
    except Exception as exc:
        logger.exception("Не удалось преобразовать план")
        raise PlanError(422, MSG_UNREADABLE) from exc


def aspect_change_pct(old_w: int, old_h: int, new_w: int, new_h: int) -> float:
    return abs((new_w / new_h) / (old_w / old_h) - 1) * 100


def aspect_warning(old_w: int | None, old_h: int | None, new_w: int, new_h: int) -> str | None:
    """Предупреждение о смене пропорций; None — прежнего плана нет или расхождение ≤ 2 %."""
    if not old_w or not old_h:
        return None
    pct = aspect_change_pct(old_w, old_h, new_w, new_h)
    if pct <= ASPECT_WARN_PCT:
        return None
    n = max(3, round(pct))
    return f"Пропорции нового плана отличаются от прежнего на {n} %: проверьте расстановку узлов"


# --- ввод-вывод ---


def save_plan(plans_dir: str, image: PlanImage) -> str:
    """Записывает PNG как <sha256>.png (атомарно, если файла ещё нет); возвращает имя."""
    name = hashlib.sha256(image.png).hexdigest() + ".png"
    os.makedirs(plans_dir, exist_ok=True)
    path = os.path.join(plans_dir, name)
    if not os.path.exists(path):
        fd, tmp = tempfile.mkstemp(dir=plans_dir, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(image.png)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
    return name


async def remove_plan_if_unused(session: AsyncSession, plans_dir: str, name: str | None) -> None:
    """Удаляет файл плана, если на него не ссылается ни уровень, ни снимок карты
    (сеанс редактирования — для отмены, сохранённые карты)."""
    if not name:
        return
    used = await session.scalar(select(Level.id).where(Level.plan_path == name).limit(1))
    if used is not None:
        return
    # Имя — 64 шестнадцатеричных знака: вхождение в текст снимка однозначно
    in_snapshot = await session.scalar(
        select(MapSnapshot.id).where(MapSnapshot.data.cast(Text).contains(name)).limit(1)
    )
    if in_snapshot is not None:
        return
    try:
        os.remove(os.path.join(plans_dir, name))
    except FileNotFoundError:
        pass
