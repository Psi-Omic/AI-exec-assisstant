"""Google Sheet log: keeps a spreadsheet in the user's own Google Drive up to date.

- Tasks tab: the current task list, rewritten after every change.
- Log tab: one appended row per thing that happened (what you told the assistant, its replies, task changes).

Uses OAuth with only the `drive.file` scope, so the app can see nothing in the user's Drive except the sheet it
created. The refresh token is stored encrypted. Sync runs in a background thread after each change so requests
stay fast; failures are recorded on the connection and shown in Settings, never raised to the user mid-request.
"""
from __future__ import annotations

import base64
import json
import logging
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx
import jwt
from sqlalchemy import select

from ..config import get_settings
from ..database.session import SessionLocal
from ..models import AuditEvent, ChatMessage, GoogleConnection, Project, Task, User
from ..security.crypto import decrypt, encrypt
from ..services import clock

log = logging.getLogger("app.google")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPE = "https://www.googleapis.com/auth/drive.file openid email"
DRIVE_FILE = "https://www.googleapis.com/auth/drive.file"

TASK_HEADER = ["Ref", "Task", "Project", "Status", "Priority", "Deadline", "Estimate (h)", "Done %", "Next action",
               "Blocker", "Updated"]
LOG_HEADER = ["Time", "Who", "What", "Details"]
MAX_LOG_ROWS = 300  # per sync; the rest follows on the next one


class GoogleError(Exception):
    def __init__(self, message: str, reconnect: bool = False):
        super().__init__(message)
        self.reconnect = reconnect


# ---------------------------------------------------------------- HTTP (replaceable in tests)
_transport: httpx.BaseTransport | None = None


def set_transport(t: httpx.BaseTransport | None) -> None:
    global _transport
    _transport = t


def _http() -> httpx.Client:
    return httpx.Client(timeout=20, transport=_transport)


# ---------------------------------------------------------------- OAuth
def configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret and s.public_base_url)


def redirect_uri() -> str:
    return get_settings().public_base_url.rstrip("/") + "/google/callback"


def make_state(user_id: str) -> str:
    now = int(clock.utcnow().timestamp())
    return jwt.encode({"sub": user_id, "purpose": "google_connect", "iat": now, "exp": now + 900},
                      get_settings().jwt_secret, algorithm="HS256")


def read_state(state: str) -> str:
    try:
        data = jwt.decode(state, get_settings().jwt_secret, algorithms=["HS256"],
                          options={"verify_exp": False, "verify_iat": False})
    except jwt.PyJWTError as exc:
        raise GoogleError("This link is invalid. Start again from the app.") from exc
    if data.get("purpose") != "google_connect" or int(data.get("exp", 0)) < int(clock.utcnow().timestamp()):
        raise GoogleError("This link has expired. Start again from the app.")
    return str(data["sub"])


def auth_url(user_id: str) -> str:
    s = get_settings()
    return AUTH_URL + "?" + urlencode({
        "client_id": s.google_client_id, "redirect_uri": redirect_uri(), "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
        "state": make_state(user_id)})


def _email_from_id_token(id_token: str | None) -> str | None:
    if not id_token:
        return None
    try:  # received straight from Google over TLS; only used to show which account is connected
        payload = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email")
    except (IndexError, ValueError):
        return None


def exchange_code(code: str) -> dict:
    s = get_settings()
    with _http() as h:
        r = h.post(TOKEN_URL, data={"code": code, "client_id": s.google_client_id, "client_secret": s.google_client_secret,
                                   "redirect_uri": redirect_uri(), "grant_type": "authorization_code"})
    if r.status_code != 200:
        raise GoogleError(f"Google sign-in failed (HTTP {r.status_code}). Please try again.")
    data = r.json()
    if DRIVE_FILE not in (data.get("scope") or "").split():
        raise GoogleError("Exec Assistant needs permission to create its own sheet in your Drive. "
                          "Please try again and leave that box ticked.")
    if not data.get("refresh_token"):
        raise GoogleError("Google didn't grant offline access. Please try again.")
    return {"refresh_token": data["refresh_token"], "access_token": data.get("access_token"),
            "expires_in": int(data.get("expires_in", 3600)), "email": _email_from_id_token(data.get("id_token"))}


_tokens: dict[str, tuple[str, float]] = {}  # user_id -> (access token, expiry monotonic)


def access_token(conn: GoogleConnection) -> str:
    key = str(conn.user_id)
    cached = _tokens.get(key)
    if cached and cached[1] > time.monotonic() + 60:
        return cached[0]
    s = get_settings()
    with _http() as h:
        r = h.post(TOKEN_URL, data={"client_id": s.google_client_id, "client_secret": s.google_client_secret,
                                   "refresh_token": decrypt(conn.refresh_token_enc), "grant_type": "refresh_token"})
    if r.status_code in (400, 401):
        raise GoogleError("Google access was removed. Reconnect Google Sheets in Settings.", reconnect=True)
    if r.status_code != 200:
        raise GoogleError(f"Google is unavailable (HTTP {r.status_code}); will retry.")
    data = r.json()
    _tokens[key] = (data["access_token"], time.monotonic() + int(data.get("expires_in", 3600)))
    return data["access_token"]


def revoke(conn: GoogleConnection) -> None:
    try:
        with _http() as h:
            h.post(REVOKE_URL, data={"token": decrypt(conn.refresh_token_enc)})
    except httpx.HTTPError:
        pass
    _tokens.pop(str(conn.user_id), None)


# ---------------------------------------------------------------- Sheets API
def _call(token: str, method: str, url: str, **kw) -> dict:
    with _http() as h:
        r = h.request(method, url, headers={"Authorization": f"Bearer {token}"}, **kw)
    if r.status_code == 404:
        raise FileNotFoundError(url)
    if r.status_code in (401, 403):
        raise GoogleError("Google refused access to the sheet. Reconnect Google Sheets in Settings.", reconnect=True)
    if r.status_code >= 400:
        raise GoogleError(f"Google Sheets error (HTTP {r.status_code}); will retry.")
    return r.json() if r.content else {}


def _rng(a1: str) -> str:
    return quote(a1, safe="")


def create_sheet(token: str, title: str) -> tuple[str, str]:
    body = {"properties": {"title": title},
            "sheets": [{"properties": {"title": "Tasks", "gridProperties": {"frozenRowCount": 1}}},
                       {"properties": {"title": "Log", "gridProperties": {"frozenRowCount": 1}}},
                       {"properties": {"title": "Notes", "gridProperties": {"frozenRowCount": 1}}}]}
    data = _call(token, "POST", SHEETS, json=body)
    sid = data["spreadsheetId"]
    _call(token, "PUT", f"{SHEETS}/{sid}/values/{_rng('Log!A1')}", params={"valueInputOption": "RAW"},
          json={"values": [LOG_HEADER]})
    _write_notes_header(token, sid)
    return sid, data.get("spreadsheetUrl") or f"https://docs.google.com/spreadsheets/d/{sid}/edit"


NOTES_HEADER = ["Notes for your assistant (one per row: goals, priorities, people, preferences)"]


def _write_notes_header(token: str, sid: str) -> None:
    _call(token, "PUT", f"{SHEETS}/{sid}/values/{_rng('Notes!A1')}", params={"valueInputOption": "RAW"},
          json={"values": [NOTES_HEADER]})


def _ensure_notes_tab(token: str, sid: str) -> None:
    """Sheets made before the Notes tab existed get one added."""
    meta = _call(token, "GET", f"{SHEETS}/{sid}", params={"fields": "sheets.properties.title"})
    titles = {s["properties"]["title"] for s in meta.get("sheets", [])}
    if "Notes" not in titles:
        _call(token, "POST", f"{SHEETS}/{sid}:batchUpdate",
              json={"requests": [{"addSheet": {"properties": {"title": "Notes", "gridProperties": {"frozenRowCount": 1}}}}]})
        _write_notes_header(token, sid)


# ---------------------------------------------------------------- content
def _fmt_time(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M")


def task_rows(db, user: User) -> list[list[str]]:
    tz = ZoneInfo(user.timezone)
    projects = {p.id: p.name for p in db.scalars(select(Project).where(Project.user_id == user.id))}
    order = {"Blocked": 0, "In Progress": 1, "Planned": 2, "Not Started": 3, "Deferred": 4, "Completed": 8, "Cancelled": 9}
    tasks = sorted(db.scalars(select(Task).where(Task.user_id == user.id)),
                   key=lambda t: (order.get(t.status, 5), t.deadline or datetime.max.date(), t.seq))
    rows = [TASK_HEADER]
    for t in tasks:
        rows.append([f"T-{t.seq}", t.title, projects.get(t.project_id, ""), t.status, t.priority,
                     t.deadline.isoformat() if t.deadline else "",
                     f"{t.estimate_minutes / 60:.1f}" if t.estimate_minutes else "", str(t.percent_complete),
                     t.next_action or "", t.blocker or "", _fmt_time(t.updated_at, tz) if t.updated_at else ""])
    return rows


def _describe(ev: AuditEvent) -> tuple[str, str]:
    after, before = ev.after or {}, ev.before or {}
    name = after.get("title") or after.get("name") or before.get("title") or before.get("name") or ""
    kind = {"Task": "task", "Subtask": "subtask", "Project": "project", "DailyLog": "progress"}.get(ev.entity_type,
                                                                                                   ev.entity_type.lower())
    if ev.action == "create":
        what = f"Added {kind}" if kind != "progress" else "Logged progress"
        details = name or ", ".join(f"{k}: {v}" for k, v in after.items() if v not in (None, ""))
    elif ev.action == "delete":
        what, details = f"Deleted {kind}", name
    else:
        what = f"Updated {kind}"
        changes = [f"{k}: {before.get(k, '')} -> {after.get(k)}" for k in after if k not in ("title", "name")
                   or before.get(k) != after.get(k)]
        details = (name + " | " if name else "") + "; ".join(changes)
    return what, details[:1000]


LOGGED_ENTITIES = ("Task", "Subtask", "Project", "DailyLog")


def log_rows(db, user: User, since: datetime | None) -> tuple[list[list[str]], datetime | None]:
    tz = ZoneInfo(user.timezone)
    q_chat = select(ChatMessage).where(ChatMessage.user_id == user.id, ChatMessage.visible.is_(True),
                                       ChatMessage.role.in_(["user", "assistant"]))
    q_audit = select(AuditEvent).where(AuditEvent.user_id == user.id, AuditEvent.entity_type.in_(LOGGED_ENTITIES))
    if since is not None:
        q_chat = q_chat.where(ChatMessage.created_at > since)
        q_audit = q_audit.where(AuditEvent.created_at > since)
    items: list[tuple[datetime, list[str]]] = []
    for m in db.scalars(q_chat.order_by(ChatMessage.created_at).limit(MAX_LOG_ROWS)):
        who = "You" if m.role == "user" else "Assistant"
        items.append((m.created_at, [_fmt_time(m.created_at, tz), who, "Said" if m.role == "user" else "Replied",
                                     (m.content or "")[:2000]]))
    for ev in db.scalars(q_audit.order_by(AuditEvent.created_at).limit(MAX_LOG_ROWS)):
        what, details = _describe(ev)
        who = {"assistant": "Assistant", "user": "You"}.get(ev.actor, "App")
        items.append((ev.created_at, [_fmt_time(ev.created_at, tz), who, what, details]))
    items.sort(key=lambda x: x[0])
    items = items[:MAX_LOG_ROWS]
    return [row for _, row in items], (items[-1][0] if items else since)


# ---------------------------------------------------------------- reading the sheet back (two-way)
# Columns of the Tasks tab people may edit, and the task field each one maps to.
EDITABLE = {1: "title", 3: "status", 4: "priority", 5: "deadline", 6: "estimate_minutes", 7: "percent_complete",
            8: "next_action", 9: "blocker"}
STATUS_WORDS = {"done": "Completed", "complete": "Completed", "finished": "Completed", "todo": "Not Started",
                "to do": "Not Started", "open": "Not Started", "doing": "In Progress", "wip": "In Progress",
                "started": "In Progress", "on hold": "Deferred", "later": "Deferred", "dropped": "Cancelled"}


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _parse_date(v):
    from datetime import date as _date
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):  # a date the person typed: Sheets stores days since 1899-12-30
        return _date(1899, 12, 30) + timedelta(days=int(v))
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"'{s}' isn't a date (use YYYY-MM-DD)")


def _parse(field: str, v):
    from ..tasks.service import PRIORITIES, STATUSES
    s = _text(v)
    if field == "title":
        if not s:
            raise ValueError("a task needs a name")
        return s[:300]
    if field == "status":
        match = {x.lower(): x for x in STATUSES}.get(s.lower()) or STATUS_WORDS.get(s.lower())
        if not match:
            raise ValueError(f"unknown status '{s}'")
        return match
    if field == "priority":
        match = {x.lower(): x for x in PRIORITIES}.get(s.lower())
        if not match:
            raise ValueError(f"unknown priority '{s}'")
        return match
    if field == "deadline":
        return _parse_date(v)
    if field == "estimate_minutes":
        return int(round(float(s.lower().rstrip("h ")) * 60)) if s else None
    if field == "percent_complete":
        return max(0, min(100, int(float(s.rstrip("% "))))) if s else 0
    return s or None


def pull(db, token: str, conn: GoogleConnection, user: User) -> list[str]:
    """Apply what the person changed in the sheet since we last wrote it. Returns problems to report."""
    from ..tasks.service import DuplicateTask, TaskService, ToolError
    from ..api.errors import ApiError

    _ensure_notes_tab(token, conn.spreadsheet_id)
    data = _call(token, "GET", f"{SHEETS}/{conn.spreadsheet_id}/values:batchGet",
                 params=[("ranges", "Tasks!A1:K2000"), ("ranges", "Notes!A2:A200"),
                         ("valueRenderOption", "UNFORMATTED_VALUE"), ("dateTimeRenderOption", "SERIAL_NUMBER")])
    ranges = data.get("valueRanges", [{}, {}])
    rows = ranges[0].get("values", []) if ranges else []
    notes = [_text(r[0]) for r in (ranges[1].get("values", []) if len(ranges) > 1 else []) if r and _text(r[0])]
    conn.notes = "\n".join(f"- {n}" for n in notes)[:3000] or None

    snapshot = conn.tasks_snapshot or {}
    svc = TaskService(db, user, actor="user")
    problems: list[str] = []
    for row in rows[1:]:
        row = list(row) + [""] * (len(TASK_HEADER) - len(row))
        ref = _text(row[0]).upper()
        try:
            if ref and ref in snapshot:
                before = snapshot[ref]
                changes = {}
                for col, field in EDITABLE.items():
                    if _text(row[col]) != _text(before[col] if col < len(before) else ""):
                        changes[field] = _parse(field, row[col])
                if changes:
                    svc.update_task(svc.task(ref), changes, reason="Edited in Google Sheet")
            elif not ref and _text(row[1]):
                fields = {f: _parse(f, row[c]) for c, f in EDITABLE.items() if _text(row[c])}
                svc.create_task(fields.pop("title"), force=True, reason="Added in Google Sheet",
                                **{k: v for k, v in fields.items() if k in ("status", "priority", "deadline",
                                                                            "estimate_minutes", "next_action")})
        except (ValueError, ToolError, DuplicateTask, ApiError, LookupError) as exc:
            label = ref or _text(row[1])[:40]
            problems.append(f"{label}: {getattr(exc, 'message', None) or exc}")
    db.flush()
    return problems


# ---------------------------------------------------------------- sync
def sync_user(user_id: str, read_back: bool = True) -> dict:
    """Bring the user's sheet up to date. Returns the connection status. Never raises."""
    db = SessionLocal()
    try:
        conn = db.get(GoogleConnection, user_id)
        user = db.get(User, user_id)
        if conn is None or user is None:
            return {"connected": False}
        try:
            token = access_token(conn)
            if not conn.spreadsheet_id:
                conn.spreadsheet_id, conn.spreadsheet_url = create_sheet(token, "Exec Assistant")
                conn.log_cursor = None
            problems: list[str] = []
            try:
                if read_back and conn.tasks_snapshot is not None:
                    problems = pull(db, token, conn, user)
                _write(db, token, conn, user)
            except FileNotFoundError:  # the user deleted the sheet: make a fresh one
                conn.spreadsheet_id, conn.spreadsheet_url = create_sheet(token, "Exec Assistant")
                conn.log_cursor, conn.tasks_snapshot = None, None
                _write(db, token, conn, user)
            conn.last_synced_at = clock.utcnow()
            conn.last_error = ("Couldn't apply some sheet edits - " + "; ".join(problems))[:300] if problems else None
        except GoogleError as exc:
            conn.last_error = str(exc)[:300]
            log.warning("google sync failed: %s", exc)
        except httpx.HTTPError as exc:
            conn.last_error = "Couldn't reach Google; will retry."
            log.warning("google sync network error: %s", type(exc).__name__)
        db.commit()
        return status(conn)
    finally:
        db.close()


def _write(db, token: str, conn: GoogleConnection, user: User) -> None:
    sid = conn.spreadsheet_id
    _call(token, "POST", f"{SHEETS}/{sid}/values/{_rng('Tasks!A:Z')}:clear", json={})
    rows = task_rows(db, user)
    _call(token, "PUT", f"{SHEETS}/{sid}/values/{_rng('Tasks!A1')}", params={"valueInputOption": "RAW"},
          json={"values": rows})
    conn.tasks_snapshot = {r[0]: r for r in rows[1:]}
    rows, cursor = log_rows(db, user, conn.log_cursor)
    if rows:
        _call(token, "POST", f"{SHEETS}/{sid}/values/{_rng('Log!A1')}:append",
              params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"}, json={"values": rows})
        conn.log_cursor = cursor


def status(conn: GoogleConnection | None) -> dict:
    if conn is None:
        return {"connected": False, "available": configured()}
    return {"connected": True, "available": True, "email": conn.google_email, "sheet_url": conn.spreadsheet_url,
            "last_synced_at": conn.last_synced_at.isoformat() if conn.last_synced_at else None,
            "error": conn.last_error}


# ---------------------------------------------------------------- scheduling
RUN_INLINE = False  # tests
_running: set[str] = set()
_again: set[str] = set()
_lock = threading.Lock()


def schedule(user_id: str) -> None:
    """Sync soon, at most one sync per user at a time (a change during a sync triggers one more)."""
    if RUN_INLINE:
        if _connected(user_id):
            sync_user(user_id)
        return
    with _lock:
        if user_id in _running:
            _again.add(user_id)
            return
        _running.add(user_id)
    threading.Thread(target=_loop, args=(user_id,), daemon=True).start()


def _connected(user_id: str) -> bool:
    db = SessionLocal()
    try:
        return db.get(GoogleConnection, user_id) is not None
    finally:
        db.close()


def _loop(user_id: str) -> None:
    try:
        while True:
            if _connected(user_id):
                time.sleep(1.5)  # let a burst of changes settle
                sync_user(user_id)
            with _lock:
                if user_id in _again:
                    _again.discard(user_id)
                    continue
                _running.discard(user_id)
                return
    except Exception:  # never let a background sync crash the server
        log.exception("google sync loop failed")
        with _lock:
            _running.discard(user_id)
            _again.discard(user_id)


_last_refresh: dict[str, float] = {}
REFRESH_EVERY = 120  # seconds


def refresh(user_id: str) -> None:
    """Before the assistant reads tasks: pick up edits made in the sheet (at most every 2 minutes)."""
    key = str(user_id)
    if time.monotonic() - _last_refresh.get(key, -1e9) < REFRESH_EVERY or not _connected(key):
        return
    _last_refresh[key] = time.monotonic()
    sync_user(key)


def connect(db, user: User, code: str) -> GoogleConnection:
    data = exchange_code(code)
    conn = db.get(GoogleConnection, user.id)
    if conn is None:
        conn = GoogleConnection(user_id=user.id, refresh_token_enc=encrypt(data["refresh_token"]))
        db.add(conn)
    else:
        conn.refresh_token_enc = encrypt(data["refresh_token"])
        conn.last_error = None
    conn.google_email = data["email"]
    if data.get("access_token"):
        _tokens[str(user.id)] = (data["access_token"], time.monotonic() + data["expires_in"])
    db.commit()
    return conn


def sheet_stale(conn: GoogleConnection) -> bool:
    return conn.last_synced_at is None or clock.utcnow() - conn.last_synced_at > timedelta(hours=1)
