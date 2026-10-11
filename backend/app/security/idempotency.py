"""Idempotency-Key support for critical mutations (spec section 21).

The work and the idempotency record are committed in one transaction. A retried request with the
same key returns the stored response instead of writing again. The same key with a different body is
rejected.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..api.errors import ApiError
from ..models import IdempotencyRecord, User
from ..services.audit import jsonable


def _hash(payload: Any) -> str:
    return hashlib.sha256(json.dumps(jsonable(payload), sort_keys=True, default=str).encode()).hexdigest()


def idempotent(db: Session, user: User, key: str | None, payload: Any, work: Callable[[], tuple[int, Any]]):
    if not key:
        status, body = work()
        db.commit()
        return JSONResponse(jsonable(body), status_code=status)
    if len(key) > 100:
        raise ApiError(422, "invalid_idempotency_key", "Idempotency-Key is too long.")
    h = _hash(payload)
    rec = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.user_id == user.id, IdempotencyRecord.key == key))
    if rec:
        if rec.request_hash != h:
            raise ApiError(422, "idempotency_key_reused", "This Idempotency-Key was used for a different request.")
        return JSONResponse(rec.response, status_code=rec.status_code, headers={"Idempotent-Replay": "true"})
    status, body = work()
    body = jsonable(body)
    db.add(IdempotencyRecord(user_id=user.id, key=key, request_hash=h, status_code=status, response=body))
    try:
        db.commit()
    except IntegrityError:  # a concurrent request with the same key won the race: discard our writes
        db.rollback()
        rec = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.user_id == user.id, IdempotencyRecord.key == key))
        return JSONResponse(rec.response, status_code=rec.status_code, headers={"Idempotent-Replay": "true"})
    return JSONResponse(body, status_code=status)
