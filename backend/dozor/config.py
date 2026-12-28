"""Настройки процесса из переменных окружения DOZOR_*."""

import os
from dataclasses import dataclass, field
from urllib.parse import quote_plus

_REQUIRED = ("DOZOR_DB_NAME", "DOZOR_DB_USER", "DOZOR_DB_PASSWORD")


@dataclass(frozen=True)
class VkConfig:
    token: str = field(repr=False)
    group_id: int


@dataclass(frozen=True)
class Settings:
    db_name: str
    db_user: str
    db_password: str
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    host: str = "127.0.0.1"
    port: int = 8000
    admin_login: str = ""
    admin_password: str = ""
    plans_dir: str = "/data/plans"
    stand_control: bool = False
    vk_token: str = field(default="", repr=False)
    vk_group_id: str = field(default="", repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        missing = [name for name in _REQUIRED if not env.get(name)]
        if missing:
            raise RuntimeError("Не заданы переменные окружения: " + ", ".join(missing))
        return cls(
            db_name=env["DOZOR_DB_NAME"],
            db_user=env["DOZOR_DB_USER"],
            db_password=env["DOZOR_DB_PASSWORD"],
            db_host=env.get("DOZOR_DB_HOST") or "127.0.0.1",
            db_port=int(env.get("DOZOR_DB_PORT") or 5432),
            host=env.get("DOZOR_HOST") or "127.0.0.1",
            port=int(env.get("DOZOR_PORT") or 8000),
            admin_login=env.get("DOZOR_ADMIN_LOGIN", ""),
            admin_password=env.get("DOZOR_ADMIN_PASSWORD", ""),
            plans_dir=env.get("DOZOR_PLANS_DIR") or "/data/plans",
            stand_control=env.get("DOZOR_STAND_CONTROL", "0") == "1",
            vk_token=env.get("DOZOR_VK_TOKEN", ""),
            vk_group_id=env.get("DOZOR_VK_GROUP_ID", ""),
        )

    def vk_configuration(self) -> tuple[VkConfig | None, str | None]:
        token = self.vk_token.strip()
        group = self.vk_group_id.strip()
        if not token or not group:
            return None, "Для ВКонтакте требуется указать токен и ID сообщества."

        invalid_group = "ID сообщества ВКонтакте должен быть положительным целым числом."
        if not group.isascii() or not group.isdecimal():
            return None, invalid_group
        try:
            group_id = int(group)
        except ValueError:
            return None, invalid_group
        if group_id == 0:
            return None, invalid_group
        return VkConfig(token=token, group_id=group_id), None

    @property
    def db_url(self) -> str:
        return (
            f"postgresql+asyncpg://{quote_plus(self.db_user)}:{quote_plus(self.db_password)}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )
