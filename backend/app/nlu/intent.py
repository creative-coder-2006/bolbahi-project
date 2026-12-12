"""Deterministic multilingual intent extraction.

Pipeline: original transcript -> normalise -> (keywords from ALL language packs,
so code-switching works) -> numbers (exact Fractions) -> member names (script-
independent skeletons) -> structured Intent.

The output is a proposal. It never touches the ledger; the conversation manager
validates it, reads it back and waits for explicit confirmation.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache

from rapidfuzz import fuzz

from ..lang import registry
from ..lang.names import NameResolver
from ..lang.numbers import NumberMatch, normalize, parse_numbers, tokenize

INTENT_KEYS = ["all_present", "history", "start_meeting", "close_meeting", "saving", "repayment", "loan_request", "loan", "attendance",
               "absent", "everyone", "everyone_else", "cash_count", "balance", "summary", "group_status", "yes",
               "no", "correction", "approve", "reject", "help", "goodbye", "months", "speak_in"]


@dataclass
class Intent:
    intent: str
    source_language: str
    transcript_original: str
    transcript_normalised: str
    entries: list = field(default_factory=list)        # [{"member_id": str|"*ELSE", "amount_paise": int}]
    member_id: str | None = None
    amount_paise: int | None = None
    months: int | None = None
    purpose: str | None = None
    target_language: str | None = None
    absent: list = field(default_factory=list)
    confidence: float = 0.0
    requires_clarification: bool = False
    clarification: str | None = None                   # ask_amount | ask_member | ambiguous_member | ask_repeat
    ambiguous: list = field(default_factory=list)
    numbers: list = field(default_factory=list)        # every amount heard, for the amount guard
    matched: dict = field(default_factory=dict)
    provider: str = "bolbahi-lexicon"

    def to_dict(self):
        return asdict(self)


@lru_cache(maxsize=1)
def _keyword_index() -> dict[str, list[tuple[str, str]]]:
    idx: dict[str, list[tuple[str, str]]] = {k: [] for k in INTENT_KEYS}
    for p in registry.all_packs():
        for k in INTENT_KEYS:
            for kw in p.keywords(k):
                idx[k].append((normalize(kw), p.locale))
    for k in idx:
        idx[k].sort(key=lambda x: -len(x[0]))
    return idx


@lru_cache(maxsize=1)
def _language_names() -> list[tuple[str, str]]:
    out = []
    for p in registry.all_packs():
        for loc, names in p.raw["languageNames"].items():
            for n in names:
                out.append((normalize(n), loc))
        out.append((normalize(p.native_name), p.locale))
        out.append((normalize(p.english_name.split(" ")[0]), p.locale))
    return sorted(set(out), key=lambda x: -len(x[0]))


@lru_cache(maxsize=1)
def _purposes() -> list[tuple[str, str]]:
    out = []
    for p in registry.all_packs():
        for key, words in p.raw["purposes"].items():
            out += [(normalize(w), key) for w in words]
    return out


def _contains(text: str, tokens: list[str], phrase: str) -> bool:
    if not phrase:
        return False
    if " " in phrase:
        return f" {phrase} " in f" {text} " or (len(phrase) > 6 and phrase in text)
    if re.fullmatch(r"[a-z']+", phrase):
        return phrase in tokens
    if len(phrase) <= 3:
        return phrase in tokens
    return any(t == phrase or t.startswith(phrase) for t in tokens) or (len(phrase) >= 5 and phrase in text)


FUZZY_KEYS = ("saving", "repayment", "loan", "loan_request", "cash_count", "balance", "start_meeting",
              "close_meeting", "summary", "attendance", "absent")


def find_keywords(text: str, tokens: list[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for key, phrases in _keyword_index().items():
        for ph, loc in phrases:
            if _contains(text, tokens, ph):
                found.setdefault(key, []).append(loc)
                break
    # Fuzzy fallback for recognition slips in single-word financial keywords
    # (Kannada ನಗದು heard as "ನದದು", Tamil சேமிப்பு as "சேமிப்பாகச்"). Native-script words of 4+ letters only,
    # never yes/no, and the read-back + keypad confirmation still guards every write.
    for key in FUZZY_KEYS:
        if key in found:
            continue
        for ph, loc in _keyword_index()[key]:
            if " " in ph or len(ph) < 4 or re.fullmatch(r"[a-z']+", ph):
                continue
            if any(len(t) >= 4 and (fuzz.ratio(t, ph) >= 85 or (len(t) > len(ph) and fuzz.ratio(t[:len(ph)], ph) >= 90))
                   for t in tokens):
                found.setdefault(key, []).append(loc)
                found.setdefault("_fuzzy", []).append(key)
                break
    return found


def detect_target_language(text: str, tokens: list[str]) -> str | None:
    for name, loc in _language_names():
        if len(name) < 3:
            continue
        if any(t == name or t.startswith(name) for t in tokens) or (" " in name and name in text):
            return loc
    return None


def _pick_amount(nums: list[NumberMatch], skip: set[int]) -> NumberMatch | None:
    cands = [n for i, n in enumerate(nums) if i not in skip and n.value > 0]
    if not cands:
        return None
    cur = [n for n in cands if n.currency]
    return cur[0] if cur else max(cands, key=lambda n: n.value)


def parse(text: str, locale: str, resolver: NameResolver, context: str | None = None) -> Intent:
    """context: what the conversation is waiting for: 'confirm' | 'loan_vote' | 'cash' | 'pin' | None."""
    norm = normalize(text)
    toks = [t for t, _ in tokenize(text)]
    kw = find_keywords(norm, toks)
    nums = parse_numbers(text)
    it = Intent(intent="UNKNOWN", source_language=locale, transcript_original=text, transcript_normalised=norm,
                matched={k: v for k, v in kw.items()})
    it.numbers = [int(n.value * 100) for n in nums if (n.value * 100).denominator == 1]

    # --- names (exclude tokens that are keywords or numbers)
    number_tok = {i for n in nums for i in range(n.start, n.end)}
    name_hits = [h for h in resolver.find(toks) if h[0].token_index not in number_tok]
    if not name_hits and nums and ({"saving", "repayment", "loan_request", "loan"} & kw.keys()):
        weak = [h for h in resolver.find(toks, weak=True) if h[0].token_index not in number_tok]
        # Lenient tier: only the single best candidate, so an inflected verb can never add a second member.
        name_hits = sorted(weak, key=lambda h: -h[0].score)[:1]
        it.matched["weak_name_match"] = bool(name_hits)
    for hits in name_hits:
        if len(hits) > 1 and hits[0].score - hits[1].score < NameResolver.AMBIGUITY_GAP and hits[0].score < 100:
            it.ambiguous = [hits[0].member_id, hits[1].member_id]

    # --- language switch
    target = detect_target_language(norm, toks)
    if target and ("speak_in" in kw or len(toks) <= 4 or re.search(r"language|भाषा|ಭಾಷೆ|భాష|மொழி", norm)):
        it.intent, it.target_language, it.confidence = "SWITCH_LANGUAGE", target, 0.95
        return it

    # --- months / purpose
    month_idx: set[int] = set()
    if "months" in kw:
        mwords = [ph for ph, _ in _keyword_index()["months"]]
        for i, n in enumerate(nums):
            nxt = toks[n.end] if n.end < len(toks) else ""
            if any(nxt.startswith(w) for w in mwords if w):
                it.months = int(n.value)
                month_idx.add(i)
    for w, key in _purposes():
        if _contains(norm, toks, w):
            it.purpose = key
            break
    amount = _pick_amount(nums, month_idx)
    if amount is not None and (amount.value * 100).denominator == 1:
        it.amount_paise = int(amount.value * 100)

    first_member = name_hits[0][0].member_id if name_hits else None
    it.member_id = first_member

    def done(name, conf=0.9):
        it.intent, it.confidence = name, conf
        return it

    # --- context-first decisions
    if context == "pin":
        digits = re.sub(r"\D", "", norm)
        if len(digits) == 4:
            it.amount_paise = None
            it.member_id = digits
            return done("PIN", 0.9)
    if context == "loan_vote":
        if "reject" in kw or ("no" in kw and "approve" not in kw):
            return done("REJECT")
        if "approve" in kw or "yes" in kw:
            return done("APPROVE")
    if context == "confirm":
        has_new_value = amount is not None or first_member is not None
        if "correction" in kw or ("no" in kw and has_new_value):
            return done("CORRECTION", 0.85)
        if "no" in kw and "yes" not in kw:
            return done("NO")
        if "yes" in kw and "no" not in kw:
            return done("YES")
    if context == "cash" and amount is not None and not ({"saving", "repayment", "loan_request"} & kw.keys()):
        return done("CASH_COUNT")
    # Answer to "who is absent today?": names only, or "everyone is present".
    if context == "attendance" and amount is None and not ({"saving", "repayment", "loan_request", "start_meeting",
                                                            "close_meeting", "cash_count"} & kw.keys()):
        if "all_present" in kw:
            it.absent = []
            return done("ATTENDANCE")
        if name_hits:
            it.absent = [h[0].member_id for h in name_hits]
            return done("ATTENDANCE")

    # --- commands
    if "start_meeting" in kw:
        it.absent = [h[0].member_id for h in name_hits] if "absent" in kw else []
        return done("START_MEETING")
    if "all_present" in kw:
        it.absent = []
        return done("ATTENDANCE")
    if "close_meeting" in kw:
        return done("CLOSE_MEETING")
    # "loan" (any language, incl. English inside a Kannada sentence) without repayment/saving words = request
    if "loan_request" in kw or ("loan" in kw and "repayment" not in kw and "saving" not in kw and "balance" not in kw):
        if not first_member:
            it.requires_clarification, it.clarification = True, "ask_member"
        elif it.amount_paise is None:
            it.requires_clarification, it.clarification = True, "ask_amount"
        it.months = it.months or 12
        it.purpose = it.purpose or "other"
        return done("LOAN_REQUEST", 0.85)
    if "repayment" in kw:
        if not first_member:
            it.requires_clarification, it.clarification = True, "ask_member"
        elif it.amount_paise is None:
            it.requires_clarification, it.clarification = True, "ask_amount"
        return done("RECORD_REPAYMENT")
    if "cash_count" in kw and amount is not None and not name_hits:
        return done("CASH_COUNT")
    if "cash_count" in kw and amount is None and "balance" not in kw:
        return done("CASH_PROMPT", 0.7)

    # A correction after commit ("गलती, रेखा ने अस्सी दिए") must never become a new entry.
    if "correction" in kw and context != "pin":
        return done("CORRECTION", 0.85)
    # "my savings?" / "ना पొదుపు ఎంత" is a question, not a deposit.
    if "balance" in kw and not nums:
        return done("BALANCE")

    # --- savings (single or bulk). Pair names / "everyone else" markers with amounts in order.
    savings_signal = "saving" in kw or (name_hits and nums and context != "pin")
    if savings_signal and (name_hits or "everyone_else" in kw or "everyone" in kw):
        markers: list[tuple[int, str]] = [(h[0].token_index, h[0].member_id) for h in name_hits]
        for key in ("everyone_else", "everyone"):
            if key in kw:
                ph = next(p for p, _ in _keyword_index()[key] if _contains(norm, toks, p))
                first_word = ph.split(" ")[0]
                pos = next((i for i, t in enumerate(toks) if t.startswith(first_word)), 0)
                if not any(abs(pos - m[0]) <= 1 and m[1] == "*ELSE" for m in markers):
                    markers.append((pos, "*ELSE"))
                break
        markers.sort()
        events = [(i, "name", m) for i, m in markers] + [(n.start, "num", n) for n in nums]
        events.sort(key=lambda e: e[0])
        entries, pending, leftover = [], [], []
        for _, kind, val in events:
            if kind == "name":
                if leftover:
                    entries.append({"member_id": val, "amount_paise": int(leftover.pop(0).value * 100)})
                else:
                    pending.append(val)
            else:
                if pending:
                    for mid in pending:
                        entries.append({"member_id": mid, "amount_paise": int(val.value * 100)})
                    pending = []
                else:
                    leftover.append(val)
        for mid in pending:
            entries.append({"member_id": mid, "amount_paise": None})
        seen, dedup = set(), []
        for e in entries:
            if e["member_id"] not in seen:
                seen.add(e["member_id"])
                dedup.append(e)
        it.entries = dedup
        if any(e["amount_paise"] is None for e in dedup):
            it.requires_clarification, it.clarification = True, "ask_amount"
        elif any(e["amount_paise"] <= 0 for e in dedup):
            it.requires_clarification, it.clarification = True, "ask_amount"
        if it.ambiguous:
            it.requires_clarification, it.clarification = True, "ambiguous_member"
        return done("RECORD_SAVING", 0.9 if "saving" in kw else 0.75)
    if "saving" in kw and not name_hits:
        it.requires_clarification, it.clarification = True, "ask_member"
        return done("RECORD_SAVING", 0.5)

    if "absent" in kw or "attendance" in kw:
        it.absent = [h[0].member_id for h in name_hits]
        return done("ATTENDANCE")
    if "balance" in kw:
        return done("BALANCE")
    if "summary" in kw:
        return done("SUMMARY")
    if "group_status" in kw:
        return done("GROUP_STATUS")
    if "approve" in kw:
        return done("APPROVE", 0.7)
    if "reject" in kw:
        return done("REJECT", 0.7)
    if "correction" in kw:
        return done("CORRECTION", 0.7)
    if "yes" in kw and len(toks) <= 3:
        return done("YES", 0.6)
    if "no" in kw and len(toks) <= 3:
        return done("NO", 0.6)
    if "help" in kw:
        return done("HELP")
    if "goodbye" in kw:
        return done("GOODBYE")
    if context == "cash" and amount is not None:
        return done("CASH_COUNT", 0.7)
    # Just an amount ("ಹದಿನೈದು ಸಾವಿರ ರೂಪಾಯಿ"): the manager decides from context (cash count / correction).
    if amount is not None and not name_hits and not (set(kw) - {"months", "purpose"}):
        return done("BARE_AMOUNT", 0.7)
    it.requires_clarification, it.clarification = True, "ask_repeat"
    return it
