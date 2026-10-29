"""AI endpoints. The model is called only from here, behind auth, quotas and entitlements."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ai.orchestrator import Orchestrator
from ..auth.deps import current_user
from ..database.session import get_db
from ..models import ChatMessage, IdempotencyRecord, User
from ..planning.workflows import Workflows
from ..services import entitlements
from ..services.audit import audit, jsonable

router = APIRouter(prefix="/ai", tags=["ai"])


class ReportIn(BaseModel):
    """Report an assistant reply (Google Play's AI-generated content policy requires in-app reporting)."""
    reason: str = Field(..., pattern="^(offensive|harmful|inaccurate|other)$")
    excerpt: str = Field(..., min_length=1, max_length=1000)
    message_id: int | None = None
    comment: str | None = Field(None, max_length=500)


class ChatIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    voice: bool = False  # spoken conversation: short replies without formatting


@router.post("/chat")
def chat(body: ChatIn, user: User = Depends(current_user), db: Session = Depends(get_db),
         idempotency_key: str | None = Header(None)):
    if idempotency_key:  # a retried send must not run the tools twice
        rec = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.user_id == user.id,
                                                        IdempotencyRecord.key == idempotency_key[:100]))
        if rec:
            return JSONResponse(rec.response, status_code=rec.status_code, headers={"Idempotent-Replay": "true"})
    result = Orchestrator(db, user).chat(body.message, voice=body.voice)
    if idempotency_key:
        import hashlib
        db.add(IdempotencyRecord(user_id=user.id, key=idempotency_key[:100], status_code=200, response=jsonable(result),
                                 request_hash=hashlib.sha256(body.message.encode()).hexdigest()))
        db.commit()
    return result


@router.post("/morning-plan")
def morning_plan(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Pro: start the AI morning routine. The opener is built from stored data (no model call)."""
    entitlements.require_feature(db, user, "ai_routines")
    text = Workflows(db, user).start_morning()
    db.commit()
    return {"reply": text, "workflow": {"mode": "morning", "phase": "awaiting_goals"}}


@router.post("/evening-review")
def evening_review(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Pro: start the AI evening review conversation."""
    entitlements.require_feature(db, user, "ai_routines")
    text = Workflows(db, user).start_evening()
    db.commit()
    return {"reply": text, "workflow": {"mode": "evening", "phase": "awaiting_review"}}


@router.get("/messages")
def messages(limit: int = Query(50, ge=1, le=200), user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(ChatMessage).where(ChatMessage.user_id == user.id, ChatMessage.visible.is_(True))
                      .order_by(ChatMessage.id.desc()).limit(limit)).all()
    return [{"id": r.id, "role": r.role, "content": r.content, "created_at": r.created_at.isoformat()} for r in reversed(rows)]


@router.post("/report", status_code=201)
def report(body: ReportIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Stored as an audit event for the operator to review (query audit_events where action='ai_output_reported')."""
    if body.message_id is not None:
        owned = db.scalar(select(ChatMessage.id).where(ChatMessage.id == body.message_id, ChatMessage.user_id == user.id))
        if owned is None:
            body.message_id = None  # never link another user's message
    audit(db, user.id, "ai_output_reported", "ChatMessage", body.message_id, None,
          {"reason": body.reason, "excerpt": body.excerpt, "comment": body.comment}, "user report")
    db.commit()
    return {"status": "received"}
