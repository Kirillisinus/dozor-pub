"""Схемы запросов и ответов API (Pydantic v2). Правила — 002-users-roles-auth/data-model.md."""

import re

from pydantic import BaseModel, ConfigDict, field_validator

from dozor.codes import Role
from dozor.models import AppUser

PASSWORD_MIN = 8
PASSWORD_MAX = 128
LOGIN_RE = r"^[a-z0-9._-]{3,50}$"
FULL_NAME_MAX = 150

ROLE_TO_API = {Role.OPERATOR: "operator", Role.ADMIN: "admin"}
ROLE_FROM_API = {value: key for key, value in ROLE_TO_API.items()}

MSG_LOGIN = "Логин: от 3 до 50 символов — строчные латинские буквы, цифры, «.», «_», «-»"
MSG_FULL_NAME = "ФИО: от 1 до 150 символов"
MSG_ROLE = "Роль: оператор или администратор"
MSG_PASSWORD = "Пароль: от 8 до 128 символов"
MSG_LOGIN_PASSWORD_EMPTY = "Введите логин и пароль"


def _check_password(value: str) -> str:
    if not PASSWORD_MIN <= len(value) <= PASSWORD_MAX:
        raise ValueError(MSG_PASSWORD)
    return value


def _check_full_name(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= FULL_NAME_MAX:
        raise ValueError(MSG_FULL_NAME)
    return value


def _check_role(value: str) -> str:
    if value not in ROLE_FROM_API:
        raise ValueError(MSG_ROLE)
    return value


class LoginIn(BaseModel):
    login: str
    password: str

    @field_validator("login")
    @classmethod
    def _login(cls, value: str) -> str:
        value = value.strip().lower()
        if not value:
            raise ValueError(MSG_LOGIN_PASSWORD_EMPTY)
        return value

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        if not value:
            raise ValueError(MSG_LOGIN_PASSWORD_EMPTY)
        return value


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _new_password(cls, value: str) -> str:
        return _check_password(value)


class UserCreateIn(BaseModel):
    login: str
    full_name: str
    role: str
    password: str

    @field_validator("login")
    @classmethod
    def _login(cls, value: str) -> str:
        if not re.fullmatch(LOGIN_RE, value):
            raise ValueError(MSG_LOGIN)
        return value

    @field_validator("full_name")
    @classmethod
    def _full_name(cls, value: str) -> str:
        return _check_full_name(value)

    @field_validator("role")
    @classmethod
    def _role(cls, value: str) -> str:
        return _check_role(value)

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return _check_password(value)


class UserUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = None
    role: str | None = None
    is_active: bool | None = None

    @field_validator("full_name")
    @classmethod
    def _full_name(cls, value: str | None) -> str | None:
        return None if value is None else _check_full_name(value)

    @field_validator("role")
    @classmethod
    def _role(cls, value: str | None) -> str | None:
        return None if value is None else _check_role(value)


class PasswordSetIn(BaseModel):
    password: str

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return _check_password(value)


class MeOut(BaseModel):
    id: int
    login: str
    full_name: str
    role: str


class UserOut(BaseModel):
    id: int
    login: str
    full_name: str
    role: str
    is_active: bool


def me_out(user: AppUser) -> MeOut:
    return MeOut(
        id=user.id, login=user.login, full_name=user.full_name, role=ROLE_TO_API[Role(user.role)]
    )


def user_out(user: AppUser) -> UserOut:
    return UserOut(
        id=user.id,
        login=user.login,
        full_name=user.full_name,
        role=ROLE_TO_API[Role(user.role)],
        is_active=user.is_active,
    )
