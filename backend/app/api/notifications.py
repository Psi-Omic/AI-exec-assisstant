from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..auth.deps import current_user
from ..database.session import get_db
from ..models import User
from ..notifications.engine import NotificationEngine

router = APIRouter(tags=["notifications"])


@router.get("/notifications/pending")
def pending(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Due notifications for this user (each returned once) and when the device should check again."""
    res = NotificationEngine(db, user).pending()
    db.commit()
    return res
