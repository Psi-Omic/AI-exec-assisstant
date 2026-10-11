"""Access tokens (short-lived JWT) and refresh tokens (opaque, hashed, rotating)."""
from __future__ import annotations

import uuid
from datetime import timedelta

import jwt
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..api.errors import ApiError
from ..config import get_settings
from ..models import RefreshToken, User
from ..security.crypto import new_opaque_token, sha256_hex
from ..services import clock
from ..services.audit import audit

ALGO = "HS256"


def issue_access_token(user: User) -> str:
    s = get_settings()
    now = clock.utcnow()
    payload = {"sub": str(user.id), "iat": int(now.timestamp()),
               "exp": int((now + timedelta(minutes=s.access_token_minutes)).timestamp()), "typ": "access"}
    return jwt.encode(payload, s.jwt_secret, algorithm=ALGO)


def decode_access_token(token: str) -> uuid.UUID:
    s = get_settings()
    try:
        # signature/format checked by PyJWT; expiry checked against our (testable) clock
        payload = jwt.decode(token, s.jwt_secret, algorithms=[ALGO],
                             options={"require": ["exp", "sub"], "verify_exp": False, "verify_iat": False,
                                      "verify_nbf": False})
        if payload.get("typ") != "access" or payload["exp"] < int(clock.utcnow().timestamp()):
            raise jwt.InvalidTokenError("expired")
        return uuid.UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise ApiError(401, "invalid_token", "Session expired - please sign in again.")


def issue_refresh_token(db: Session, user: User, family_id: uuid.UUID | None = None, device: str | None = None) -> str:
    raw = new_opaque_token()
    db.add(RefreshToken(user_id=user.id, token_hash=sha256_hex(raw), family_id=family_id or uuid.uuid4(),
                        expires_at=clock.utcnow() + timedelta(days=get_settings().refresh_token_days),
                        device=(device or "")[:120] or None))
    return raw


def token_pair(db: Session, user: User, family_id: uuid.UUID | None = None, device: str | None = None) -> dict:
    return {"access_token": issue_access_token(user), "refresh_token": issue_refresh_token(db, user, family_id, device),
            "token_type": "bearer", "expires_in": get_settings().access_token_minutes * 60}


def rotate_refresh_token(db: Session, raw: str, device: str | None = None) -> tuple[User, dict]:
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)).with_for_update())
    now = clock.utcnow()
    if row is None:
        raise ApiError(401, "invalid_refresh", "Please sign in again.")
    if row.revoked_at is not None:
        # reuse of a rotated token: assume theft, revoke the whole family
        db.execute(update(RefreshToken).where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=now))
        audit(db, row.user_id, "refresh_reuse_detected", "Session", row.family_id, actor="system")
        db.commit()
        raise ApiError(401, "invalid_refresh", "Please sign in again.")
    if row.expires_at <= now:
        raise ApiError(401, "invalid_refresh", "Please sign in again.")
    user = db.get(User, row.user_id)
    if user is None:
        raise ApiError(401, "invalid_refresh", "Please sign in again.")
    row.revoked_at = now
    pair = token_pair(db, user, row.family_id, device)
    return user, pair


def revoke_family(db: Session, raw: str) -> None:
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)))
    if row:
        db.execute(update(RefreshToken).where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=clock.utcnow()))


def revoke_all(db: Session, user_id: uuid.UUID) -> None:
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
               .values(revoked_at=clock.utcnow()))
