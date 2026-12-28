"""Custom application exceptions and FastAPI error handlers."""

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


class AppBaseError(Exception):
    """Base exception for all domain and infrastructure errors."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code: str = "INTERNAL_ERROR",
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details


class RecordNotFoundError(AppBaseError):
    """Raised when an active entity does not exist or is soft-deleted."""

    def __init__(
        self,
        message: str = "Requested record was not found.",
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="RECORD_NOT_FOUND",
            details=details,
        )


class ConflictError(AppBaseError):
    """Raised when an operation conflicts with current resource state."""

    def __init__(
        self,
        message: str = "Operation conflicts with resource state.",
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_409_CONFLICT,
            error_code="CONFLICT",
            details=details,
        )


class ValidationError(AppBaseError):
    """Raised when domain-level input validation fails."""

    def __init__(self, message: str = "Invalid request parameters.", details: Any = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="VALIDATION_ERROR",
            details=details,
        )


class RetentionPolicyViolationError(AppBaseError):
    """Raised when any code attempts to physically delete a 7-year retained record."""

    def __init__(
        self,
        message: str = (
            "Physical deletion is prohibited under the 7-year retention policy. "
            "Use soft delete instead."
        ),
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="RETENTION_POLICY_VIOLATION",
            details=details,
        )


class DatabaseUnavailableError(AppBaseError):
    """Raised when PostgreSQL cannot serve a request."""

    def __init__(
        self,
        message: str = "Database is temporarily unavailable.",
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="DATABASE_UNAVAILABLE",
            details=details,
        )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach consistent JSON error handlers to the FastAPI application."""

    @app.exception_handler(AppBaseError)
    async def handle_app_error(_request: Request, exc: AppBaseError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.error_code,
                    "message": exc.message,
                    "details": exc.details,
                }
            },
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_sqlalchemy_error(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.exception("Unhandled database error occurred: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "error": {
                    "code": "DATABASE_ERROR",
                    "message": "A database error occurred while processing the request.",
                    "details": None,
                }
            },
        )
