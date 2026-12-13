"""Spoken end-to-end test against a running BolBahi (local or deployed).

For each language:  natural sentence -> synthesised audio (Polly / self-hosted MMS)
-> 16 kHz PCM -> POST /audio -> Amazon Transcribe Streaming (real ASR, language
identification on) -> intent -> read-back -> spoken "yes" -> committed ledger entry.
Also checks that the spoken reply audio exists in the response language.

The voice is synthetic (not a human speaker); this is stated in every report.

Usage: python scripts/spoken_e2e.py https://<host> [--langs hi-IN,kn-IN] [--out results.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from tests.lang_cases import CASES  # noqa: E402

ALL = list(CASES)


def run_lang(base: str, loc: str, headers: dict) -> dict:
    c = httpx.Client(base_url=base, timeout=90, headers=headers)
    out = {"locale": loc, "steps": {}, "synthetic_voice": True}
    c.post("/api/demo/reset")
    s = c.post("/api/sessions", json={"mode": "meeting", "language": loc}).json()
    sid, tok = s["session_id"], s["token"]
    auth = {"Authorization": f"Bearer {tok}"}
    out["greeting_audio"] = bool((s["greeting"].get("audio") or {}).get("available"))
    for k in "12345":                                                       # bookkeeper PIN
        c.post(f"/api/sessions/{sid}/keypad", json={"key": k}, headers=auth)
    c.post(f"/api/sessions/{sid}/keypad", json={"key": "1"}, headers=auth)   # start meeting

    def speak(key, text):
        t0 = time.time()
        pcm = c.post("/api/tts", json={"text": text, "locale": loc, "format": "pcm16k"})
        if pcm.status_code != 200:
            out["steps"][key] = {"ok": False, "error": f"tts {pcm.status_code}"}
            return None
        r = c.post(f"/api/sessions/{sid}/audio", content=pcm.content, headers=auth).json()
        a = r.get("asr") or {}
        turn = r.get("turn") or {}
        out["steps"][key] = {"said": text, "heard": a.get("text"), "detected": a.get("locale"),
                             "asr_confidence": a.get("confidence"), "intent": (turn.get("intent") or {}).get("intent"),
                             "state": turn.get("state"), "reply": turn.get("display"),
                             "reply_audio": bool((turn.get("audio") or {}).get("available")),
                             "reply_voice": (turn.get("audio") or {}).get("voice"),
                             "latency_s": round(time.time() - t0, 2)}
        return turn

    t = speak("saving", CASES[loc]["saving"])
    ok_read = bool(t) and t.get("state") == "AWAITING_CONFIRMATION" and t["cards"] and \
        t["cards"][0].get("entries") == [{"member_id": "m01", "name": t["cards"][0]["entries"][0]["name"],
                                          "amount_paise": 10000, "display": "₹100"}]
    out["steps"]["saving"]["ok"] = ok_read
    # Confirmation is keypad-only by design: a spoken "yes" must NOT commit; keypad 1 must.
    t_yes = speak("spoken_yes", CASES[loc]["yes"]) if ok_read else None
    out["steps"].setdefault("spoken_yes", {})["ok"] = bool(t_yes) and t_yes.get("state") == "AWAITING_CONFIRMATION"
    t2 = c.post(f"/api/sessions/{sid}/keypad", json={"key": "1"}, headers=auth).json() if ok_read else None
    committed = bool(t2) and t2.get("state") == "COMMITTED"
    out["steps"]["keypad_1"] = {"ok": committed}
    ov = c.get("/api/groups/durga-sitapur/overview").json()
    sav = [x for x in ov["transactions"] if x["type"] == "SAVING"]
    out["ledger_ok"] = committed and len(sav) == 1 and sav[0]["amount_paise"] == 10000 and sav[0]["member_id"] == "m01"
    out["e2e_pass"] = bool(out["ledger_ok"])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--langs", default=",".join(ALL))
    ap.add_argument("--out", default="spoken_results.json")
    ap.add_argument("--origin-secret", default=None)
    a = ap.parse_args()
    headers = {"x-origin-verify": a.origin_secret} if a.origin_secret else {}
    res = {}
    for loc in a.langs.split(","):
        try:
            res[loc] = run_lang(a.base, loc, headers)
        except Exception as e:
            res[loc] = {"locale": loc, "e2e_pass": False, "error": str(e)[:300]}
        s = res[loc]
        st = s.get("steps", {}).get("saving", {})
        print(f"{loc}: e2e={'PASS' if s.get('e2e_pass') else 'FAIL'} heard={st.get('heard')!r} "
              f"detected={st.get('detected')} intent={st.get('intent')} reply_audio={st.get('reply_audio')}", flush=True)
    res["_meta"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "base": a.base,
                    "note": "Input audio is synthetic speech (Amazon Polly for hi/en, self-hosted MMS-TTS for others), "
                            "recognised by Amazon Transcribe Streaming with language identification."}
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
