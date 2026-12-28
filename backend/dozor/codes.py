"""Числовые коды состояний, ролей и важности событий (таблица 5.6 записки)."""

from enum import IntEnum


class State(IntEnum):
    OK = 0
    WARNING = 1
    ALARM = 2
    NO_DATA = 3


class Role(IntEnum):
    OPERATOR = 1
    ADMIN = 2


class Severity(IntEnum):
    INFO = 1
    WARNING = 2
    ALARM = 3
