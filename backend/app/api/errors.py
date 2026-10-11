from __future__ import annotations

from fastapi import HTTPException


class ApiError(HTTPException):
    """Consistent error body: {"detail": {"code": ..., "message": ..., ...extra}}"""

    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(status_code=status, detail={"code": code, "message": message, **extra})


def not_found(what: str = "resource") -> ApiError:
    # identical response for "doesn't exist" and "belongs to someone else" (no ID probing)
    return ApiError(404, "not_found", f"{what} not found")
