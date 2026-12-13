"""Runs the complete competition demo (docs/DEMO_SCRIPT.md) against a deployment, every
line as synthesised AUDIO through Amazon Transcribe, then checks the resulting ledger.
Resets the demo group before and after so the live site is left clean.

Usage: python scripts/demo_e2e.py https://<host>
"""
import sys
import time

import httpx

BASE = sys.argv[1]
c = httpx.Client(base_url=BASE, timeout=90)
ok = True


def check(cond, label):
    global ok
    ok &= bool(cond)
    print(("  ✅ " if cond else "  ❌ ") + label, flush=True)


def call(mode, lang):
    s = c.post("/api/sessions", json={"mode": mode, "language": lang}).json()
    sid, h = s["session_id"], {"Authorization": f"Bearer {s['token']}"}
    if mode != "member":                       # bookkeeper calls are unlocked with the 5-digit PIN
        for k in "12345":
            t = c.post(f"/api/sessions/{sid}/keypad", json={"key": k}, headers=h).json()
        check(t.get("state") == "AUTHENTICATED", f"bookkeeper PIN accepted ({lang})")
    return sid, h


def say(sid, h, text, loc):
    pcm = c.post("/api/tts", json={"text": text, "locale": loc, "format": "pcm16k"}).content
    t0 = time.time()
    r = c.post(f"/api/sessions/{sid}/audio", content=pcm, headers=h).json()
    a, t = r.get("asr") or {}, r.get("turn") or {}
    print(f"🗣 [{loc}] {text}\n   heard[{a.get('locale')}]: {a.get('text')}\n   → {t.get('state')} "
          f"{(t.get('intent') or {}).get('intent')} | {t.get('display')}  ({time.time() - t0:.1f}s, "
          f"voice={(t.get('audio') or {}).get('voice')})", flush=True)
    return t


def key(sid, h, k):
    t = c.post(f"/api/sessions/{sid}/keypad", json={"key": k}, headers=h).json()
    print(f"⌨  keypad {k} → {t.get('state')} | {t.get('display')}", flush=True)
    return t


c.post("/api/demo/reset")
sid, h = call("demo", "hi-IN")
t = say(sid, h, "बैठक शुरू करो, सुनीता आज नहीं आई", "hi-IN")
check(t.get("state") == "AWAITING_CONFIRMATION", "attendance read back, not assumed")
t = key(sid, h, "1")
mtg = (t.get("cards") or [{}])[0]
check(len(mtg.get("present") or []) == 4 and mtg.get("absent") == ["m03"], "attendance confirmed: 4 of 5 present, Sunita absent")
t = say(sid, h, "रेखा ने सौ रुपये बचत जमा किए", "hi-IN")
check(t.get("state") == "AWAITING_CONFIRMATION", "Hindi saving read back, awaiting confirmation")
check(say(sid, h, "हाँ, सही है", "hi-IN").get("state") == "AWAITING_CONFIRMATION", "spoken yes does not commit")
check(key(sid, h, "1").get("state") == "COMMITTED", "keypad 1 commits the Hindi saving")
# The call language is fixed once dialled: no mid-call switching endpoint exists.
gone = c.post(f"/api/sessions/{sid}/language", json={"locale": "kn-IN"}, headers=h).status_code
check(gone in (404, 405), f"no mid-call language switch (HTTP {gone})")
# A second bookkeeper call, in Kannada (chosen before dialling), continues the same open meeting.
sid, h = call("demo", "kn-IN")
say(sid, h, "ಮೀನಾ ಇನ್ನೂರು ರೂಪಾಯಿ ಉಳಿತಾಯ ಜಮಾ ಮಾಡಿದರು", "kn-IN")
check(key(sid, h, "1").get("state") == "COMMITTED", "keypad 1 commits the Kannada saving")
t = say(sid, h, "ಸುನೀತಾ ಸಾವಿರ ರೂಪಾಯಿ ಕಂತು ಕಟ್ಟಿದ್ದಾರೆ", "kn-IN")
b = (t.get("cards") or [{}])[0].get("breakdown") or {}
check(b.get("interest_paise") == 12000 and b.get("principal_paise") == 88000, "repayment split ₹120 interest + ₹880 principal")
key(sid, h, "1")
say(sid, h, "ಪೆಟ್ಟಿಗೆಯ ನಗದು ಎಣಿಕೆ ಮಾಡಿ", "kn-IN")
t = say(sid, h, "ಹದಿನೈದು ಸಾವಿರ ರೂಪಾಯಿ", "kn-IN")
rc = (t.get("cards") or [{}])[0]
check(rc.get("status") == "RECOUNT_REQUESTED" and rc.get("diff_paise") == -130000, "wrong count → recount requested (−₹1,300)")
t = say(sid, h, "ಹದಿನಾರು ಸಾವಿರದ ಮುನ್ನೂರು ರೂಪಾಯಿ", "kn-IN")
check((t.get("cards") or [{}])[0].get("status") == "MATCHED", "recount matched ₹16,300")

msid, mh = call("member", "te-IN")
for k in "1001":
    r = c.post(f"/api/sessions/{msid}/keypad", json={"key": k}, headers=mh).json()
check(r.get("state") == "AUTHENTICATED", "Rekha authenticated with PIN (Telugu call)")
t = say(msid, mh, "నా పొదుపు ఎంత ఉంది", "te-IN")
card = (t.get("cards") or [{}])[0]
check(card.get("type") == "balance" and card.get("savings_paise") == 250000 and t.get("language") == "te-IN",
      "Rekha hears her balance ₹2,500 in Telugu")

ov = c.get("/api/groups/durga-sitapur/overview").json()
langs = sorted({x.get("source_language") for x in ov["transactions"] if x["type"] in ("SAVING", "REPAYMENT")})
check(langs == ["hi-IN", "kn-IN"], f"ledger carries source languages {langs}")
check(c.get("/api/groups/durga-sitapur/audit/verify").json().get("valid"), "audit hash chain intact")
c.post("/api/demo/reset")
print("\nDEMO E2E:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
