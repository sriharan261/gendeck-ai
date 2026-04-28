"""Structured HTTP request/response logging middleware.

Emits two log events per request:
  http.request.start  — method, path, request_id
  http.request.end    — status_code, duration_ms
"""

import time

import structlog
from starlette.requests import Request
from starlette.responses import Response

logger = structlog.get_logger()


async def logging_middleware(request: Request, call_next) -> Response:
    start = time.monotonic()
    logger.info(
        "http.request.start",
        method=request.method,
        path=request.url.path,
        request_id=getattr(request.state, "request_id", ""),
    )
    try:
        response = await call_next(request)
    except Exception:
        duration_ms = round((time.monotonic() - start) * 1000, 1)
        logger.exception(
            "http.request.error",
            method=request.method,
            path=request.url.path,
            duration_ms=duration_ms,
        )
        raise
    duration_ms = round((time.monotonic() - start) * 1000, 1)
    logger.info(
        "http.request.end",
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        duration_ms=duration_ms,
    )
    return response
