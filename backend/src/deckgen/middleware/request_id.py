"""Request-ID propagation middleware (§12.9).

Reads X-Request-Id from inbound headers (validated) or generates a fresh one.
Binds it to structlog contextvars for the request lifetime and echoes it in
every response via X-Request-Id header.
"""

import uuid

import structlog
from starlette.requests import Request
from starlette.responses import Response

REQUEST_ID_HEADER = "x-request-id"


async def request_id_middleware(request: Request, call_next) -> Response:
    incoming = request.headers.get(REQUEST_ID_HEADER)
    rid = incoming if _valid_request_id(incoming) else f"req_{uuid.uuid4().hex[:16]}"
    request.state.request_id = rid
    request.state.start_time = _monotonic_ms()

    structlog.contextvars.bind_contextvars(request_id=rid)
    try:
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response
    finally:
        structlog.contextvars.clear_contextvars()


def _valid_request_id(value: str | None) -> bool:
    """Accept client-supplied IDs that look safe: alphanumeric + dash/underscore, 8–64 chars."""
    return bool(value) and 8 <= len(value) <= 64 and all(
        c.isalnum() or c in "-_" for c in value
    )


def _monotonic_ms() -> float:
    import time
    return time.monotonic() * 1000
