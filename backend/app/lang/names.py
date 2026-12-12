"""Script-independent member-name resolution.

Every token is transliterated to a coarse Latin phonetic "skeleton" (aspiration,
vowel length and retroflex distinctions removed), so रेखा / ರೇಖಾ / ரேகா / Rekha
all become "reka". Members are matched on skeletons plus registered aliases.
Ambiguity (two close candidates) is reported instead of guessed.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from indic_transliteration import sanscript
from indic_transliteration.sanscript import transliterate
from rapidfuzz import fuzz

_SCRIPT_RANGES = [
    (0x0900, 0x097F, sanscript.DEVANAGARI), (0x0980, 0x09FF, sanscript.BENGALI),
    (0x0A00, 0x0A7F, sanscript.GURMUKHI), (0x0A80, 0x0AFF, sanscript.GUJARATI),
    (0x0B00, 0x0B7F, sanscript.ORIYA), (0x0B80, 0x0BFF, sanscript.TAMIL),
    (0x0C00, 0x0C7F, sanscript.TELUGU), (0x0C80, 0x0CFF, sanscript.KANNADA),
    (0x0D00, 0x0D7F, sanscript.MALAYALAM),
]

SCRIPT_OF_LOCALE = {
    "hi-IN": sanscript.DEVANAGARI, "mr-IN": sanscript.DEVANAGARI, "bn-IN": sanscript.BENGALI,
    "pa-IN": sanscript.GURMUKHI, "gu-IN": sanscript.GUJARATI, "or-IN": sanscript.ORIYA,
    "ta-IN": sanscript.TAMIL, "te-IN": sanscript.TELUGU, "kn-IN": sanscript.KANNADA,
    "ml-IN": sanscript.MALAYALAM, "en-IN": None,
}


def script_of(token: str):
    for ch in token:
        o = ord(ch)
        for lo, hi, sc in _SCRIPT_RANGES:
            if lo <= o <= hi:
                return sc
    return None


def skeleton(token: str) -> str:
    token = unicodedata.normalize("NFC", token).replace("‌", "").replace("‍", "")
    sc = script_of(token)
    latin = transliterate(token, sc, sanscript.ITRANS) if sc else token
    s = latin.lower()
    s = re.sub(r"[^a-z]", "", s)
    for a, b in (("sh", "s"), ("ch", "c"), ("kh", "k"), ("gh", "g"), ("th", "t"), ("dh", "d"),
                 ("ph", "p"), ("f", "p"), ("bh", "b"), ("jh", "j"), ("z", "j"), ("w", "v"),
                 ("ee", "i"), ("oo", "u"), ("aa", "a"), ("ii", "i"), ("uu", "u"), ("ai", "e"), ("au", "o"),
                 ("y", "i"), ("q", "k"), ("x", "ks"), ("h", "")):
        s = s.replace(a, b)
    s = re.sub(r"(.)\1+", r"\1", s)
    s = re.sub(r"m(?=[kgcjtdpb])", "n", s)        # anusvara variants
    return s


def to_script(devanagari_name: str, locale: str) -> str:
    sc = SCRIPT_OF_LOCALE.get(locale)
    if sc is None or sc == sanscript.DEVANAGARI:
        return devanagari_name
    return transliterate(devanagari_name, sanscript.DEVANAGARI, sc)


@dataclass
class MemberRef:
    member_id: str
    names: dict          # locale -> display name
    aliases: list        # extra spellings in any script


@dataclass
class NameHit:
    member_id: str
    score: float
    token_index: int


class NameResolver:
    THRESHOLD = 85      # strong match
    WEAK = 70           # lenient tier: only used when no strong name is present (read-back still confirms)
    AMBIGUITY_GAP = 6

    def __init__(self, members: list[MemberRef]):
        self.members = members
        self.index: list[tuple[str, str]] = []  # (skeleton, member_id)
        for m in members:
            for n in list(m.names.values()) + list(m.aliases):
                sk = skeleton(n)
                if sk:
                    self.index.append((sk, m.member_id))

    def _score(self, tok_sk: str, name_sk: str) -> float:
        if not tok_sk or len(tok_sk) < 2:
            return 0
        if tok_sk == name_sk:
            return 100
        # Case suffixes glued to names (ರೇಖಾಅವರು, रेखाने, ரேகாவுக்கு): prefix match.
        if tok_sk.startswith(name_sk) and len(name_sk) >= 3:
            return 95
        # Fuzzy only for name-length tokens; short function words ("my", "कत") never match.
        if len(tok_sk) < 3 or abs(len(tok_sk) - len(name_sk)) > 2:
            return 0
        r = fuzz.ratio(tok_sk, name_sk)
        if len(tok_sk) == 3 and r < 85:
            return 0
        return r

    def find(self, tokens: list[str], weak: bool = False) -> list[list[NameHit]]:
        """For each token that looks like a member name returns ranked candidates.
        weak=True lowers the bar for ASR-garbled names (ரேகா heard as வேக) but demands a
        clear winner; callers only use it when no strong name exists."""
        out = []
        bar = self.WEAK if weak else self.THRESHOLD
        for ti, tok in enumerate(tokens):
            sk = skeleton(tok)
            best: dict[str, float] = {}
            for name_sk, mid in self.index:
                s = self._score(sk, name_sk)
                if s >= bar and s > best.get(mid, 0):
                    best[mid] = s
            if best:
                ranked = sorted((NameHit(mid, sc, ti) for mid, sc in best.items()), key=lambda h: -h.score)
                if weak and ranked[0].score < self.THRESHOLD and len(ranked) > 1 and ranked[0].score - ranked[1].score < 10:
                    continue
                out.append(ranked)
        return out
