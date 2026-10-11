#!/bin/sh
# Container entrypoint. Hosting platforms set $PORT; MIGRATE_ON_START=true applies database migrations first
# (fine for a single instance; with several instances run `alembic upgrade head` as a release step instead).
set -e
if [ "$MIGRATE_ON_START" = "true" ]; then
  alembic upgrade head
fi
# --no-access-log: our JSON request log omits IPs and query strings; uvicorn's access log would include them
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*' --no-access-log
