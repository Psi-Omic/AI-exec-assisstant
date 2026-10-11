# Architecture

```
Android app (Kotlin, Compose, MVVM)                         Backend (FastAPI)                     External
┌─────────────────────────────────────┐   HTTPS/JSON   ┌──────────────────────────────────┐
│ feature-* screens + ViewModels      │ ─────────────► │ api/ routers (auth on every call) │
│ core: theme, AppGraph, interfaces   │  Bearer JWT    │   │                                │
│ domain: models, repos, use cases    │  (+refresh)    │   ├─ tasks/     TaskService        │
│ data: ApiClient, repositories       │                │   ├─ planning/  planner, workflows │
│ app: DI, Keystore tokens, WorkMgr,  │                │   ├─ meetings/  context engine     │
│      notifications                  │                │   ├─ calendar/  CalendarProvider   │
│ Play Billing Library 9.1 ───────────┼── token ──────►│   ├─ ai/        orchestrator+tools ├──► OpenAI API
│ CalendarContract (read-only) ───────┼── 14-day sync ►│   ├─ notifications/ engine         │
└─────────────────────────────────────┘                │   ├─ billing/   Play adapter, RTDN ├◄─► Play Developer API
         ▲  pending notifications (poll)               │   └─ services/  entitlements,      │◄── Pub/Sub push (RTDN)
         └─────────────────────────────────────────────│                 usage, plans, audit│
                                                       └──────────────┬───────────────────┘
                                                                      ▼
                                                                 PostgreSQL
```

## Authorities

- **Google Play**: billing authority. Purchase state always comes from `purchases.subscriptionsv2.get`.
- **Backend**: authorization authority. Entitlement is computed per request from verified `subscriptions` rows
  (`services/entitlements.py`), and every premium endpoint and tool checks it server-side.
- **App**: user interface. It shows purchase state but never grants anything itself.

## Entitlement state machine (spec section 20)

```
purchase → PENDING ──(payment completes)──► verify → ACTIVE ──renewal──► ACTIVE
                                               │  │
                                               │  └─ payment problem → GRACE_PERIOD (Pro) → ON_HOLD (Free) → RECOVERED → ACTIVE
                                               ├─ user cancels → CANCELED (Pro until expiry_at) → EXPIRED (Free)
                                               ├─ upgrade/downgrade (linkedPurchaseToken) → old row REPLACED
                                               └─ refund/chargeback (voided) → REVOKED (Free)
```

Play unreachable after `expiry_at`: Pro continues for at most `ENTITLEMENT_STALE_GRACE_HOURS` (24 h by default),
then drops to Free until a sync succeeds. A failed verification never grants Pro.

## AI request path

1. `POST /ai/chat`: auth → rate limit (per minute) → quota reservation (daily and monthly, reset at the user's local
   midnight) → model chosen by tier and purpose (`plans.default.json`).
2. The system prompt carries the rules, today's date plus a 14-day calendar, working hours, active projects, the
   workflow phase and (Pro) a rolling summary. Only the last N messages are sent.
3. The model may request tools. Each request is validated (Pydantic, unknown fields rejected), scoped to the user,
   entitlement-checked and run in a SAVEPOINT. Business rules (duplicates, deadline confirmation, no silent overwrite)
   live in services, not in the prompt.
4. Every model call is recorded in `ai_requests` (model, tokens, cost, latency; no content).

## Notifications

The server decides (`notifications/engine.py`): morning and evening prompts, meeting reminders (with a brief for Pro),
deadline and overdue reminders, and one-off reminders. It respects quiet hours and workdays, returns each notification
once (dedup keys), and never repeats if you don't respond. The app polls every 15 minutes, plus a one-shot job at the
server's `next_check_at`, and posts local notifications. Morning and evening notifications (Pro) accept an inline reply
that goes to the assistant. FCM push can replace polling later without changing the server logic.

## Why these Android modules

`domain` and `data` are pure Kotlin/JVM modules. They are unit-tested and integration-tested against a running backend
without an emulator (`data/src/test/.../LiveBackendTest.kt`). `core` holds the Compose theme, shared components and the
`AppGraph` interface (manual DI). Each `feature-*` module owns its screens and ViewModels. `app` wires the concrete
implementations: Keystore token store, WorkManager, the Billing manager and the device calendar reader.
