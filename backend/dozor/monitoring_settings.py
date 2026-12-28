"""Числовые параметры мониторинга и чтение общего снимка."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.icmp_settings import IcmpConfig
from dozor.models import Setting


class SnmpConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    poll_interval_s: float = Field(gt=0, allow_inf_nan=False)
    timeout_s: float = Field(gt=0, allow_inf_nan=False)
    retry_count: int = Field(ge=0)


class Threshold(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    warning: float = Field(ge=0, allow_inf_nan=False)
    alarm: float = Field(ge=0, allow_inf_nan=False)
    hysteresis: float = Field(ge=0, le=100, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        if self.alarm <= self.warning:
            raise ValueError("Порог аварии должен быть выше порога предупреждения")
        return self


class PercentThreshold(Threshold):
    warning: float = Field(ge=0, le=100, allow_inf_nan=False)
    alarm: float = Field(ge=0, le=100, allow_inf_nan=False)


class MonitoringThresholds(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    utilization: PercentThreshold = PercentThreshold(warning=70, alarm=90, hysteresis=5)
    rtt: Threshold = Threshold(warning=50, alarm=200, hysteresis=5)
    loss: PercentThreshold = PercentThreshold(warning=10, alarm=50, hysteresis=5)


class MonitoringConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    icmp: IcmpConfig
    snmp: SnmpConfig
    thresholds: MonitoringThresholds


def _read_fields(
    values: dict[str, str], prefix: str, model: type[BaseModel]
) -> dict[str, int | float]:
    return {
        field: (int if info.annotation is int else float)(values[f"{prefix}{field}"])
        for field, info in model.model_fields.items()
        if f"{prefix}{field}" in values
    }


def _threshold_keys() -> list[str]:
    return [
        f"{parameter}_{field}"
        for parameter in MonitoringThresholds.model_fields
        for field in Threshold.model_fields
    ]


async def read_thresholds(db: AsyncSession) -> MonitoringThresholds:
    rows = await db.execute(
        select(Setting.key, Setting.value).where(Setting.key.in_(_threshold_keys()))
    )
    values = dict(rows.all())
    defaults = MonitoringThresholds().model_dump()
    return MonitoringThresholds.model_validate(
        {
            parameter: defaults[parameter] | _read_fields(values, f"{parameter}_", Threshold)
            for parameter in defaults
        }
    )


async def read_monitoring_settings(db: AsyncSession) -> MonitoringConfig:
    """Прочитать все параметры одним запросом, сохраняя согласованность снимка."""
    keys = [
        *IcmpConfig.model_fields,
        *(f"snmp_{field}" for field in SnmpConfig.model_fields),
        *_threshold_keys(),
    ]
    rows = await db.execute(select(Setting.key, Setting.value).where(Setting.key.in_(keys)))
    values = {key: value for key, value in rows}
    return MonitoringConfig.model_validate(
        {
            "icmp": {key: values[key] for key in IcmpConfig.model_fields if key in values},
            "snmp": _read_fields(values, "snmp_", SnmpConfig),
            "thresholds": {
                parameter: _read_fields(values, f"{parameter}_", Threshold)
                for parameter in MonitoringThresholds.model_fields
            },
        }
    )


async def store_monitoring_settings(db: AsyncSession, config: MonitoringConfig) -> bool:
    values = {key: str(value) for key, value in config.icmp.model_dump().items()}
    values.update({f"snmp_{key}": str(value) for key, value in config.snmp.model_dump().items()})
    for parameter, threshold in config.thresholds.model_dump().items():
        values.update({f"{parameter}_{key}": str(value) for key, value in threshold.items()})

    updated = await db.execute(
        update(Setting)
        .where(Setting.key.in_(values))
        .values(value=case(values, value=Setting.key))
        .returning(Setting.key)
    )
    if set(updated.scalars()) != values.keys():
        await db.rollback()
        return False
    await db.commit()
    return True
