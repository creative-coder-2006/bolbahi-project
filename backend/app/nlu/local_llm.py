"""Self-hosted open-weight LLM fallback for intent extraction (no Bedrock needed).

A small instruction model (Qwen2.5-3B-Instruct, GGUF; Qwen Research License) runs in a llama.cpp
sidecar container in the same Fargate task, so nothing leaves the AWS account.

Small open models are weak in Kannada, Odia or Punjabi but decent in English, so the
caller's sentence is first translated with Amazon Translate and the model reads both
the English and the original. Its output is then held to the same guards as Bedrock:

  * AMOUNT GUARD: every amount must equal a number the deterministic parser found in
    the ORIGINAL transcript. A mistranslated or invented amount -> clarification.
  * IDENTITY GUARD: members are resolved against the roster; never invented.
  * The model never calculates and never commits: every write still needs keypad 1.
"""
from __future__ import annotations

import json
import logging
import os
import time

import httpx

log = logging.getLogger("bolbahi.local_llm")

URL = os.environ.get("LOCAL_LLM_URL", "")                 # e.g. http://localhost:8090 (sidecar)
MODEL_ID = os.environ.get("LOCAL_LLM_MODEL", "qwen2.5-3b-instruct-q4_k_m")
TIMEOUT = float(os.environ.get("LOCAL_LLM_TIMEOUT", "6"))

INTENTS = {
    "START_MEETING": "start / open today's meeting",
    "CLOSE_MEETING": "close / end / seal the meeting",
    "RECORD_SAVING": "one or more members deposit savings",
    "RECORD_REPAYMENT": "a member repays a loan instalment",
    "LOAN_REQUEST": "a member asks for a new loan",
    "CASH_COUNT": "the counted cash in the box is X",
    "BALANCE": "asks how much a member has saved or owes",
    "SUMMARY": "asks for today's meeting summary",
    "ATTENDANCE": "says who is absent or that everyone is present",
    "CORRECTION": "says the last entry was wrong and gives the right one",
    "HELP": "asks what they can say",
    "UNKNOWN": "anything else / not about the group's money",
}

SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": list(INTENTS)},
        "member": {"type": "string"},
        "amount_rupees": {"type": "integer"},
        "months": {"type": "integer"},
        "entries": {"type": "array", "items": {"type": "object", "properties": {
            "member": {"type": "string"}, "amount_rupees": {"type": "integer"}},
            "required": ["member", "amount_rupees"]}},
        "absent": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["intent"],
}

_EXAMPLES = [
    ("Rekha deposited one hundred rupees", '{"intent":"RECORD_SAVING","entries":[{"member":"Rekha","amount_rupees":100}]}'),
    ("Sunita paid 1000 towards her loan", '{"intent":"RECORD_REPAYMENT","member":"Sunita","amount_rupees":1000}'),
    ("Meena wants a loan of 5000 for 10 months", '{"intent":"LOAN_REQUEST","member":"Meena","amount_rupees":5000,"months":10}'),
    ("There are 16300 rupees in the box", '{"intent":"CASH_COUNT","amount_rupees":16300}'),
    ("Geeta did not come today", '{"intent":"ATTENDANCE","absent":["Geeta"]}'),
    ("How is the weather today", '{"intent":"UNKNOWN"}'),
]

_state = {"available": None, "checked_at": 0.0, "error": None, "last_ms": None}


def status() -> dict:
    return {"model": MODEL_ID, "url_configured": bool(URL), **_state}


def build_messages(original: str, english: str | None, roster: list[dict]) -> list[dict]:
    names = "\n".join(f"- {m['label']}" for m in roster)
    intents = "\n".join(f"- {k}: {v}" for k, v in INTENTS.items())
    system = ("You read one sentence spoken at a women's Self-Help Group savings meeting in India and return JSON only.\n"
              f"Intents:\n{intents}\n"
              f"Members (use these English names only):\n{names}\n"
              "Copy amounts exactly as spoken, in rupees. Never add, convert or calculate. "
              "If the sentence is not about the group's money or meeting, use UNKNOWN.")
    msgs = [{"role": "system", "content": system}]
    for u, a in _EXAMPLES:
        msgs += [{"role": "user", "content": f"Sentence: {u}"}, {"role": "assistant", "content": a}]
    user = f"Sentence: {english}" if english else f"Sentence: {original}"
    if english and english.strip() != original.strip():
        user += f"\n(original words: {original})"
    msgs.append({"role": "user", "content": user})
    return msgs


def _resolve(name: str | None, roster: list[dict]) -> str | None:
    """Exact name (any script), else one clear fuzzy match on spelling variants (Laxmi -> Lakshmi)."""
    if not name:
        return None
    n = name.strip().lower().removesuffix(" ji").removesuffix(" didi").strip()
    for m in roster:
        if n in (x.lower() for x in m["all_names"]):
            return m["member_id"]
    from rapidfuzz import fuzz
    scored = sorted(((max(fuzz.ratio(_phon(n), _phon(x)) for x in m["all_names"]), m["member_id"]) for m in roster),
                    reverse=True)
    if scored and scored[0][0] >= 70 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 15):
        return scored[0][1]
    return None


def _phon(s: str) -> str:
    """Rough romanisation folding so Laxmi/Lakshmi, Geetha/Geeta, Sunitha/Sunita compare equal."""
    s = s.lower()
    for a, b in (("ksh", "x"), ("th", "t"), ("sh", "s"), ("ee", "i"), ("aa", "a"), ("oo", "u"), ("w", "v")):
        s = s.replace(a, b)
    return s


# Intents that mean nothing unless a member or an amount that was actually heard survives the guards.
_NEEDS_SLOT = {"RECORD_SAVING": "entries", "RECORD_REPAYMENT": "member_id", "LOAN_REQUEST": "member_id",
               "CASH_COUNT": "amount_paise", "CORRECTION": "amount_paise", "ATTENDANCE": "absent_or_all"}


def guard(out: dict, roster: list[dict], allowed_amounts_paise: list[int]) -> dict:
    """Same contract as bedrock.extract(): only roster members, only amounts actually heard."""
    allowed = set(allowed_amounts_paise)
    clean = {"intent": out.get("intent") if out.get("intent") in INTENTS else "UNKNOWN", "requires_clarification": False}

    def amount(r):
        if r is None:
            return None
        p = int(r) * 100
        return p if p in allowed else "REJECTED"

    mid = _resolve(out.get("member"), roster)
    if mid:
        clean["member_id"] = mid
    elif out.get("member") and clean["intent"] in ("RECORD_REPAYMENT", "LOAN_REQUEST"):
        clean["requires_clarification"], clean["clarification"] = True, "ask_member"
    a = amount(out.get("amount_rupees"))
    if a == "REJECTED":
        clean["requires_clarification"], clean["clarification"] = True, "ask_amount"
    elif a:
        clean["amount_paise"] = a
    entries = []
    for e in out.get("entries") or []:
        emid, ea = _resolve(e.get("member"), roster), amount(e.get("amount_rupees"))
        if not emid or ea in (None, "REJECTED"):
            clean["requires_clarification"], clean["clarification"] = True, "ask_amount"
            continue
        entries.append({"member_id": emid, "amount_paise": ea})
    clean["entries"] = entries
    if out.get("months"):
        clean["months"] = int(out["months"])
    absent = [_resolve(x, roster) for x in out.get("absent") or []]
    if any(a is None for a in absent):
        clean["requires_clarification"], clean["clarification"] = True, "ask_member"
    clean["absent"] = [a for a in absent if a]
    if clean["intent"] == "RECORD_SAVING" and not entries and mid and clean.get("amount_paise"):
        clean["entries"] = [{"member_id": mid, "amount_paise": clean["amount_paise"]}]
    # Grounding: a money intent with no member or amount we actually heard is a guess, not an understanding.
    need = _NEEDS_SLOT.get(clean["intent"])
    if clean["intent"] == "RECORD_SAVING" and not clean["entries"] and mid and not clean["requires_clarification"]:
        clean["requires_clarification"], clean["clarification"] = True, "ask_amount"
    grounded = {"entries": bool(clean["entries"]),
                "member_id": bool(mid), "amount_paise": "amount_paise" in clean,
                "absent_or_all": True}.get(need, True)
    if clean["intent"] == "BALANCE" and out.get("member") and not mid:
        grounded = False
    if not grounded and not clean["requires_clarification"]:
        return {"intent": "UNKNOWN", "requires_clarification": False, "entries": [], "absent": []}
    return clean


def warm() -> None:
    """Prime the server's prompt cache with the fixed system prompt + examples (first call is the slow one)."""
    if URL:
        extract("Rekha deposited one hundred rupees", None,
                [{"member_id": "m01", "label": "Rekha", "all_names": ["Rekha"]}], [10000])


def extract(original: str, english: str | None, roster: list[dict], allowed_amounts_paise: list[int]) -> dict | None:
    if not URL:
        return None
    if _state["available"] is False and time.time() - _state["checked_at"] < 60:
        return None
    t0 = time.time()
    try:
        r = httpx.post(f"{URL}/v1/chat/completions", timeout=TIMEOUT, json={
            "model": MODEL_ID, "messages": build_messages(original, english, roster),
            "temperature": 0, "max_tokens": 120,
            "response_format": {"type": "json_object", "schema": SCHEMA}})
        r.raise_for_status()
        out = json.loads(r.json()["choices"][0]["message"]["content"])
        _state.update(available=True, checked_at=time.time(), error=None, last_ms=int((time.time() - t0) * 1000))
    except Exception as e:  # sidecar down, slow or bad JSON -> deterministic path continues
        _state.update(available=False, checked_at=time.time(), error=str(e)[:200])
        log.warning("local llm unavailable: %s", e)
        return None
    return guard(out, roster, allowed_amounts_paise)
