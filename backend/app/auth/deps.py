from __future__ import annotations

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from ..api.errors import ApiError
from ..config import get_settings
from ..database.session import get_db
from ..models import User
from ..security.ratelimit import limiter
from .tokens import decode_access_token


def current_user(request: Request, authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError(401, "unauthenticated", "Sign in required.")
    user_id = decode_access_token(authorization.split(" ", 1)[1].strip())
    user = db.get(User, user_id)
    if user is None:
        raise ApiError(401, "invalid_token", "Session expired - please sign in again.")
    limiter.check(f"api:{user.id}", get_settings().api_rate_per_minute)
    request.state.user_id = str(user.id)
    return user


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")
