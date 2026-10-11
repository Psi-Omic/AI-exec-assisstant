"""Test-only launcher for android/data LiveBackendTest: real API over HTTP + mock OpenAI + seedable fake Play.

Usage: createdb assistant_it; python tests/live_server.py; then in android/: LIVE_API_URL=http://127.0.0.1:8765 gradle :data:test
Never deploy this: it adds a /__test route."""
import json, os, sys, threading, http.server, subprocess
from datetime import datetime, timedelta, timezone
os.environ.update(DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:5432/assistant_it", APP_ENV="dev",
                  BILLING_MODE="fake", OPENAI_API_KEY="sk-test", OPENAI_BASE_URL="http://127.0.0.1:18777/v1")
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True, capture_output=True)

class MockOpenAI(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.headers["Authorization"] == "Bearer sk-test"
        msgs = body["messages"]
        if msgs[-1]["role"] == "user":
            msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {
                "name": "create_task", "arguments": json.dumps({"title": "Finish the CDA review", "deadline": "2026-10-02",
                                                                "estimate_minutes": 120})}}]}
        else:
            res = json.loads(msgs[-1]["content"])
            msg = {"role": "assistant", "content": f"Added {res['result']['task']['ref']}, due Friday."}
        out = json.dumps({"choices": [{"message": msg}], "model": body["model"],
                          "usage": {"prompt_tokens": 900, "completion_tokens": 25}}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

threading.Thread(target=http.server.HTTPServer(("127.0.0.1", 18777), MockOpenAI).serve_forever, daemon=True).start()

from app.main import app
from app.billing import play
from app.security.crypto import obfuscated_account_id
fake = play.FakePlayClient()
play.set_play_client(fake)

@app.post("/__test/seed_purchase")  # exists only in this launcher
def seed(body: dict):
    exp = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat().replace("+00:00", "Z")
    fake.put(body["token"], {"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE", "acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING",
        "externalAccountIdentifiers": {"obfuscatedExternalAccountId": body["account_id"]}, "startTime": exp,
        "lineItems": [{"productId": "pro_subscription", "expiryTime": exp, "autoRenewingPlan": {"autoRenewEnabled": True},
                       "offerDetails": {"basePlanId": "annual"}}]})
    return {"ok": True}

import uvicorn
uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
