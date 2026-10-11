# Deploying the backend

Any managed platform with HTTPS and PostgreSQL works (Cloud Run + Cloud SQL, Render, Fly.io, AWS App Runner + RDS...).
The steps below use Google Cloud because Play RTDN is delivered through Pub/Sub.

1. **Database**: managed PostgreSQL 16 with encryption at rest and automated backups. Create an app user with
   privileges on its own database only (least privilege). Separate the migration user if your platform allows.
2. **Secrets** (Secret Manager / platform secrets, never in the image): `JWT_SECRET`, `ACCOUNT_ID_HMAC_KEY`,
   `TOKEN_ENCRYPTION_KEY`, `OPENAI_API_KEY`, the Play service-account JSON.
3. **Release step**: `alembic upgrade head` (run the image with that command) before rolling out new containers.
4. **Service**: run the container with `APP_ENV=prod`, `BILLING_MODE=google`. The app refuses to start in prod if
   secrets are missing or left at dev defaults. Put it behind HTTPS only.
5. **Jobs**: either `ENABLE_SCHEDULER=true` on exactly one instance, or a Cloud Scheduler job every 30 minutes that
   runs `python -m app.jobs.scheduler once` (re-verifies subscriptions near expiry, retries acknowledgements).
6. **Scaling note**: the rate limiter is in-process. With more than one instance, move it to Redis
   (same `check(key, limit)` interface in `app/security/ratelimit.py`).
7. **Observability**: logs are JSON on stdout with request IDs; tokens and passwords are redacted. Ship them to your
   log store and add an error tracker (e.g. Sentry) via an ASGI middleware. `/health` (liveness) and `/health/ready` (DB).

## Google Play wiring

1. Play Console → Setup → API access: link a Google Cloud project, create a **service account**, grant it
   *View financial data* and *Manage orders and subscriptions* for this app. Download its JSON key →
   `PLAY_SERVICE_ACCOUNT_FILE`.
2. Monetize → Subscriptions: create product `pro_subscription` with base plans `monthly` and `annual`
   (IDs must match `backend/app/plans.default.json`). Optional: add a free-trial offer.
3. Monetization setup → Real-time developer notifications: create a Pub/Sub topic, grant
   `google-play-developer-notifications@system.gserviceaccount.com` publish rights, and set the topic in Play Console.
4. Create a **push** subscription to `https://<api>/billing/google/rtdn` with OIDC authentication (service account
   `RTDN_SERVICE_ACCOUNT_EMAIL`, audience `RTDN_AUDIENCE`). Use "Send test notification" in Play Console to check.
5. Add license testers (Play Console → Settings → License testing) to test purchases without being charged.
