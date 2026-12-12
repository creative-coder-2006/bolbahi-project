"""Amazon Bedrock fallback for intent extraction (structured tool-use output).

Used only when the deterministic lexicon parser is unsure. Its output passes the
same guards as any other proposal:
  * AMOUNT GUARD: every amount the model returns must equal a number that the
    deterministic parser found in the ORIGINAL transcript. Otherwise -> clarify.
  * IDENTITY GUARD: member ids must exist in the roster; never invented.
  * The model never calculates interest and never commits anything.
"""
from __future__ import annotations

import json
import logging
import os
import time

import boto3
from botocore.config import Config

log = logging.getLogger("bolbahi.bedrock")

MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "in.anthropic.claude-haiku-4-5-20251001-v1:0")
ENABLED = os.environ.get("BEDROCK_ENABLED", "auto")   # auto | on | off

_TOOL = {
    "toolSpec": {
        "name": "shg_intent",
        "description": "Structured financial intent extracted from an SHG meeting utterance.",
        "inputSchema": {"json": {
            "type": "object",
            "properties": {
                "intent": {"type": "string", "enum": ["START_MEETING", "CLOSE_MEETING", "RECORD_SAVING",
                                                       "RECORD_REPAYMENT", "LOAN_REQUEST", "CASH_COUNT", "BALANCE",
                                                       "SUMMARY", "ATTENDANCE", "YES", "NO", "CORRECTION",
                                                       "SWITCH_LANGUAGE", "HELP", "UNKNOWN"]},
                "entries": {"type": "array", "items": {"type": "object", "properties": {
                    "member_id": {"type": "string"}, "amount_rupees": {"type": "integer"}}}},
                "member_id": {"type": "string"},
                "amount_rupees": {"type": "integer"},
                "months": {"type": "integer"},
                "target_language": {"type": "string"},
                "requires_clarification": {"type": "boolean"},
            },
            "required": ["intent", "requires_clarification"],
        }},
    }
}

_state = {"available": None, "checked_at": 0.0, "error": None}


def status() -> dict:
    return {"model": MODEL_ID, "enabled": ENABLED, **_state}


def _client():
    return boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION", "ap-south-1"),
                        config=Config(read_timeout=6, connect_timeout=2, retries={"max_attempts": 1}))


def extract(text: str, locale: str, roster: list[dict], allowed_amounts_paise: list[int]) -> dict | None:
    if ENABLED == "off":
        return None
    if _state["available"] is False and time.time() - _state["checked_at"] < 300:
        return None
    roster_txt = "\n".join(f"- {m['member_id']}: {', '.join(m['all_names'])}" for m in roster)
    system = ("You extract structured intents for a Self-Help Group bookkeeping phone line in India. "
              "The utterance may be in any Indian language or mixed with English. Use ONLY member_ids from the "
              "roster. Copy amounts exactly as spoken (in rupees); never convert, round or compute. If unsure, set "
              "requires_clarification=true. Always call the shg_intent tool.")
    try:
        r = _client().converse(
            modelId=MODEL_ID,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": f"Roster:\n{roster_txt}\n\nLocale hint: {locale}\n"
                                                             f"Utterance: {text}"}]}],
            toolConfig={"tools": [_TOOL], "toolChoice": {"tool": {"name": "shg_intent"}}},
            inferenceConfig={"maxTokens": 400, "temperature": 0},
        )
        _state.update(available=True, checked_at=time.time(), error=None)
    except Exception as e:  # access denied, throttling, timeouts -> deterministic path continues
        _state.update(available=False, checked_at=time.time(), error=str(e)[:200])
        log.warning("bedrock unavailable: %s", e)
        return None
    out = next((c["toolUse"]["input"] for c in r["output"]["message"]["content"] if "toolUse" in c), None)
    if not out:
        return None
    ids = {m["member_id"] for m in roster}
    allowed = set(allowed_amounts_paise)

    def guard_amount(rupees):
        if rupees is None:
            return None
        p = int(rupees) * 100
        return p if p in allowed else "REJECTED"

    clean = {"intent": out.get("intent", "UNKNOWN"), "requires_clarification": bool(out.get("requires_clarification"))}
    if out.get("member_id") in ids:
        clean["member_id"] = out["member_id"]
    amt = guard_amount(out.get("amount_rupees"))
    if amt == "REJECTED":
        clean["requires_clarification"], clean["clarification"] = True, "ask_amount"
    elif amt:
        clean["amount_paise"] = amt
    entries = []
    for e in out.get("entries") or []:
        a = guard_amount(e.get("amount_rupees"))
        if e.get("member_id") not in ids or a in (None, "REJECTED"):
            clean["requires_clarification"], clean["clarification"] = True, "ask_amount"
            continue
        entries.append({"member_id": e["member_id"], "amount_paise": a})
    clean["entries"] = entries
    if out.get("months"):
        clean["months"] = int(out["months"])
    if out.get("target_language"):
        clean["target_language"] = out["target_language"]
    return clean
