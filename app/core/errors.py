"""One error shape for the whole API: {"code", "message", "details"}."""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class AppError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, details: dict | None = None):
        self.code, self.message, self.status_code, self.details = code, message, status_code, details or {}


class PermissionDenied(AppError):
    def __init__(self, permission: str):
        super().__init__("PERMISSION_DENIED", f"Missing permission: {permission}", 403)


class NotAuthenticated(AppError):
    def __init__(self):
        super().__init__("NOT_AUTHENTICATED", "Login required", 401)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "details": exc.details},
        )
