# Play Console launch checklist (spec section 22)

| # | Item | Where / notes | Status |
|---|---|---|---|
| 1 | Verified developer account | play.google.com/console. Organisation accounts need a D-U-N-S number | ☐ |
| 2 | Create app, package `app.execassist` | Must equal `applicationId` (app/build.gradle.kts) and `PLAY_PACKAGE_NAME` | ☐ |
| 3 | Upload key + Play App Signing | Generate an upload keystore, store it as CI secrets (`RELEASE_KEYSTORE_*`). Never commit it | ☐ |
| 4 | Signed App Bundle | CI job `android` → artifact `app-release.aab` (signed when secrets exist) | ☐ |
| 5 | Target API level | targetSdk 36 (required for new apps and updates since 31 Aug 2026) | ✅ in build |
| 6 | Billing Library version | 9.1.0 (v8+ required) | ✅ in build |
| 7 | Store listing | Name, short/long description, icon 512×512, feature graphic 1024×500, ≥2 phone screenshots | ☐ |
| 8 | Subscription products | `pro_subscription` with base plans `monthly`, `annual`. Optional free-trial offer. Set prices per country | ☐ |
| 9 | Service account + RTDN | See `infra/deployment/README.md` → "Google Play wiring". Send a test notification | ☐ |
| 10 | Privacy policy URL | Publish `docs/privacy/PRIVACY_POLICY_DRAFT.md` after legal review. Set `PRIVACY_URL` (app) and `paywall.privacy_url` (backend) | ☐ |
| 11 | Account deletion | In-app: Settings → Delete account. Play also needs a **web** URL where users can request deletion | ☐ |
| 12 | Data safety form | Answers drafted in `docs/privacy/DATA_MAP.md` | ☐ |
| 13 | Content rating, target audience, ads declaration (no ads), news/health declarations (no) | App content section | ☐ |
| 14 | Permissions declarations | READ_CALENDAR (core feature: planning around meetings). POST_NOTIFICATIONS | ☐ |
| 15 | Backend production config | `APP_ENV=prod` starts only with real secrets, `BILLING_MODE=google`, RTDN auth | ☐ |
| 16 | Internal testing track | Add testers + license testers. Test the purchase matrix below | ☐ |
| 17 | Closed testing | Personal developer accounts created after Nov 2023 need a closed test with ≥12 testers for 14 days before production | ☐ |
| 18 | Pre-launch report | Fix crashes, ANRs, accessibility warnings | ☐ |
| 19 | Production release | Staged rollout (e.g. 10% → 50% → 100%) | ☐ |
| 20 | Monitoring | Android vitals (crashes/ANRs), subscription dashboard, backend logs, `ai_requests` cost per user | ☐ |

## Purchase test matrix (license testers, internal track)

Test subscriptions renew quickly (e.g. monthly = 5 minutes), which is handy for renewal and expiry tests.

- [ ] Buy monthly → Pro unlocks after server verification. Play shows it acknowledged (no auto-refund after 3 days)
- [ ] Cancel the purchase in the Play dialog → nothing granted
- [ ] Slow test card (pending) → "payment pending", no Pro, then Pro once approved
- [ ] Let it renew → still Pro, expiry advances (RTDN RENEWED)
- [ ] Cancel in Play → stays Pro until expiry → then Free
- [ ] Declined test card on renewal → grace period ("payment issue" banner, still Pro) → account hold (Free)
- [ ] Restore on a second device with the same account → Pro
- [ ] Sign in with a *different* account on the same phone → Restore does **not** grant Pro
- [ ] Switch monthly → annual → old token becomes REPLACED, still one Pro
- [ ] Refund/revoke in Play Console → Pro removed (RTDN/voided)
- [ ] Airplane mode during purchase → Pro arrives via RTDN/sync once online; nothing is granted locally
