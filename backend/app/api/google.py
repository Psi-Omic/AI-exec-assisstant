"""Google Sheet log: connect, status, manual sync, disconnect. See app/google/sheets.py."""
from __future__ import annotations

import html

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from ..auth.deps import current_user
from ..database.session import SessionLocal, get_db
from ..google import sheets
from ..models import GoogleConnection, User
from ..services.audit import audit
from .errors import ApiError
from .public import _page

router = APIRouter(prefix="/google", tags=["google"])


@router.post("/connect-link")
def connect_link(user: User = Depends(current_user)):
    """The app opens this URL in the browser; Google sends the user back to /google/callback."""
    if not sheets.configured():
        raise ApiError(503, "google_not_configured", "Google Sheets isn't set up on the server yet.")
    return {"url": sheets.auth_url(str(user.id))}


@router.get("/callback", response_class=HTMLResponse, include_in_schema=False)
def callback(state: str = Query(""), code: str | None = Query(None), error: str | None = Query(None)):
    if error:
        return _page("Google Sheets", "<h1>Not connected</h1><p>You cancelled or Google refused the request. "
                                      "You can try again from the app's Settings.</p>", 400)
    db = SessionLocal()
    try:
        user = db.get(User, sheets.read_state(state))
        if user is None or not code:
            raise sheets.GoogleError("This link is invalid. Start again from the app.")
        conn = sheets.connect(db, user, code)
        audit(db, user.id, "google_connected", "GoogleConnection", user.id, None, {"email": conn.google_email})
        db.commit()
        uid = str(user.id)
    except sheets.GoogleError as exc:
        return _page("Google Sheets", f"<h1>Not connected</h1><p class='err'>{html.escape(str(exc))}</p>", 400)
    finally:
        db.close()
    sheets.schedule(uid)
    return _page("Google Sheets", "<h1>Connected</h1><p class='ok'>Exec Assistant is creating a sheet called "
                                  "<b>Exec Assistant</b> in your Google Drive and will keep it up to date.</p>"
                                  "<p>You can close this page and go back to the app.</p>")


@router.get("/status")
def get_status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return sheets.status(db.get(GoogleConnection, user.id))


@router.post("/sync")
def sync_now(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if db.get(GoogleConnection, user.id) is None:
        raise ApiError(404, "not_connected", "Google Sheets isn't connected.")
    db.close()
    return sheets.sync_user(str(user.id))


@router.delete("", status_code=204)
def disconnect(user: User = Depends(current_user), db: Session = Depends(get_db)):
    conn = db.get(GoogleConnection, user.id)
    if conn is not None:
        sheets.revoke(conn)
        db.delete(conn)
        audit(db, user.id, "google_disconnected", "GoogleConnection", user.id)
        db.commit()
