"""FastAPI application factory."""
from __future__ import annotations

import json
import logging
import re
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .api import account, ai, auth, billing, calendar, google, notifications, public, tasks
from .config import get_settings
from .database.session import SessionLocal
from .services.audit import request_id_var

REDACT = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+|(\"?(password|refresh_token|purchase_token|access_token)\"?\s*[:=]\s*)\"?[^\",\s]+")


class JsonFormatter(logging.Formatter):
    """Structured logs; secrets and tokens are redacted defensively."""

    def format(self, record: logging.LogRecord) -> str:
        msg = REDACT.sub(lambda m: (m.group(1) or m.group(2)) + "[REDACTED]", record.getMessage())
        out = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name, "msg": msg,
               "request_id": request_id_var.get()}
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)[-2000:]
        return json.dumps(out)


def configure_logging() -> None:
    h = logging.StreamHandler()
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)


class MethodOverride:
    """POST + X-HTTP-Method-Override: PATCH|DELETE (HttpURLConnection on Android cannot send PATCH, nor DELETE bodies)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST":
            for k, v in scope.get("headers", []):
                if k == b"x-http-method-override" and v.decode().upper() in ("PATCH", "DELETE"):
                    scope = dict(scope, method=v.decode().upper())
                    break
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    s = get_settings()
    if s.is_hosted:
        problems = s.validate_for_prod()
        if problems:
            raise RuntimeError(f"Refusing to start with APP_ENV={s.env}: " + "; ".join(problems))
    app = FastAPI(title="AI Executive Assistant API", version="1.0.0",
                  docs_url=None if s.is_hosted else "/docs", redoc_url=None)
    app.add_middleware(MethodOverride)
    log = logging.getLogger("app.http")

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        token = request_id_var.set(rid[:40])
        t0 = time.monotonic()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Cache-Control"] = "no-store"
            # path only, never query strings (they can contain tokens)
            log.info("%s %s -> %s in %dms", request.method, request.url.path, response.status_code,
                     int((time.monotonic() - t0) * 1000))
            # Something changed for a signed-in user: bring their Google Sheet log up to date in the background.
            uid = getattr(request.state, "user_id", None)
            if uid and request.method != "GET" and response.status_code < 400 \
                    and not request.url.path.startswith(("/google", "/auth", "/notifications")):
                from .google import sheets
                sheets.schedule(uid)
            return response
        finally:
            request_id_var.reset(token)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        details = [{"loc": [str(x) for x in e["loc"]], "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": {"code": "invalid_request", "message": "Invalid request.", "errors": details}},
                            status_code=422)

    @app.exception_handler(IntegrityError)
    async def integrity_error(request: Request, exc: IntegrityError):
        return JSONResponse({"detail": {"code": "conflict", "message": "The request conflicts with existing data."}},
                            status_code=409)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        logging.getLogger("app").exception("unhandled error")
        return JSONResponse({"detail": {"code": "server_error", "message": "Something went wrong. Please try again.",
                                        "request_id": request_id_var.get()}}, status_code=500)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready():
        db = SessionLocal()
        try:
            db.execute(text("select 1"))
            return {"status": "ready"}
        finally:
            db.close()

    for r in (auth.router, account.router, tasks.router, calendar.router, ai.router, billing.router, notifications.router,
              google.router, public.router):
        app.include_router(r)

    if s.enable_scheduler:
        from .jobs.scheduler import start_background

        @app.on_event("startup")
        def _start_jobs():
            app.state.scheduler = start_background()

    return app


configure_logging()
app = create_app()
