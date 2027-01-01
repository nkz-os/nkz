"""Answers shared by the routers."""

from fastapi.responses import JSONResponse

RETRY_AFTER_S = 30


def unavailable(error: str) -> JSONResponse:
    """503 for a store that did not answer: never an empty result, never a 404."""
    return JSONResponse(
        # In the body too: a browser on another origin is not shown the header.
        {"error": error, "retry_after": RETRY_AFTER_S},
        status_code=503,
        headers={"Retry-After": str(RETRY_AFTER_S)},
    )
