"""Language-aware number and currency handling.

parse_numbers(): spoken/transcribed text in any of the 11 languages (or a mix)
                 -> exact Fraction values with token spans. No floats anywhere.
to_words():      integer -> number words in a target language (for TTS).
format_inr():    paise -> "₹1,50,000" (Indian digit grouping).

The union of every pack's number lexicon is used for parsing so that
code-switched sentences ("Meena ne five hundred jama kiye", "ಎರಡು ಸಾವಿರ loan")
still resolve to the same canonical value.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache

from . import registry

# Native digit blocks -> ASCII
_DIGIT_BASES = [0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6, 0x0D66]
_DIGIT_MAP = {chr(b + i): str(i) for b in _DIGIT_BASES for i in range(10)}
_ZW = {"‌": "", "‍": ""}
_PUNCT = re.compile(r"[।॥,!?;:\"“”‘’'()\[\]{}…]")


def normalize(text: str) -> str:
    """Unicode NFC, native digits -> ASCII, strip zero-width joiners, lowercase Latin,
    separate currency symbols, collapse whitespace. Original text is never mutated."""
    s = unicodedata.normalize("NFC", text)
    s = "".join(_DIGIT_MAP.get(c, _ZW.get(c, c)) for c in s)
    s = re.sub(r"(?<=\d),(?=\d)", "", s)          # 1,500 -> 1500
    s = s.replace("₹", " ₹ ").replace("৳", " ৳ ")
    s = re.sub(r"\brs\.?(?=\s|\d)", " rs ", s, flags=re.I)
    s = _PUNCT.sub(" ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)      # keep decimal points only
    s = re.sub(r"(?<=\d)(?=[^\d\s.])|(?<=[^\d\s.])(?=\d)", " ", s)  # 500rupees -> 500 rupees
    return re.sub(r"\s+", " ", s).strip().lower()


@dataclass
class Lex:
    words: dict           # word -> ("num", Fraction) | ("mult", int) | ("frac", Fraction) | ("prefix", Fraction) | ("cur", None)
    max_len: int


@lru_cache(maxsize=1)
def lexicon() -> Lex:
    w: dict = {}

    def put(word: str, entry):
        word = normalize(word)
        if word and word not in w:
            w[word] = entry

    # Multipliers first: a word like ஆயிரத்து / ಸಾವಿರದ / വെయ്യി must multiply the
    # preceding number rather than be read as a standalone 1000.
    for p in registry.all_packs():
        num = p.numbers
        for key, mult in (("hundred", 100), ("thousand", 1000), ("lakh", 100_000), ("crore", 10_000_000)):
            for a in num.get(key, []) + ([num["multCombining"][key]] if key in num.get("multCombining", {}) else []):
                put(a, ("mult", mult))
        for val, a in p.combining.items():
            if val in (100, 1000):
                put(a, ("mult", val))
        for val, alts in p.direct.items():
            if val in (100, 1000):
                for a in alts:
                    if " " not in a:
                        put(a, ("mult", val))
    for p in registry.all_packs():
        num = p.numbers
        for i, alts in enumerate(p.n1_99, start=1):
            for a in alts:
                if " " not in a:
                    put(a, ("num", Fraction(i)))
        for alts in p.tens_combining:
            pass
        for t, alts in enumerate(p.tens_combining, start=2):
            for a in alts:
                put(a, ("num", Fraction(t * 10)))
        for z in num.get("zero", []):
            put(z, ("num", Fraction(0)))
        for val, alts in p.direct.items():
            for a in alts:
                if " " not in a:
                    put(a, ("num", Fraction(val)))
        for val, a in p.combining.items():
            put(a, ("num", Fraction(val)))
        for key, mult in (("hundred", 100), ("thousand", 1000), ("lakh", 100_000), ("crore", 10_000_000)):
            for a in num.get(key, []) + ([num["multCombining"][key]] if key in num.get("multCombining", {}) else []):
                put(a, ("mult", mult))
        for a, frac in num.get("fractionWords", {}).items():
            put(a, ("frac", Fraction(frac)))
        for a, frac in num.get("fractionPrefixes", {}).items():
            put(a, ("prefix", Fraction(frac.replace("+", ""))))
        for a in p.raw["currency"]["words"]:
            put(a, ("cur", None))
    put("₹", ("cur", None))
    put("rs", ("cur", None))
    return Lex(words=w, max_len=max(len(k) for k in w))


@dataclass
class NumberMatch:
    value: Fraction
    start: int            # token index
    end: int              # exclusive
    currency: bool = False
    each: bool = False    # reduplicated "सौ-सौ" = "100 each"
    text: str = ""

    @property
    def paise(self) -> int:
        v = self.value * 100
        if v.denominator != 1:
            raise ValueError("amount has fractional paise")
        return int(v)


def _classify(tok: str):
    lx = lexicon().words
    if tok in lx:
        return [lx[tok]]
    if re.fullmatch(r"\d+(\.\d+)?", tok):
        return [("num", Fraction(tok))]
    # Glued forms (e.g. Marathi दोनशे = दोन+शे, Kannada ಐದುಸಾವಿರ): greedy longest-prefix
    # segmentation, accepted only if it yields >=2 numeric parts (or a multiplier) and
    # leaves at most a short grammatical suffix. Prevents नौकरी -> 9.
    parts, rest = [], tok
    while rest:
        for L in range(min(len(rest), lexicon().max_len), 1, -1):
            if rest[:L] in lx and lx[rest[:L]][0] in ("num", "mult"):
                parts.append(lx[rest[:L]])
                rest = rest[L:]
                break
        else:
            break
    if len(parts) >= 2 and len(rest) <= 3:
        return parts
    return None


def tokenize(text: str) -> list[tuple[str, bool]]:
    """Returns (token, joined_by_hyphen_to_previous)."""
    out = []
    for chunk in normalize(text).split(" "):
        pieces = chunk.split("-")
        for i, piece in enumerate(pieces):
            if piece:
                out.append((piece, i > 0))
    return out


def parse_numbers(text: str) -> list[NumberMatch]:
    toks = tokenize(text)
    matches: list[NumberMatch] = []
    total = Fraction(0)
    group = Fraction(0)
    pending = Fraction(0)
    has = False
    start = 0
    last_mult = None

    def close(end: int):
        nonlocal total, group, has, last_mult, pending
        if has:
            matches.append(NumberMatch(total + group, start, end, text=" ".join(t for t, _ in toks[start:end])))
        total, group, has, last_mult, pending = Fraction(0), Fraction(0), False, None, Fraction(0)

    def can_add(cur: Fraction, v: Fraction) -> bool:
        if v <= 0 or v >= cur or v.denominator != 1 or cur.denominator != 1:
            return False
        place = 10 ** (len(str(int(v))) - 1)
        return int(cur) % (place * 10) == 0

    each_marks: set[int] = set()
    for i, (tok, hy) in enumerate(toks):
        if tok in ("and", "&") and has:
            continue
        if hy and i > 0 and tok == toks[i - 1][0] and has:
            each_marks.add(start)          # "सौ-सौ" / "100-100": distributive, not 100x100
            continue
        cls = _classify(tok)
        if cls is None:
            close(i)
            continue
        for kind, val in cls:
            if kind == "cur":
                close(i)
                if matches and matches[-1].end == i:
                    matches[-1].currency = True
                    matches[-1].end = i + 1
                continue
            if kind == "prefix":
                if has:
                    close(i)
                pending = val
                start = i
                continue
            if kind in ("num", "frac"):
                v = val + pending
                pending = Fraction(0)

                def begin(v=v):
                    nonlocal start, group, total, has, last_mult
                    start, has = i, True
                    if v >= 1000:
                        total, group, last_mult = v, Fraction(0), 1000
                    else:
                        group = v

                if not has:
                    begin()
                elif group == 0 and total > 0 and v < 1000 and v < (last_mult or 10**12):
                    group = v
                elif can_add(total + group, v):
                    if v >= 1000:
                        total += v
                    else:
                        group += v
                else:
                    close(i)
                    begin()
                continue
            if kind == "mult":
                if not has:
                    start, has = i, True
                    group = Fraction(1) + pending if pending else Fraction(1)
                    pending = Fraction(0)
                if val == 100:
                    group = (group or 1) * 100
                else:
                    if last_mult is not None and val >= last_mult:
                        close(i)
                        start, has, group = i, True, Fraction(1)
                    total += (group or 1) * val
                    group = Fraction(0)
                    last_mult = val
    close(len(toks))
    # currency marker before the number ("₹ 500", "rs 500")
    for m in matches:
        if m.start > 0:
            prev = _classify(toks[m.start - 1][0])
            if prev and prev[0][0] == "cur":
                m.currency = True
    for m in matches:
        if m.start in each_marks:
            m.each = True
    return matches


# ---------------------------------------------------------------- generation

def to_words(n: int, locale: str) -> str:
    """Integer -> words in the target language (used for speech output)."""
    p = registry.get(locale)
    num = p.numbers
    if n == 0:
        return num["zero"][0].split("|")[0]

    def w99(x: int) -> str:
        return p.n1_99[x - 1][0]

    def with_mult(count: int, key: str, more: bool = False) -> str:
        word = num.get("multCombining", {}).get(key) if more else None
        return f"{w99(count)} {word or num[key][0]}"

    parts: list[str] = []
    crore, rest = divmod(n, 10_000_000)
    lakh, rest = divmod(rest, 100_000)
    thou, rest = divmod(rest, 1000)
    hund, rest = divmod(rest, 100)
    if crore:
        parts.append(to_words(crore, locale) + " " + num["crore"][0] if crore >= 100 else with_mult(crore, "crore"))
    if lakh:
        parts.append(with_mult(lakh, "lakh"))
    if thou:
        key = thou * 1000
        more = bool(hund or rest)
        if more and key in p.combining:
            parts.append(p.combining[key])
        elif key in p.direct:
            parts.append(p.direct[key][0])
        else:
            parts.append(with_mult(thou, "thousand", more))
    if hund:
        key = hund * 100
        if rest and key in p.combining:
            parts.append(p.combining[key])
        elif key in p.direct:
            parts.append(p.direct[key][0])
        else:
            parts.append(with_mult(hund, "hundred", bool(rest)))
    if rest:
        parts.append(w99(rest))
    return " ".join(parts)


def format_inr(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    paise = abs(paise)
    rupees, p = divmod(paise, 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = f"{head},{tail}"
    return f"{sign}₹{s}" + (f".{p:02d}" if p else "")


def speak_amount(paise: int, locale: str) -> str:
    rupees, p = divmod(abs(paise), 100)
    words = to_words(rupees, locale)
    out = f"{words} {registry.get(locale).currency_word}"
    if p:
        out += f" {to_words(p, locale)} paise"
    return out
