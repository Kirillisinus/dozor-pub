"""Ошибки приложения."""


class FieldError(Exception):
    """Ошибка, относящаяся к полю формы (409 по уникальности): detail + field в ответе."""

    def __init__(self, status: int, field: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.field = field
        self.message = message
