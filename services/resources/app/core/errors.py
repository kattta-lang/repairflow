# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Єдиний формат помилок усіх сервісів.

    {"error": "<код>", "message": "<текст для людини>", "correlation_id": "<id>"}

Код — стабільний ідентифікатор для фронтенду й тестів; текст — українською.
Деталі неочікуваних винятків назовні не віддаються: лише в лог.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .correlation import get_correlation_id

log = logging.getLogger(__name__)

_HTTP_CODES = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed"}
_HTTP_MESSAGES = {
    401: "Потрібна автентифікація",
    403: "Недостатньо прав",
    404: "Не знайдено",
    405: "Метод не підтримується",
}


class ApiError(Exception):
    """Очікувана помилка з HTTP-статусом, кодом і повідомленням."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": code, "message": message, "correlation_id": get_correlation_id()},
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        message = _HTTP_MESSAGES.get(exc.status_code, str(exc.detail))
        return error_response(exc.status_code, code, message)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        return error_response(422, "validation_error", "Некоректні дані запиту")

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception):
        log.exception("необроблений виняток")
        return error_response(500, "internal_error", "Внутрішня помилка сервісу")
