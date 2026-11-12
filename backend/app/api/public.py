"""Public web pages Google Play requires: privacy policy, terms, and a web form to delete an account.

Served by the backend so they share its address (PUBLIC_BASE_URL). Operator details come from OPERATOR_NAME and
CONTACT_EMAIL. Keep the policy in step with docs/privacy/DATA_MAP.md whenever data handling changes.
"""
from __future__ import annotations

import html
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select

from ..auth.deps import client_ip
from ..config import get_settings
from ..database.session import SessionLocal
from ..models import User
from ..security.crypto import verify_password
from ..security.ratelimit import limiter
from .errors import ApiError

router = APIRouter(include_in_schema=False)

APP_NAME = "Exec Assistant"
LAST_UPDATED = "2 November 2026"

_CSS = """
:root{--bg:#fff;--fg:#1b1b1f;--muted:#5d5e66;--line:#e2e2e8;--accent:#3d5afe;--err:#b3261e;--ok:#1b6e3a}
@media (prefers-color-scheme:dark){:root{--bg:#121214;--fg:#e6e6ea;--muted:#a3a4ad;--line:#2c2c31;--accent:#8c9eff;--err:#f2b8b5;--ok:#8fd6a5}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:760px;margin:0 auto;padding:32px 16px 64px}h1{font-size:1.8rem;line-height:1.25;margin:0 0 4px}
h2{font-size:1.15rem;margin:28px 0 8px}p,li{color:var(--fg)}.muted{color:var(--muted)}a{color:var(--accent)}
table{border-collapse:collapse;width:100%;font-size:.95rem}td,th{border-bottom:1px solid var(--line);padding:8px 6px;text-align:left;vertical-align:top}
form{display:grid;gap:12px;max-width:420px;margin-top:16px}input[type=email],input[type=password]{width:100%;padding:10px;border:1px solid var(--line);
border-radius:8px;background:var(--bg);color:var(--fg);font:inherit}button{padding:11px;border:0;border-radius:8px;background:var(--err);color:#fff;
font:inherit;font-weight:600;cursor:pointer}.err{color:var(--err)}.ok{color:var(--ok)}nav{margin-bottom:24px}nav a{margin-right:16px}
"""


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    doc = (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
           f"content='width=device-width,initial-scale=1'><title>{html.escape(title)} · {APP_NAME}</title>"
           f"<style>{_CSS}</style></head><body><main><nav><a href='/'>{APP_NAME}</a><a href='/privacy'>Privacy</a>"
           f"<a href='/terms'>Terms</a><a href='/delete-account'>Delete account</a></nav>{body}</main></body></html>")
    return HTMLResponse(doc, status_code=status, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                                                         "Referrer-Policy": "no-referrer"})


def _operator() -> tuple[str, str]:
    s = get_settings()
    name = html.escape(s.operator_name or "the developer of " + APP_NAME)
    email = html.escape(s.contact_email)
    contact = f"<a href='mailto:{email}'>{email}</a>" if email else "the contact address on our Google Play listing"
    return name, contact


@router.get("/", response_class=HTMLResponse)
def home():
    return _page(APP_NAME, f"""<h1>{APP_NAME}</h1><p>An AI assistant for Android that plans your day around your
calendar, keeps deadlines honest and prepares you for meetings.</p>
<p class='muted'>Get it on Google Play. Questions: see the <a href='/privacy'>privacy policy</a> for contact details.</p>""")


@router.get("/privacy", response_class=HTMLResponse)
def privacy():
    name, contact = _operator()
    return _page("Privacy policy", f"""<h1>Privacy policy</h1><p class='muted'>Last updated {LAST_UPDATED}</p>
<p>{APP_NAME} (the "app") is operated by {name}. This policy explains what the app and its server collect, why, who
processes it, and how you can download or delete it. Contact: {contact}.</p>

<h2>What we collect and why</h2>
<table><tr><th>Data</th><th>Why</th></tr>
<tr><td>Email address, optional display name, and your password (stored only as a one-way Argon2id hash)</td><td>Your account and sign-in</td></tr>
<tr><td>Time zone, routine times, working hours and notification settings</td><td>Scheduling your plan, check-ins and quiet hours</td></tr>
<tr><td>Projects, tasks, subtasks, deadlines, estimates, progress, notes and daily reviews</td><td>Task management and planning</td></tr>
<tr><td>Calendar events for the next 14 days (title, time, location, attendee email addresses, the first 2,000 characters of the description), <b>only if you allow calendar access</b></td><td>Planning around meetings and preparing meeting briefs. The app only reads your calendar; it never changes it</td></tr>
<tr><td>Meeting notes and document links you add</td><td>Meeting briefs</td></tr>
<tr><td>Messages you send to the assistant and its replies</td><td>Providing the assistant; Pro users also get short summaries as assistant "memory"</td></tr>
<tr><td>What you say in voice mode, <b>as text only</b>. Your phone's speech service (for example Google's) turns your voice into text on your phone or its own servers; the app receives and sends only that text, and never records, stores or uploads audio. Replies are read aloud by your phone's text-to-speech</td><td>Talking to the assistant hands-free</td></tr>
<tr><td>Subscription status, plan, expiry, Google Play order ID and purchase token (encrypted)</td><td>Verifying and maintaining a Pro subscription</td></tr>
<tr><td>Usage counts (number of AI messages, token counts, approximate cost), with no message content</td><td>Plan limits and cost control</td></tr>
<tr><td>Security and audit records (for example "task updated") and content-free product events (for example "task created")</td><td>Security, troubleshooting and improving the app</td></tr>
<tr><td>Device model name for each signed-in session</td><td>Showing and securing your sessions</td></tr></table>
<p>We do not collect your location, contacts, advertising ID or device identifiers. We do not show ads and we do not sell
personal data. Server logs record the request path, status and timing only, never message content, passwords, tokens or
IP addresses.</p>

<h2>Who processes your data</h2>
<ul><li><b>Render</b> (application hosting) and <b>Neon</b> (database) store and run the service, currently in their
Singapore region. Data is encrypted in transit (HTTPS) and at rest by these providers.</li>
<li><b>OpenAI</b> processes what is needed to answer each assistant request: your message, relevant task, calendar and
meeting details the assistant looks up, and recent conversation. Requests are sent from our server under OpenAI's API
terms; see OpenAI's API data usage policies for how they handle this data.</li>
<li><b>Google Drive</b>, only if you connect Google Sheets in Settings: the app keeps a sheet in <b>your own</b>
Drive with your tasks and a log of your conversations and changes. It also reads that sheet back, so edits you
make to the Tasks tab and anything you write in its Notes tab are used by the assistant. It can only access files it created (the
"drive.file" permission), never the rest of your Drive. Disconnecting stops updates; the sheet stays yours.</li>
<li><b>Google Play</b> handles payments. We receive your subscription status from Google, never your card details.</li></ul>

<h2>Retention and deletion</h2>
<p>Your data is kept while your account exists. Deleting your account permanently removes your account and all associated
records from our database, including tasks, reviews, chats, calendar copies, subscription records and audit entries.
Copies in our database provider's short-term backups expire automatically. Content-free counts (for example "an account was
deleted") may be kept for statistics. Deleting your account does <b>not</b> cancel a Google Play subscription; cancel it
in Google Play &rsaquo; Payments &amp; subscriptions.</p>
<p>You can delete your account in the app (Settings &rsaquo; Delete account) or on the
<a href='/delete-account'>account deletion page</a>.</p>

<h2>Your choices</h2>
<ul><li><b>Download my data</b> in Settings gives you a machine-readable copy of everything above.</li>
<li>You can turn calendar or notification access off at any time in Android settings, and each notification type in the app.</li>
<li>You can ask us about, correct or delete your data by writing to {contact}.</li></ul>

<h2>Security</h2>
<p>We use HTTPS only, short-lived access tokens with rotating refresh tokens, and keep session tokens on your phone
encrypted with a key held in the Android Keystore. Purchase tokens are encrypted on the server and every account can only
reach its own data. No system is perfectly secure; we will notify you of a breach as required by law.</p>

<h2>Children</h2><p>The app is not intended for anyone under 18 and we do not knowingly collect their data.</p>

<h2>Changes</h2><p>We will update this page when our data handling changes and show the new date above.</p>""")


@router.get("/terms", response_class=HTMLResponse)
def terms():
    name, contact = _operator()
    return _page("Terms of use", f"""<h1>Terms of use</h1><p class='muted'>Last updated {LAST_UPDATED}</p>
<p>These terms apply to {APP_NAME}, operated by {name}. By using the app you agree to them.</p>
<h2>The service</h2><p>The app helps you plan and track your work. Its assistant uses AI, which can make mistakes: check
important dates, deadlines and meeting details yourself. The app is a productivity tool and does not give professional
(legal, medical, financial) advice.</p>
<h2>Your account</h2><p>Keep your password safe. You are responsible for what you store in your account. Do not use the
app to break the law, abuse the service, or try to access other people's data.</p>
<h2>Free and Pro plans</h2><p>The Free plan has usage limits shown in the app. Pro is a subscription sold through Google
Play. It <b>renews automatically</b> at the end of each billing period until you cancel. Cancel any time in Google Play
&rsaquo; Payments &amp; subscriptions; you keep Pro until the end of the period you paid for. Prices, free trials and
refunds are handled by Google Play under its terms. Fair-use limits apply to Pro and are shown in the app.</p>
<h2>Availability</h2><p>We aim to keep the service running but do not guarantee it will be uninterrupted or error-free,
and features may change. We may suspend accounts that abuse the service.</p>
<h2>Liability</h2><p>The app is provided "as is". To the extent the law allows, we are not liable for indirect or
consequential losses, such as missed deadlines or lost data. Nothing here limits rights you have under consumer law.</p>
<h2>Ending</h2><p>You can stop using the app and <a href='/delete-account'>delete your account</a> at any time.</p>
<h2>Contact</h2><p>{contact}</p>""")


_DELETE_FORM = """<h1>Delete your account</h1>
<p>This permanently deletes your {app} account and all its data: tasks, plans, reviews, assistant chats, calendar copies
and subscription records. It can't be undone.</p>
<p class='muted'>Deleting your account does not cancel a Google Play subscription. Cancel it first in Google Play
&rsaquo; Payments &amp; subscriptions. You can also delete your account in the app: Settings &rsaquo; Delete account.</p>
{message}
<form method='post' action='/delete-account'>
<label>Email<br><input type='email' name='email' required autocomplete='email' value='{email}'></label>
<label>Password<br><input type='password' name='password' required autocomplete='current-password'></label>
<label><input type='checkbox' name='confirm' value='yes' required> I understand this permanently deletes my account and data</label>
<button type='submit'>Delete my account</button></form>
<p class='muted'>Forgot your password? Email {contact} from your account's email address and we will delete it for you.</p>"""


@router.get("/delete-account", response_class=HTMLResponse)
def delete_account_page():
    _, contact = _operator()
    return _page("Delete account", _DELETE_FORM.format(app=APP_NAME, message="", email="", contact=contact))


@router.post("/delete-account", response_class=HTMLResponse)
async def delete_account_submit(request: Request):
    from .account import delete_user  # local import: account imports auth helpers that import this package

    _, contact = _operator()
    form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8", "replace")).items()}
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")

    def again(msg: str, status: int) -> HTMLResponse:
        return _page("Delete account", _DELETE_FORM.format(app=APP_NAME, message=f"<p class='err'>{msg}</p>",
                                                           email=html.escape(email), contact=contact), status)

    s = get_settings()
    try:
        limiter.check(f"auth:ip:{client_ip(request)}", s.auth_rate_per_minute)
        limiter.check(f"auth:email:{email}", s.auth_rate_per_minute)
    except (ApiError, HTTPException):
        return again("Too many attempts. Please wait a minute and try again.", 429)
    if form.get("confirm") != "yes":
        return again("Please tick the box to confirm.", 400)

    db = SessionLocal()
    try:
        user = db.scalar(select(User).where(func.lower(User.email) == email)) if email else None
        if user is None or not verify_password(password, user.password_hash):
            return again("Email or password is incorrect.", 401)
        active_sub = delete_user(db, user, "web deletion request")
    finally:
        db.close()
    note = ("<p>Your Google Play subscription is still active. Cancel it in Google Play &rsaquo; Payments &amp; "
            "subscriptions to stop future charges.</p>") if active_sub else ""
    return _page("Account deleted", f"<h1>Account deleted</h1><p class='ok'>Your account and its data have been "
                                    f"permanently deleted.</p>{note}")
