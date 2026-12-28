"""Чтение и сохранение параметров опроса администратором."""

import logging
from asyncio import to_thread
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import case, update
from sqlalchemy.exc import SQLAlchemyError

from dozor.deps import DbDep, require_admin
from dozor.errors import FieldError
from dozor.icmp_settings import (
    MonitoringRoot,
    read_icmp_settings,
    read_monitoring_root,
    resolve_monitoring_root,
    store_monitoring_root,
)
from dozor.icmp_types import IcmpConfig
from dozor.models import Setting
from dozor.monitoring_settings import (
    MonitoringConfig,
    MonitoringThresholds,
    PercentThreshold,
    Threshold,
    read_monitoring_settings,
    store_monitoring_settings,
)

router = APIRouter(prefix="/api/settings", dependencies=[Depends(require_admin)])
logger = logging.getLogger(__name__)


class MonitoringRootIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root_node_id: Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)] | None


class MonitoringThresholdsIn(MonitoringThresholds):
    utilization: PercentThreshold = Field()
    rtt: Threshold = Field()
    loss: PercentThreshold = Field()


class MonitoringSettingsIn(MonitoringConfig):
    thresholds: MonitoringThresholdsIn


class CommunityStatus(BaseModel):
    default_community_set: bool


class MonitoringSettingsOut(MonitoringConfig, CommunityStatus):
    pass


class CommunityIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    community: str = Field(min_length=1, repr=False)


def _monitoring_input_error(exc: ValidationError) -> FieldError | HTTPException:
    error = exc.errors(include_url=False, include_context=False, include_input=False)[0]
    loc = error["loc"]
    kind = error["type"]
    field = ".".join(map(str, loc))
    if kind == "value_error":
        message = error["msg"].removeprefix("Value error, ")
        if loc[:1] == ("thresholds",):
            field += ".alarm"
    elif kind == "missing":
        message = "Укажите все числовые настройки мониторинга"
    elif kind == "extra_forbidden":
        return HTTPException(422, "Переданы неизвестные поля настроек мониторинга")
    elif loc[:1] == ("icmp",):
        message = FIELD_REQUIREMENTS.get(loc[-1], "Проверьте настройки ICMP")
    elif loc == ("snmp", "retry_count"):
        message = "Число повторов SNMP должно быть целым неотрицательным числом"
    elif loc[:1] == ("snmp",):
        message = "Период и время ожидания SNMP должны быть положительными конечными числами"
    elif loc[-1:] == ("hysteresis",) or loc[:2] in (
        ("thresholds", "utilization"),
        ("thresholds", "loss"),
    ):
        message = "Введите число от 0 до 100"
    else:
        message = "Проверьте числовые настройки и структуру запроса"
    return FieldError(422, field, message) if field else HTTPException(422, message)


def _monitoring_response(config: MonitoringConfig, request: Request) -> MonitoringSettingsOut:
    return MonitoringSettingsOut(
        icmp=config.icmp,
        snmp=config.snmp,
        thresholds=config.thresholds,
        default_community_set=request.app.state.snmp_communities.snapshot.default is not None,
    )


@router.get("/monitoring")
async def get_monitoring_settings(request: Request, db: DbDep) -> MonitoringSettingsOut:
    try:
        config = await read_monitoring_settings(db)
    except (ValueError, SQLAlchemyError):
        raise HTTPException(500, "Не удалось прочитать настройки мониторинга") from None
    return _monitoring_response(config, request)


@router.put("/monitoring")
async def put_monitoring_settings(
    body: Annotated[object, Body()], request: Request, db: DbDep
) -> MonitoringSettingsOut:
    try:
        config = MonitoringSettingsIn.model_validate(body, strict=True)
    except ValidationError as exc:
        raise _monitoring_input_error(exc) from None
    try:
        stored = await store_monitoring_settings(db, config)
    except SQLAlchemyError:
        raise HTTPException(500, "Не удалось сохранить настройки мониторинга") from None
    if not stored:
        raise HTTPException(500, "В базе данных отсутствуют настройки мониторинга")
    return _monitoring_response(config, request)


async def _store_community(request: Request, community: str | None) -> CommunityStatus:
    try:
        await to_thread(request.app.state.snmp_communities.store_default, community)
    except (OSError, ValueError):
        raise HTTPException(500, "Не удалось сохранить community") from None
    return CommunityStatus(default_community_set=community is not None)


@router.put("/monitoring/community")
async def put_community(body: Annotated[object, Body()], request: Request) -> CommunityStatus:
    try:
        config = CommunityIn.model_validate(body)
    except ValidationError:
        raise FieldError(422, "community", "Передайте непустую строку community") from None
    return await _store_community(request, config.community)


@router.delete("/monitoring/community")
async def delete_community(request: Request) -> CommunityStatus:
    return await _store_community(request, None)


FIELD_REQUIREMENTS = {
    "poll_interval_s": "Период опроса должен быть числом от 1 до 7,5 с",
    "icmp_timeout_s": "Время ожидания ответа должно быть числом от 0,5 до 1 с",
    "retry_count": "Число повторных проб должно быть целым числом от 0 до 4",
    "recovery_count": "Для восстановления требуется целое число ответов от 1",
    "loss_window": "Размер окна потерь должен быть целым числом от 1",
}


@router.get("/icmp")
async def get_icmp_settings(db: DbDep) -> IcmpConfig:
    try:
        return await read_icmp_settings(db)
    except ValidationError as exc:
        raise HTTPException(500, "В базе данных сохранён недопустимый набор настроек ICMP") from exc


@router.put("/icmp")
async def put_icmp_settings(body: Annotated[object, Body()], db: DbDep) -> IcmpConfig:
    try:
        config = IcmpConfig.model_validate(body, strict=True)
    except ValidationError as exc:
        error = exc.errors(include_url=False)[0]
        if error["loc"]:
            field = str(error["loc"][0])
            message = FIELD_REQUIREMENTS.get(field, "Неизвестный параметр опроса")
            raise FieldError(422, field, message) from exc
        message = error["msg"].removeprefix("Value error, ")
        if error["type"] != "value_error":
            message = "Передайте все пять настроек опроса в одном объекте JSON"
        raise HTTPException(422, message) from exc

    values = {key: str(value) for key, value in config.model_dump().items()}
    updated = await db.execute(
        update(Setting)
        .where(Setting.key.in_(values))
        .values(value=case(values, value=Setting.key))
        .returning(Setting.key)
    )
    if set(updated.scalars()) != values.keys():
        raise HTTPException(500, "В базе данных отсутствуют настройки ICMP")
    await db.commit()
    return config


@router.get("/monitoring-root")
async def get_monitoring_root(db: DbDep) -> MonitoringRoot:
    return await read_monitoring_root(db)


@router.put("/monitoring-root")
async def put_monitoring_root(
    body: MonitoringRootIn,
    request: Request,
    db: DbDep,
) -> MonitoringRoot:
    node_id = body.root_node_id
    resolved = await resolve_monitoring_root(db, node_id)
    if node_id is not None and resolved is None:
        raise FieldError(422, "root_node_id", "Узел не найден")
    await store_monitoring_root(db, node_id)
    await db.commit()
    try:
        await request.app.state.icmp.targets_for_tick()
    except SQLAlchemyError:
        logger.exception("Не удалось обновить топологию после сохранения корня мониторинга")
    return MonitoringRoot(root_node_id=node_id, resolved_root_node_id=resolved)
