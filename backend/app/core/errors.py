"""Application-wide error handlers that avoid echoing request secrets."""
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


async def safe_validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Return validation locations/messages without raw input or context values."""
    # FastAPI's RequestValidationError.errors() does not expose Pydantic's
    # include_input/include_context flags on every supported version. Build a
    # deliberately minimal response instead of serializing the original errors.
    safe_errors = [
        {
            "loc": list(error.get("loc", ())),
            "type": str(error.get("type", "value_error")),
            "msg": "Invalid request value.",
        }
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": safe_errors})


def install_safe_validation_error_handler(app: FastAPI) -> None:
    """Install redacted validation responses on the application."""
    app.add_exception_handler(
        RequestValidationError,
        safe_validation_exception_handler,
    )

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]