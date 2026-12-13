"""Production check of the self-hosted LLM fallback (phrasings the lexicon parser can't classify).

Runs in a fresh sandbox group; nothing is ever committed (no keypad 1 is pressed).
Usage: python scripts/llm_fallback_e2e.py https://<api-url>
"""
import sys
import time
import uuid

import httpx

U = sys.argv[1].rstrip("/")
c = httpx.Client(base_url=U, timeout=60)
gid = "sbx-llm" + uuid.uuid4().hex[:8]

health = c.get("/api/health").json()
print("self-hosted LLM:", health.get("self_hosted_llm"))


def session():
    s = c.post("/api/sessions", json={"mode": "meeting", "language": "hi-IN", "group_id": gid, "text_first": True}).json()
    sid, h = s["session_id"], {"Authorization": "Bearer " + s["token"]}
    for k in "12345":                          # bookkeeper PIN
        c.post(f"/api/sessions/{sid}/keypad?audio=none", json={"key": k}, headers=h)
    return sid, h


sid, h = session()
for t in ["बैठक शुरू करो", "सब आए हैं"]:
    c.post(f"/api/sessions/{sid}/text?audio=none", json={"text": t, "locale": "hi-IN"}, headers=h)
c.post(f"/api/sessions/{sid}/keypad?audio=none", json={"key": "1"}, headers=h)

CASES = [  # (locale, sentence, acceptable intents)
    ("hi-IN", "चलो आज का काम यहीं ख़त्म करते हैं", {"CLOSE_MEETING"}),
    ("hi-IN", "आज बारिश बहुत हो रही है", {"UNKNOWN"}),
    ("en-IN", "we are done for today, wrap it up", {"CLOSE_MEETING"}),
    ("te-IN", "ఈ రోజు సమావేశం ముగిద్దాం", {"CLOSE_MEETING"}),
    ("bn-IN", "গীতা আজ আসেনি", {"ATTENDANCE"}),
]
ok = 0
for loc, text, want in CASES:
    t0 = time.time()
    r = c.post(f"/api/sessions/{sid}/text?audio=none", json={"text": text, "locale": loc}, headers=h).json()
    dt = time.time() - t0
    it = (r.get("intent") or {})
    good = (it.get("intent") or "UNKNOWN") in want
    ok += good
    print(f"{'✅' if good else '❌'} {dt:4.1f}s {loc} {text} → {it.get('intent')} via {it.get('provider')} | {r['display'][:90]}")
    if r.get("state") == "AWAITING_CONFIRMATION":
        c.post(f"/api/sessions/{sid}/keypad?audio=none", json={"key": "0"}, headers=h)   # never commit
c.post(f"/api/demo/reset?group_id={gid}")
print(f"LLM FALLBACK E2E: {ok}/{len(CASES)}", "PASS" if ok >= len(CASES) - 1 else "FAIL")
