from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth.deps import client_ip
from ..auth.tokens import revoke_family, rotate_refresh_token, token_pair
from ..config import get_settings
from ..database.session import get_db
from ..models import User
from ..security.crypto import hash_password, obfuscated_account_id, verify_password
from ..security.ratelimit import limiter
from ..services import preferences
from ..services.audit import audit, track
from .errors import ApiError

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=10, max_length=200)
    display_name: str | None = Field(None, max_length=120)
    timezone: str = "UTC"
    device: str | None = Field(None, max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(..., max_length=200)
    device: str | None = Field(None, max_length=120)


class RefreshIn(BaseModel):
    refresh_token: str = Field(..., max_length=200)
    device: str | None = Field(None, max_length=120)


def user_public(u: User) -> dict:
    return {"id": str(u.id), "email": u.email, "display_name": u.display_name, "timezone": u.timezone,
            "morning_time": u.morning_time, "evening_time": u.evening_time}


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    limiter.check(f"auth:ip:{client_ip(request)}", get_settings().auth_rate_per_minute)
    try:
        tz = preferences.validate("timezone", body.timezone)
    except preferences.PreferenceError:
        tz = "UTC"
    email = body.email.strip().lower()
    allow = get_settings().signup_allowlist
    if allow and email not in allow:
        raise ApiError(403, "signup_closed", "Sign-ups are closed on this server.")
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise ApiError(409, "email_taken", "An account with this email already exists. Sign in instead.")
    import uuid
    uid = uuid.uuid4()
    u = User(id=uid, email=email, password_hash=hash_password(body.password), display_name=body.display_name,
             timezone=tz, obfuscated_account_id=obfuscated_account_id(str(uid)), notification_preferences={},
             planning_preferences={})
    db.add(u)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "email_taken", "An account with this email already exists. Sign in instead.")
    audit(db, u.id, "register", "User", u.id, None, {"timezone": tz})
    track(db, u.id, "account_created")
    pair = token_pair(db, u, device=body.device)
    db.commit()
    return pair | {"user": user_public(u)}


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    email = body.email.strip().lower()
    limiter.check(f"auth:ip:{client_ip(request)}", s.auth_rate_per_minute)
    limiter.check(f"auth:email:{email}", s.auth_rate_per_minute)
    u = db.scalar(select(User).where(func.lower(User.email) == email))
    if u is None or not verify_password(body.password, u.password_hash):
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect.")
    audit(db, u.id, "login", "User", u.id)
    pair = token_pair(db, u, device=body.device)
    db.commit()
    return pair | {"user": user_public(u)}


@router.post("/refresh")
def refresh(body: RefreshIn, request: Request, db: Session = Depends(get_db)):
    limiter.check(f"auth:refresh:{client_ip(request)}", get_settings().auth_rate_per_minute * 6)
    user, pair = rotate_refresh_token(db, body.refresh_token, body.device)
    db.commit()
    return pair | {"user": user_public(user)}


@router.post("/logout", status_code=204)
def logout(body: RefreshIn, db: Session = Depends(get_db)):
    revoke_family(db, body.refresh_token)
    db.commit()
    return Response(status_code=204)
