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
    from ..google import sheets
    sheets.refresh(str(user.id))  # pick up edits made in the Google Sheet before the assistant reads tasks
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


@router.post("/briefing")
def briefing(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Wake-up briefing read aloud after "I'm up": open tasks, today's meetings, what's urgent. Built from stored data
    (no model call, so it works on every plan and costs nothing). Pro users continue into the morning planning routine."""
    from ..google import sheets
    from ..services import clock
    sheets.refresh(str(user.id))
    wf = Workflows(db, user)
    today = clock.now_in(user.timezone).date()
    text = wf.spoken_briefing(today)
    workflow = {"mode": "idle", "phase": None}
    if entitlements.has_feature(db, user, "ai_routines"):
        wf.set(wf.state(), "morning", "awaiting_goals", today, {})
        workflow = {"mode": "morning", "phase": "awaiting_goals"}
    db.add(ChatMessage(user_id=user.id, role="assistant", content=text, visible=True))
    db.commit()
    return {"reply": text, "tools_used": [], "workflow": workflow}


@router.post("/evening-briefing")
def evening_briefing(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Evening check-in read aloud after "Let's review": what got done, what's still open, tomorrow's first meeting.
    Built from stored data (no model call). Pro users continue into the evening review routine."""
    from ..google import sheets
    from ..services import clock
    sheets.refresh(str(user.id))
    wf = Workflows(db, user)
    today = clock.now_in(user.timezone).date()
    text = wf.spoken_evening(today)
    workflow = {"mode": "idle", "phase": None}
    if entitlements.has_feature(db, user, "ai_routines"):
        from ..planning.service import PlanningService
        ps = PlanningService(db, user)
        wf.set(wf.state(), "evening", "awaiting_review", today,
               {"review_tasks": [ps.tasks.ref(t) for t in ps.unfinished_for_day(today)]})
        workflow = {"mode": "evening", "phase": "awaiting_review"}
    db.add(ChatMessage(user_id=user.id, role="assistant", content=text, visible=True))
    db.commit()
    return {"reply": text, "tools_used": [], "workflow": workflow}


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


@router.get("/check")
def check(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Connection check for Settings: is the server's AI set up and working? Makes one tiny model call.
    Says what is wrong in plain words (never the key itself) so a broken setup is easy to fix."""
    from ..ai.llm import LLMUnavailable, get_client
    from ..config import get_settings
    from ..security.ratelimit import limiter
    from ..services.plans import model_for

    limiter.check(f"aicheck:{user.id}", 3)
    model = model_for(entitlements.tier_of(db, user), "chat")
    client = get_client()
    if client is None:
        return {"server": "ok", "ai": "not_configured", "model": model,
                "message": "The server has no OpenAI key. Add OPENAI_API_KEY in Render > Environment."}
    try:
        client.complete(model, [{"role": "user", "content": "Reply with the word OK."}], None)
    except LLMUnavailable as exc:
        detail = str(exc)
        if "HTTP 401" in detail or "HTTP 403" in detail or "API key" in detail:
            status, msg = "key_rejected", (f"The AI provider rejected the key ({detail.split(':', 1)[-1].strip()[:120]}). "
                                           "Check OPENAI_API_KEY in Render > Environment.")
        elif "HTTP 429" in detail:
            status, msg = "no_credit", (f"The AI provider says this key is out of credit or over its free limit for "
                                        f"'{model}': {detail.split(':', 1)[-1].strip()[:160]}. Try a different AI_MODEL "
                                        "or add credit.")
        elif "HTTP 404" in detail or "model" in detail.lower():
            status, msg = "model_unavailable", (f"The model '{model}' isn't available to this key "
                                                f"({detail.split(':', 1)[-1].strip()[:120]}). Set AI_MODEL in Render > "
                                                "Environment to a model your account can use.")
        elif "network" in detail:
            status, msg = "unreachable", (f"The server couldn't reach the AI provider at {get_settings().openai_base_url} "
                                          f"({detail.split(':')[-1].strip()}). Check OPENAI_BASE_URL in Render, or try "
                                          "again in a minute.")
        else:
            status, msg = "error", f"OpenAI returned an error: {detail[:160]}"
        return {"server": "ok", "ai": status, "model": model, "message": msg,
                "base_url": get_settings().openai_base_url}
    return {"server": "ok", "ai": "ok", "model": model, "message": "The assistant is connected and working."}
