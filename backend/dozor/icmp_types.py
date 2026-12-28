"""Данные пробы ICMP и общая проверка настроек опроса."""

from datetime import UTC, datetime
from decimal import Decimal
from ipaddress import IPv4Address
from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class IcmpProbe(BaseModel):
    """Результат одной пробы. Пустой RTT обозначает тайм-аут."""

    model_config = ConfigDict(frozen=True)

    node_id: int = Field(gt=0)
    ip_address: IPv4Address
    finished_at: AwareDatetime
    rtt_ms: float | None = Field(ge=0, allow_inf_nan=False)

    @field_validator("finished_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class IcmpConfig(BaseModel):
    """Полный набор параметров из API или таблицы настроек."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    poll_interval_s: float = Field(ge=1, le=7.5, allow_inf_nan=False)
    icmp_timeout_s: float = Field(ge=0.5, le=1, allow_inf_nan=False)
    retry_count: int = Field(ge=0, le=4)
    recovery_count: int = Field(ge=1)
    loss_window: int = Field(ge=1)

    @field_validator("poll_interval_s", "icmp_timeout_s", mode="before")
    @classmethod
    def validate_seconds_type(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("Укажите время числом")
        return value

    @field_validator("retry_count", "recovery_count", "loss_window", mode="before")
    @classmethod
    def validate_count_type(cls, value: object) -> object:
        if type(value) not in (int, str):
            raise ValueError("Укажите целое число")
        if isinstance(value, str):
            # Проверяем формат строк из БД, оставляя строгому режиму API проверку типа.
            int(value)
        return value

    @model_validator(mode="after")
    def validate_series_budget(self) -> Self:
        interval = Decimal(str(self.poll_interval_s))
        timeout = Decimal(str(self.icmp_timeout_s))
        if interval + (self.retry_count + 1) * timeout > 8:
            raise ValueError("Период опроса и время всей серии проб должны укладываться в 8 с")
        return self
