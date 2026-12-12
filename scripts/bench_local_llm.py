"""Benchmark a GGUF model for BolBahi's intent fallback (accuracy after guards + latency).

Talks to a llama.cpp server (as the backend does) using the exact prompt the backend sends.
Sentences are ones the deterministic lexicon parser does NOT handle (free phrasing).

Usage: llama-server -m model.gguf --port 8090 -t 2 -c 4096   then   python scripts/bench_local_llm.py --label qwen3b
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("LOCAL_AWS_PROFILE", "bolbahi-dev")

from app.nlu import local_llm  # noqa: E402
from app.voice import translate  # noqa: E402
from app.lang import numbers as num  # noqa: E402

ROSTER = [{"member_id": m, "label": f"{en} ({hi})", "all_names": [en, hi]} for m, en, hi in [
    ("m01", "Rekha", "रेखा"), ("m02", "Geeta", "गीता"), ("m03", "Sunita", "सुनीता"),
    ("m04", "Meena", "मीना"), ("m05", "Lakshmi", "लक्ष्मी")]]

# (locale, sentence, expected intent, expected member, expected rupees)
CASES = [
    ("hi-IN", "आज की बैठक चालू कर दीजिए", "START_MEETING", None, None),
    ("hi-IN", "रेखा जी ने अपनी तरफ से सौ रुपये डाले हैं", "RECORD_SAVING", "m01", 100),
    ("hi-IN", "सुनीता दीदी ने कर्ज़ के पैसे में से हज़ार लौटाए", "RECORD_REPAYMENT", "m03", 1000),
    ("hi-IN", "मीना को दुकान के लिए पाँच हज़ार चाहिए", "LOAN_REQUEST", "m04", 5000),
    ("hi-IN", "गीता आज नहीं आई है", "ATTENDANCE", None, None),
    ("hi-IN", "डिब्बे में सोलह हज़ार तीन सौ हैं", "CASH_COUNT", None, 16300),
    ("hi-IN", "आज बारिश बहुत हो रही है", "UNKNOWN", None, None),
    ("en-IN", "Lakshmi put in two hundred today", "RECORD_SAVING", "m05", 200),
    ("en-IN", "we are done for today, wrap it up", "CLOSE_MEETING", None, None),
    ("kn-IN", "ರೇಖಾ ಇವತ್ತು ನೂರು ರೂಪಾಯಿ ಕೊಟ್ಟಿದ್ದಾರೆ", "RECORD_SAVING", "m01", 100),
    ("kn-IN", "ಸುನೀತಾ ಸಾಲದ ಕಂತು ಸಾವಿರ ರೂಪಾಯಿ ತೀರಿಸಿದರು", "RECORD_REPAYMENT", "m03", 1000),
    ("ta-IN", "மீனாவுக்கு கடையில் ஐந்தாயிரம் கடன் வேண்டும்", "LOAN_REQUEST", "m04", 5000),
    ("te-IN", "ఈ రోజు సమావేశం ముగిద్దాం", "CLOSE_MEETING", None, None),
    ("bn-IN", "গীতা আজ আসেনি", "ATTENDANCE", None, None),
    ("mr-IN", "लक्ष्मीने आज दोनशे रुपये भरले", "RECORD_SAVING", "m05", 200),
    ("pa-IN", "ਅੱਜ ਮੌਸਮ ਬਹੁਤ ਵਧੀਆ ਹੈ", "UNKNOWN", None, None),
]

ap = argparse.ArgumentParser()
ap.add_argument("--url", default="http://127.0.0.1:8090")
ap.add_argument("--label", default="model")
ap.add_argument("--no-translate", action="store_true")
a = ap.parse_args()

import httpx  # noqa: E402

ok, times = 0, []
for loc, text, want_i, want_m, want_r in CASES:
    en = None if a.no_translate else translate.to_english(text, loc)
    msgs = local_llm.build_messages(text, en, ROSTER)
    t0 = time.time()
    raw = httpx.post(f"{a.url}/v1/chat/completions", timeout=60, json={
        "messages": msgs, "temperature": 0, "max_tokens": 120,
        "response_format": {"type": "json_object", "schema": local_llm.SCHEMA}}).json()
    dt = time.time() - t0
    times.append(dt)
    out = json.loads(raw["choices"][0]["message"]["content"])
    nums = [int(m.value * 100) for m in num.parse_numbers(num.normalize(text)) if m.value.denominator == 1]
    g = local_llm.guard(out, ROSTER, nums)
    mid = g.get("member_id") or (g["entries"][0]["member_id"] if g.get("entries") else None)
    amt = g.get("amount_paise") or (g["entries"][0]["amount_paise"] if g.get("entries") else None)
    good = g["intent"] == want_i and (want_m is None or mid == want_m) and (want_r is None or amt == want_r * 100)
    ok += good
    print(f"{'✅' if good else '❌'} {dt:4.1f}s {loc} {text[:40]:40} | en={en!r:.50} | {json.dumps(out, ensure_ascii=False)}")
times.sort()
print(f"\n{a.label}: {ok}/{len(CASES)} correct; latency median {times[len(times)//2]:.1f}s, max {times[-1]:.1f}s")
