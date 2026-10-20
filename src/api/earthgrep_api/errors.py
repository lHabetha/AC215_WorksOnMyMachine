"""The one error shape of the public API: {"error": {code, message, retry_after_s, details}} (frontend contract 4.7)."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from earthgrep.runlog import get_logger

log = get_logger("api")


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retry_after_s: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.retry_after_s, self.details = retry_after_s, details or {}


def error_response(
    status: int, code: str, message: str, retry_after_s: int | None = None, details: dict | None = None
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "retry_after_s": retry_after_s, "details": details or {}}}
    headers = {"Retry-After": str(retry_after_s)} if retry_after_s else None
    return JSONResponse(body, status_code=status, headers=headers)


_HTTP_CODES = {
    401: "unauthenticated",
    404: "not_found",
    405: "not_found",
    429: "rate_limited",
    503: "search_unavailable",
}


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError) -> JSONResponse:
        return error_response(e.status, e.code, e.message, e.retry_after_s, e.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError) -> JSONResponse:
        fields = [
            {"loc": [str(p) for p in err.get("loc", ())], "msg": err.get("msg", ""), "type": err.get("type", "")}
            for err in e.errors()
        ]
        return error_response(422, "validation_error", "The request is not valid.", details={"fields": fields})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, e: StarletteHTTPException) -> JSONResponse:
        return error_response(e.status_code, _HTTP_CODES.get(e.status_code, "internal"), str(e.detail))

    @app.exception_handler(Exception)
    async def _internal(_: Request, e: Exception) -> JSONResponse:
        log.exception("unhandled error", extra={"error": repr(e)})
        return error_response(500, "internal", "Something went wrong on our side.")
