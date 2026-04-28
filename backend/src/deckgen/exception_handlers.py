"""Global exception handlers (§12.8).

All errors produce the uniform ErrorResponse shape. Registered in main.py
via install_exception_handlers(app).
"""

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from deckgen.generation.pipeline import SanityCheckFailed
from deckgen.llm.errors import (
    LLMBudgetExceededError,
    LLMGenerationError,
    LLMProviderUnhealthyError,
    LLMTimeoutError,
)
from deckgen.schemas.api import ErrorResponse

logger = structlog.get_logger()


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unknown")


def _err(
    status: int,
    code: str,
    message: str,
    request_id: str,
    retry_after: int | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        error_code=code,
        message=message,
        request_id=request_id,
        retry_after=retry_after,
    )
    headers: dict[str, str] = {"X-Request-Id": request_id}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(status_code=status, content=body.model_dump(), headers=headers)


def _default_code_for_status(status: int) -> str:
    return {
        400: "bad_request",
        401: "session_invalid",
        403: "auth_required",
        404: "not_found",
        409: "invalid_state",
        429: "rate_limited",
        422: "validation_failed",
    }.get(status, "error")


def install_exception_handlers(app: FastAPI) -> None:

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        message = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
            for e in exc.errors()[:3]
        )
        return _err(422, "validation_failed", message, _request_id(request))

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        # If detail is a dict (from rate_limit dep), extract fields
        if isinstance(detail, dict):
            code = detail.get("error_code", _default_code_for_status(exc.status_code))
            message = detail.get("message", str(detail))
            retry_after = detail.get("retry_after")
        else:
            code = _default_code_for_status(exc.status_code)
            message = str(detail)
            retry_after = None
        return _err(exc.status_code, code, message, _request_id(request), retry_after)

    @app.exception_handler(LLMBudgetExceededError)
    async def _budget(request: Request, exc: LLMBudgetExceededError):
        return _err(
            503, "budget_exceeded",
            "Daily generation budget reached. Try again after midnight UTC.",
            _request_id(request),
            retry_after=getattr(exc, "retry_after_s", None),
        )

    @app.exception_handler(LLMProviderUnhealthyError)
    async def _unhealthy(request: Request, exc: LLMProviderUnhealthyError):
        return _err(
            503, "provider_unhealthy",
            "Our narrative engine is temporarily unavailable.",
            _request_id(request),
            retry_after=getattr(exc, "retry_after_s", 60),
        )

    @app.exception_handler(LLMTimeoutError)
    async def _timeout(request: Request, exc: LLMTimeoutError):
        return _err(
            504, "llm_timeout",
            "The narrative engine took too long. Try again.",
            _request_id(request),
        )

    @app.exception_handler(LLMGenerationError)
    async def _gen(request: Request, exc: LLMGenerationError):
        return _err(
            502, "llm_failure",
            "The narrative engine couldn't complete your request.",
            _request_id(request),
        )

    @app.exception_handler(SanityCheckFailed)
    async def _sanity(request: Request, exc: SanityCheckFailed):
        return _err(502, exc.code, exc.user_message, _request_id(request))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        logger.exception("http.unhandled", request_id=_request_id(request))
        return _err(
            500, "internal_error",
            "An unexpected error occurred.",
            _request_id(request),
        )
