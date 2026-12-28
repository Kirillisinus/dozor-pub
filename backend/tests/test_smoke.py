"""Тест-заглушка каркаса: без БД, сети и стенда."""

from dozor.codes import State
from dozor.main import create_app


def test_skeleton():
    assert State.OK == 0
    assert State.WARNING == 1
    assert State.ALARM == 2
    assert State.NO_DATA == 3

    # lifespan не запускается: проверяем только состав маршрутов
    # (схема openapi строится без БД, хотя /openapi.json отключён)
    assert "/api/health" in create_app().openapi()["paths"]
