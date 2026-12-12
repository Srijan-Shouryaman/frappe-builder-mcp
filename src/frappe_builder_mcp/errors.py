"""Structured error hierarchy for Frappe Builder MCP."""

from __future__ import annotations

from typing import Any


class FBMcpError(Exception):
    """Base error with machine-readable code and optional details."""

    code: str = "FBMCP_ERROR"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload


class ConfigError(FBMcpError):
    code = "CONFIG_ERROR"


class FrappeAPIError(FBMcpError):
    code = "FRAPPE_API_ERROR"

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        exc_type: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged = dict(details or {})
        if status_code is not None:
            merged["status_code"] = status_code
        if exc_type:
            merged["exc_type"] = exc_type
        super().__init__(message, details=merged)
        self.status_code = status_code
        self.exc_type = exc_type


class NotFoundError(FBMcpError):
    code = "NOT_FOUND"


class ValidationError(FBMcpError):
    code = "VALIDATION_ERROR"


class ConflictError(FBMcpError):
    code = "CONFLICT"


class PublishDisabledError(FBMcpError):
    code = "PUBLISH_DISABLED"
