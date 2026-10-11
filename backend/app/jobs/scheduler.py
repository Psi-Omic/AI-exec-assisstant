"""Background jobs: subscription re-sync (acknowledgement retries, expiry transitions) and housekeeping.

Run in-process with ENABLE_SCHEDULER=true on exactly ONE instance, or call `python -m app.jobs.scheduler once`
from a managed cron (Cloud Scheduler, etc.).
"""
from __future__ import annotations

import logging
import sys
from datetime import timedelta

from sqlalchemy import delete

from ..billing.service import resync_due
from ..database.session import SessionLocal
from ..models import IdempotencyRecord, RefreshToken
from ..services import clock

log = logging.getLogger("app.jobs")


def run_once() -> dict:
    db = SessionLocal()
    try:
        n = resync_due(db)
        cutoff = clock.utcnow() - timedelta(days=7)
        db.execute(delete(IdempotencyRecord).where(IdempotencyRecord.created_at < cutoff))
        db.execute(delete(RefreshToken).where(RefreshToken.expires_at < clock.utcnow() - timedelta(days=1)))
        db.commit()
        log.info("jobs: resynced %d subscriptions", n)
        return {"resynced": n}
    finally:
        db.close()


def start_background():
    from apscheduler.schedulers.background import BackgroundScheduler
    sched = BackgroundScheduler(timezone="UTC")
    sched.add_job(run_once, "interval", minutes=30, id="billing-resync", max_instances=1, coalesce=True)
    sched.start()
    return sched


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if len(sys.argv) > 1 and sys.argv[1] == "once":
        print(run_once())
