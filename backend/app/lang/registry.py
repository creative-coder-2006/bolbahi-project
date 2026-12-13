"""Language Registry: the single source of truth for per-language configuration.

Every language-specific fact (ASR code, TTS provider, number words, financial
lexicon, response templates) lives in a JSON language pack under ./packs.
Adding a language = adding a pack. The financial engine never imports this.
"""
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

PACK_DIR = Path(__file__).parent / "packs"

# Display / priority order used by the UI.
LOCALES = ["hi-IN", "en-IN", "kn-IN", "te-IN", "ta-IN", "bn-IN", "gu-IN", "ml-IN", "mr-IN", "or-IN", "pa-IN"]


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _alts(s: str) -> list[str]:
    return [nfc(a.strip()) for a in s.split("|") if a.strip()]


@dataclass
class LanguagePack:
    locale: str
    raw: dict
    n1_99: list[list[str]] = field(default_factory=list)  # index 0 -> 1
    direct: dict[int, list[str]] = field(default_factory=dict)
    combining: dict[int, str] = field(default_factory=dict)
    tens_combining: list[list[str]] = field(default_factory=list)

    @property
    def english_name(self) -> str:
        return self.raw["englishName"]

    @property
    def native_name(self) -> str:
        return self.raw["nativeName"]

    @property
    def script(self) -> str:
        return self.raw["script"]

    @property
    def asr(self) -> dict:
        return self.raw["asr"]

    @property
    def tts(self) -> dict:
        return self.raw["tts"]

    @property
    def numbers(self) -> dict:
        return self.raw["numbers"]

    def keywords(self, key: str) -> list[str]:
        return [nfc(k) for k in self.raw["keywords"].get(key, [])]

    def message(self, key: str) -> str:
        return self.raw["messages"][key]

    @property
    def currency_word(self) -> str:
        return self.raw["currency"]["speak"]

    def purpose_name(self, key: str) -> str:
        return self.raw["purposeNames"].get(key, self.raw["purposeNames"]["other"])


def _build(raw: dict) -> LanguagePack:
    p = LanguagePack(locale=raw["locale"], raw=raw)
    num = raw["numbers"]
    if "n1_99" in num:
        p.n1_99 = [_alts(x) for x in num["n1_99"]]
    else:
        units = [_alts(x) for x in num["units"]]
        teens = [_alts(x) for x in num["teens"]]
        tens = [_alts(x) for x in num["tens"]]
        tc = [_alts(x) for x in num.get("tensCombining", [])] or tens
        p.tens_combining = tc
        table: list[list[str]] = []
        for n in range(1, 100):
            if n < 10:
                table.append(units[n - 1])
            elif n < 20:
                table.append(teens[n - 10])
            else:
                t, u = divmod(n, 10)
                if u == 0:
                    table.append(tens[t - 2])
                else:
                    table.append([f"{tc[t - 2][0]} {units[u - 1][0]}"])
        p.n1_99 = table
    for k, v in (num.get("direct") or num.get("hundredsDirect") or {}).items():
        p.direct[int(k)] = _alts(v)
    for k, v in (num.get("combining") or {}).items():
        p.combining[int(k)] = nfc(v)
    assert len(p.n1_99) == 99, f"{raw['locale']}: need 99 number entries, got {len(p.n1_99)}"
    for key in ("messages",):
        missing = set(_REQUIRED_MESSAGES) - set(raw[key])
        assert not missing, f"{raw['locale']} missing messages: {missing}"
    return p


_REQUIRED_MESSAGES = [
    "greet_meeting", "greet_member", "greet_bookkeeper", "pin_bad", "pin_ok", "meeting_started", "meeting_exists", "no_meeting",
    "attendance", "rb_saving", "rb_bulk", "rb_repay", "rb_loan", "loan_vote", "loan_approved", "loan_rejected",
    "loan_denied", "reason_liquidity", "reason_limit", "reason_existing", "committed", "cancelled", "ask_repeat",
    "ask_amount", "ask_member", "ambiguous_member", "no_loan", "cash_ask", "cash_ok", "cash_mismatch",
    "cash_exception", "summary", "close_confirm", "closed", "balance", "balance_noloan", "help",
    "correction_ask", "corrected", "duplicate", "not_allowed", "group_status", "goodbye", "language_unclear",
]


@lru_cache(maxsize=None)
def get(locale: str) -> LanguagePack:
    if locale not in LOCALES:
        raise KeyError(f"Unsupported locale {locale}")
    raw = json.loads((PACK_DIR / f"{locale}.json").read_text(encoding="utf-8"))
    return _build(raw)


def all_packs() -> list[LanguagePack]:
    return [get(l) for l in LOCALES]


def summary() -> list[dict]:
    """Public, UI-facing registry summary."""
    out = []
    for p in all_packs():
        out.append({
            "locale": p.locale, "englishName": p.english_name, "nativeName": p.native_name,
            "script": p.script, "tier": p.raw.get("tier"), "asr": p.asr, "tts": p.tts,
        })
    return out
