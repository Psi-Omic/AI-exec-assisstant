# Implementation plan and decisions

This follows the build sequence in spec section 28. Where the spec leaves a detail open, the
decision and the reason are recorded here.

## Vertical slice order

1. Backend skeleton, PostgreSQL schema (SQLAlchemy 2 + Alembic).
2. Authentication (email + password, access/refresh tokens).
3. Deterministic project / task / subtask APIs with per-user authorization, idempotency and audit.
4. AI tool layer + orchestrator (OpenAI behind the backend only).
5. Daily planning (deterministic planner) and morning / evening workflows.
6. Notification scheduling (server decides, device delivers).
7. Calendar adapter + first provider (device calendar synced to the backend).
8. Subscription tables + entitlement engine + configurable plans and limits.
9. Google Play Billing client (Android) and purchase verification / sync / RTDN (backend).
10. Paywall, restore purchases, manage-subscription deep link.
11. Server-side premium gates + tests for billing, authorization and gating.
12. Privacy: data export, account deletion, privacy policy and Data Safety drafts.
13. Release build configuration and Play Console checklist.

## Key decisions

| Topic | Decision | Why |
|---|---|---|
| Auth | Email + password (Argon2id). 15-min JWT access tokens (HS256) and opaque refresh tokens that are stored hashed, rotate on every use and revoke the whole family if an old one is reused. | Standard, no third-party dependency. Google Sign-In can be added as another `/auth/*` route. |
| IDs | UUID primary keys in the API. Tasks, projects and meetings also get a per-user short reference (`T-12`, `P-3`, `M-7`) used in chat. | UUIDs are non-enumerable; short refs keep AI conversations readable. |
| Calendar | First provider = the phone's calendar (CalendarContract). The app uploads the next 14 days to `POST /calendar/sync`, and the backend's `DeviceSyncedCalendarProvider` implements the `CalendarProvider` interface. | No OAuth verification needed for launch. It works with Google, Outlook and Samsung calendars already on the phone, and Google/Microsoft server-side providers can be added behind the same interface. |
| Notifications | The backend computes due notifications (morning, evening, meeting, deadline, overdue, reminders) with dedup keys and quiet hours. The app pulls `GET /notifications/pending` with WorkManager (periodic, plus a one-shot at the server-provided `next_check_at`) and posts local notifications. | Works without Firebase. FCM push can later replace polling without changing the server logic. |
| Entitlement | The `subscriptions` table is the source for an entitlement computed on every request. Nothing like a `paid=true` flag exists. | Spec section 30. |
| Play verification | `purchases.subscriptionsv2.get` gives the state; the backend acknowledges via `purchases.subscriptions.acknowledge`; RTDN via Pub/Sub push (OIDC-verified); `obfuscatedAccountId` = HMAC(user id) binds a purchase to one account. | Current Play Developer API. `subscriptions.get` (v1) is deprecated. |
| Offline / Play outage | Stored expiry is trusted. If Play can't be reached after expiry, Pro stays active for a bounded `ENTITLEMENT_STALE_GRACE_HOURS` (default 24), then drops to Free. | Spec section 21. |
| Plans and limits | JSON config (`backend/app/plans.default.json`, overridable with `PLAN_CONFIG_PATH`). Nothing is hard-coded in the client. Prices always come from Play. | Spec section 4. |
| AI cost | Per-feature model routing (small model for Free and simple chat, larger model for Pro routines), daily and monthly quotas, a per-minute rate limit, token and cost tracking per request, and a rolling conversation summary instead of full history. | Spec section 15. |
| Meeting brief | Deterministic retrieval and citation of stored records. No LLM text in the brief, so nothing can be fabricated. | Spec sections 3.5 and 14. |
| Android | Kotlin + Jetpack Compose + MVVM. `domain` and `data` are pure Kotlin/JVM modules (tested against the live backend). `core` and `feature-*` are Android library modules. | Spec section 7 layout. JVM modules can be unit-tested without an emulator. |
| Android toolchain | AGP 8.13 (classic DSL), Kotlin 2.2, compileSdk/targetSdk 36, minSdk 26, Play Billing 9.1.0. | Play requires targetSdk 36 since Aug 31 2026, and Billing v8+ is mandatory. The AGP 8.13 DSL is stable and well documented; moving to AGP 9 is mechanical. |
| Token storage | Android Keystore AES-GCM key encrypting tokens in private SharedPreferences. | `androidx.security-crypto` is deprecated. |
| HTTP on Android | Small `HttpURLConnection` client + a built-in JSON codec in `data`. | Keeps the JVM modules dependency-free and testable here. |

## Explicitly deferred (spec section 27)

WhatsApp, voice, email ingestion, full document RAG, autonomous agents, teams, desktop and iOS.
Documents are metadata (title, link, tags, project) that meeting briefs can cite.
