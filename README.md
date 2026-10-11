# AI Executive Assistant: Android app + subscription backend

An Android app that runs your day. It plans a realistic schedule around your calendar, checks in each morning and
evening, keeps deadlines honest, prepares grounded meeting briefs, and lets you manage everything in natural
language. There is a Free tier and a Pro subscription sold through Google Play, with purchases verified server-side.

This implements *AI Executive Assistant: Android Subscription Design Doc* (spec). Decisions the spec left open are
recorded in [`docs/architecture/IMPLEMENTATION_PLAN.md`](docs/architecture/IMPLEMENTATION_PLAN.md), and the design is
in [`docs/architecture/README.md`](docs/architecture/README.md).

```
android/   Kotlin + Jetpack Compose app (app, core, data, domain, feature-*)
backend/   FastAPI + PostgreSQL API (auth, tasks, planning, AI, billing, entitlements, notifications)
docs/      architecture, OpenAPI (docs/api/openapi.json), privacy policy + data map, Play launch checklist
infra/     docker-compose for local dev, deployment guide
.github/   CI: backend tests on PostgreSQL, Android unit tests, APK + AAB build
```

## Run the backend locally

```bash
cd infra/docker && OPENAI_API_KEY=sk-... docker compose up --build   # API on http://localhost:8000
```

Or without Docker (Python 3.11+, PostgreSQL 16):

```bash
cd backend
pip install -r requirements-dev.txt
cp .env.example .env            # set DATABASE_URL (+ OPENAI_API_KEY to use the assistant)
alembic upgrade head
uvicorn app.main:app --reload   # interactive API docs at /docs (disabled in prod)
python -m pytest -q             # needs an assistant_test database (see tests/conftest.py)
```

`BILLING_MODE=fake` (the default in dev) uses an in-memory Play stub, so everything except real purchases works
locally.

## Build the app

- **Android Studio**: open `android/`. If Studio asks, let it create the Gradle wrapper (Gradle 8.14.3), then run the
  `app` configuration. Debug builds call `http://10.0.2.2:8000`, which is the host machine as seen from the emulator.
- **CI**: push to GitHub. The `android` job builds `app-debug.apk` and `app-release.aab` as artifacts. Add the
  `RELEASE_KEYSTORE_*` secrets to sign the bundle, and set the `API_BASE_URL` variable to your deployed backend.
- Release builds read the backend URL from `-PapiBaseUrl=https://api.yourdomain.com`.

## Free vs Pro (configurable in `backend/app/plans.default.json`)

| | Free | Pro |
|---|---|---|
| Active tasks / projects | 30 / 3 | 2,000 / 200 |
| AI messages | 10/day, 150/month | 200/day, 4,000/month |
| Daily planning | Deterministic, up to 3 tasks | Up to 20 tasks + AI morning routine |
| Evening review | Structured form | + AI conversation |
| Calendar | Today | 14 days + conflict detection |
| Meeting briefs, weekly review, long-term memory, documents | - | ✓ |

Prices are never in code: the paywall shows Google Play's localized price, period and offer terms.

## What was verified in this build

- **Backend: 49 tests pass against real PostgreSQL 16.**
  - Auth: refresh-token rotation and reuse detection, expiry, rate limits.
  - Per-user isolation of every resource, idempotency, duplicate detection, plan limits, audit trail.
  - Planning: no overlap with meetings, interruption buffer, contiguous blocks.
  - Review and reschedule without touching deadlines, timezone handling.
  - Notifications: sent once, quiet hours respected.
  - AI flows (scripted model): natural-language task and subtask creation, confirmation for deadline changes, Pro
    morning/evening routines, quotas and reset, outage refund, idempotent chat.
  - Billing matrix: purchase, pending, invalid, other account, duplicate verification, cancel, renewal, expiry,
    grace and hold, restore on a second device, upgrade, Play outage with bounded grace, RTDN auth and dedup, voided
    purchase, client can't self-grant.
  - Privacy: export, deletion, log redaction.
- **Android `domain` + `data`: compiled and tested (9 tests),** including a full live run against the backend over
  HTTP. That run covers register → tasks/subtasks → calendar sync → plan/confirm → review/reschedule → AI chat
  (through the real HTTP OpenAI client, pointed at a mock) → free-tier gates → purchase → Pro → restore → token
  refresh → preferences → export → account deletion.
- **Android framework code** (Keystore token store, calendar reader) compiles against the API 36 `android.jar`.
- **Not compiled here:** the Compose UI, Play Billing and WorkManager code. Those libraries come from Google's Maven
  repository, which this build environment couldn't reach. They compile in CI or in Android Studio. The code was
  reviewed against the Billing 8/9 APIs, but expect a first-build fix or two, most likely a library version bump.

## Before going live

Work through [`docs/play-store/LAUNCH_CHECKLIST.md`](docs/play-store/LAUNCH_CHECKLIST.md):
- Play products and the RTDN wiring.
- Production secrets. `APP_ENV=prod` refuses to start without them.
- Legal review of the privacy policy, the Data Safety form, and a web page for deletion requests.
- Internal and closed testing with the purchase test matrix.
- Check the model names and prices in `plans.default.json` against your AI provider.
