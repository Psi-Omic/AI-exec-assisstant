# Data map and Google Play Data Safety answers

This is derived from the code. Keep it in sync with `backend/app/models/entities.py` and the Android permissions.

## Storage locations

| Table / store | Contents | Deleted by `DELETE /me` |
|---|---|---|
| users | email, Argon2id password hash, name, timezone, preferences, HMAC account id | yes |
| refresh_tokens | SHA-256 of refresh tokens, device model, expiry | yes (cascade) |
| projects, tasks, subtasks, daily_logs, time_blocks | user task data | yes |
| calendar_events | device calendar copy (14-day window, description ≤2,000 chars) | yes |
| meetings, documents | meeting metadata/notes/briefs, document links | yes |
| chat_messages, conversation_state | assistant conversation + rolling summary (Pro memory) | yes |
| subscriptions | product/plan/state/expiry, order id, **encrypted** purchase token, token hash | yes |
| billing_events | verification/RTDN outcomes with token hash (no raw token) | user link set to NULL (kept for billing reconciliation) |
| usage_counters, ai_requests | counts, tokens, cost, latency, no content | yes |
| audit_events | action, entity, changed fields before/after; reports of AI replies (reason + reported text) | yes |
| analytics_events | event name + small non-content properties | yes (one anonymous `account_deleted` row is written) |
| idempotency_keys | stored API responses for 7 days | yes |
| Device: SharedPreferences "session" | access/refresh token encrypted with an Android Keystore AES-GCM key | cleared on sign-out/deletion; excluded from backup |

Server logs record method, path, status, latency and request id. They never record query strings, bodies, tokens or IP addresses.

## Play Console → Data safety (suggested answers; verify before submitting)

- **Does your app collect or share any of the required user data types?** Yes.
- **Is all user data encrypted in transit?** Yes (HTTPS only; cleartext is allowed in debug builds only).
- **Can users request deletion?** Yes: in the app (Settings → Delete account) and on the web at `<PUBLIC_BASE_URL>/delete-account`.

| Category → type | Collected | Shared* | Optional? | Purposes |
|---|---|---|---|---|
| Personal info → Email address | Yes | No | Required | Account management, App functionality |
| Personal info → Name | Yes | No | Optional | App functionality |
| Personal info → User IDs | Yes (account id) | No | Required | Account management |
| Financial info → Purchase history | Yes | No | Optional (Pro only) | App functionality, Account management |
| Calendar → Calendar events | Yes | No | Optional (permission) | App functionality |
| Messages → Other in-app messages (assistant chat) | Yes | No | Optional | App functionality |
| App activity → Other user-generated content (tasks, notes) | Yes | No | Required | App functionality |
| App activity → App interactions (analytics events) | Yes | No | Required | Analytics |
| App info and performance → Diagnostics | Only if you add a crash reporter | - | - | - |

\*Transfers to service providers that process data on your behalf (hosting, OpenAI, Google Play) do not count as
"sharing" under Play's definitions. Re-check this against current Play policy and your AI provider's contract terms.
