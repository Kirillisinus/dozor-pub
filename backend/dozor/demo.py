"""Командная строка карты: демо-данные, выгрузка и загрузка файла карты.

`python -m dozor.seed demo ...` — демо-данные из SQL-файла (R-17);
`python -m dozor.seed export-map` / `import-map --file ...` — файл карты .zip (FR-027).
"""

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.config import Settings
from dozor.db import create_engine, create_session_factory
from dozor.mapdata import (
    KIND_EDIT,
    MapFileError,
    apply_snapshot,
    counts,
    edit_session,
    pack_map,
    prepare_import,
    read_plans,
    sweep_plans,
    take_snapshot,
)
from dozor.models import Level, Link, MapSnapshot, Node, Room
from dozor.plans import convert_plan, save_plan
from dozor.rooms import parse_svg_rooms, replace_plan_rooms

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_EXISTS = 3

# Уровни демо-данных и файлы их планов в папке --plans
DEMO_PLANS = {"Этаж 1": "floor1.svg", "Этаж 2": "floor2.svg"}


# --- загрузка ---


async def _counts(session: AsyncSession) -> tuple[int, int, int, int]:
    """Число уровней, узлов, линий и помещений."""
    result = []
    for model in (Level, Node, Link, Room):
        result.append(await session.scalar(select(func.count()).select_from(model)) or 0)
    return result[0], result[1], result[2], result[3]


async def _load_plans(session: AsyncSession, settings: Settings, plans_dir: Path) -> None:
    """Планы демо-уровней: SVG → PNG, запись в папку планов, размеры, помещения из плана."""
    for name, file_name in DEMO_PLANS.items():
        level = await session.scalar(select(Level).where(Level.name == name))
        if level is None:
            continue
        path = plans_dir / file_name
        if not path.is_file():
            raise FileNotFoundError(f"Нет файла {path}")
        data = path.read_bytes()
        image = await asyncio.to_thread(convert_plan, data)
        level.plan_path = await asyncio.to_thread(save_plan, settings.plans_dir, image)
        level.plan_width = image.width
        level.plan_height = image.height
        await replace_plan_rooms(session, level.id, parse_svg_rooms(data))


async def _run_demo(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    sql = Path(args.sql).read_text(encoding="utf-8")
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    try:
        async with factory() as session, session.begin():
            counts = await _counts(session)
            if any(counts) and not args.replace:
                print("уровни {} узлы {} линии {}".format(*counts[:3]))
                return EXIT_EXISTS
            # Незавершённая правка теряет смысл: карта заменяется целиком
            await session.execute(delete(MapSnapshot).where(MapSnapshot.kind == KIND_EDIT))
            for model in (Link, Node, Level):
                await session.execute(delete(model))
            connection = await session.connection()
            raw = await connection.get_raw_connection()
            await raw.driver_connection.execute(sql)
            await _load_plans(session, settings, Path(args.plans))
            counts = await _counts(session)
        async with factory() as session:
            await sweep_plans(session, settings.plans_dir)
    finally:
        await engine.dispose()
    print("Загружено: уровней {}, узлов {}, линий {}, помещений {}".format(*counts))
    return EXIT_OK


# --- файл карты ---


async def _run_export_map() -> int:
    """Текущая карта (без незавершённой правки) — архив .zip в stdout."""
    settings = Settings.from_env()
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    try:
        async with factory() as session:
            edit = await edit_session(session)
            data = edit.data if edit is not None else await take_snapshot(session)
    finally:
        await engine.dispose()
    raw = pack_map(data, read_plans(settings.plans_dir, data))
    sys.stdout.buffer.write(raw)
    sys.stdout.buffer.flush()
    print(_summary(counts(data)), file=sys.stderr)
    return EXIT_OK


async def _run_import_map(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    raw = Path(args.file).read_bytes()
    data = await asyncio.to_thread(prepare_import, raw, settings.plans_dir)
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    try:
        async with factory() as session, session.begin():
            current = await _counts(session)
            if any(current) and not args.replace:
                print("уровни {} узлы {} линии {}".format(*current[:3]))
                return EXIT_EXISTS
            await session.execute(delete(MapSnapshot).where(MapSnapshot.kind == KIND_EDIT))
            await apply_snapshot(session, data)
        async with factory() as session:
            await sweep_plans(session, settings.plans_dir)
    finally:
        await engine.dispose()
    print("Загружено: " + _summary(counts(data)))
    return EXIT_OK


def _summary(c: dict[str, int]) -> str:
    return f"уровней {c['levels']}, узлов {c['nodes']}, линий {c['links']}, помещений {c['rooms']}"


# --- командная строка ---


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m dozor.seed")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="загрузить демо-данные карты")
    demo.add_argument("--sql", required=True, help="файл seed_demo.sql")
    demo.add_argument("--plans", required=True, help="папка с floor1.svg и floor2.svg")
    demo.add_argument("--replace", action="store_true", help="заменить имеющиеся данные карты")
    sub.add_parser("export-map", help="выгрузить текущую карту в архив .zip (stdout)")
    imp = sub.add_parser("import-map", help="загрузить карту из архива .zip")
    imp.add_argument("--file", required=True, help="файл карты .zip")
    imp.add_argument("--replace", action="store_true", help="заменить имеющиеся данные карты")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        if args.command == "demo":
            return asyncio.run(_run_demo(args))
        if args.command == "import-map":
            return asyncio.run(_run_import_map(args))
        return asyncio.run(_run_export_map())
    except MapFileError as exc:
        print(exc.message, file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 — любая ошибка: сообщение и код 1
        print(f"Ошибка: {exc}", file=sys.stderr)
        return EXIT_ERROR
