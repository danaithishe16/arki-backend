"""One error shape for the whole API: {"code", "message", "details"}.

Error codes are listed in docs/api.md ("Errors"). Raise `AppError` (or a subclass) from services;
request-validation failures are converted to `VALIDATION_ERROR` here.
"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class AppError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, details: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status_code, self.details = code, message, status_code, details or {}


class PermissionDenied(AppError):
    def __init__(self, permission: str):
        super().__init__(
            "PERMISSION_DENIED", f"Missing permission: {permission}", 403, {"permission": permission}
        )


class NotAuthenticated(AppError):
    def __init__(self, message: str = "Login required"):
        super().__init__("NOT_AUTHENTICATED", message, 401)


class NotFound(AppError):
    def __init__(self, entity: str):
        super().__init__("NOT_FOUND", f"{entity} not found", 404, {"entity": entity})


class Conflict(AppError):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(code, message, 409, details)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "details": exc.details},
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(p) for p in e.get("loc", ())),
                "message": e.get("msg", ""),
                "type": e.get("type"),
            }
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={"code": "VALIDATION_ERROR", "message": "Invalid request", "details": {"errors": errors}},
        )
