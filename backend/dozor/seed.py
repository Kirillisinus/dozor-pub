"""Начальные данные: параметры системы и первый администратор (идемпотентно)."""

import logging

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dozor.codes import Role
from dozor.config import Settings
from dozor.models import AppUser, Setting
from dozor.security import hash_password

logger = logging.getLogger(__name__)

# (ключ, значение, описание) — таблица «setting» в data-model.md
DEFAULT_SETTINGS: list[tuple[str, str, str]] = [
    ("poll_interval_s", "3", "Период опроса доступности, с"),
    ("icmp_timeout_s", "1", "Время ожидания ответа, с"),
    ("retry_count", "4", "Число повторных проб"),
    ("recovery_count", "2", "Число ответов для восстановления"),
    ("loss_window", "20", "Размер окна расчёта потерь, проб"),
    ("snmp_interval_s", "10", "Период опроса SNMP, с"),
    ("discovery_interval_s", "30", "Период обнаружения по LLDP, с"),
]


class SeedError(Exception):
    """Начальные данные создать нельзя (например, не задан администратор)."""


async def seed(session_factory: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    async with session_factory() as session, session.begin():
        result = await session.execute(
            insert(Setting)
            .values([{"key": k, "value": v, "description": d} for k, v, d in DEFAULT_SETTINGS])
            .on_conflict_do_nothing(index_elements=["key"])
        )
        logger.info("Параметров системы добавлено: %s", result.rowcount)

        users = await session.scalar(select(func.count()).select_from(AppUser))
        if users:
            logger.info("Учётные записи уже есть, администратор не создаётся")
            return
        if not settings.admin_login or not settings.admin_password:
            raise SeedError(
                "Нет учётных записей, а DOZOR_ADMIN_LOGIN или DOZOR_ADMIN_PASSWORD не заданы"
            )
        session.add(
            AppUser(
                login=settings.admin_login,
                full_name="Администратор",
                role=Role.ADMIN,
                password_hash=hash_password(settings.admin_password),
            )
        )
        logger.info("Создан администратор %s", settings.admin_login)


if __name__ == "__main__":
    from dozor.demo import main

    raise SystemExit(main())
