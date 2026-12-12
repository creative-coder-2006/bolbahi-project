"""Create / update Amazon Transcribe custom vocabularies (one per language) with the group's member
names in that language's script plus core financial terms. Improves recognition of names such as
રેખા (Gujarati) that the generic model mishears. Re-runnable.

Usage: python scripts/vocab.py [--wait]
"""
import re
import unicodedata
import sys
import time
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.lang import registry  # noqa: E402
from app.seed import MEMBERS, localized_names  # noqa: E402

s = boto3.Session(profile_name="bolbahi-dev", region_name="ap-south-1")
tr = s.client("transcribe")
TERMS = ["saving", "repayment", "loan", "cash_count"]
SUFFIXES = {"gu-IN": ["એ", "ને", "બેન"], "mr-IN": ["ने", "ला", "ताई"], "kn-IN": ["ಅವರು"], "ta-IN": ["வுக்கு"],
            "te-IN": ["గారు"], "ml-IN": ["യുടെ"], "bn-IN": ["দি"], "pa-IN": ["ਜੀ"]}


def phrases(loc: str) -> list[str]:
    out = []
    for mid, dev, en, ta, *_ in MEMBERS:
        n = localized_names(dev, en, ta)[loc]
        out.append(n.replace(" ", "-"))
        # Case endings that attach to the name and confuse the generic model (રેખાએ, रेखाने).
        for suf in SUFFIXES.get(loc, []):
            out.append(n + suf)
    pack = registry.get(loc)
    for k in TERMS:                     # first single-word native term per intent
        for w in pack.keywords(k):
            if " " not in w and not w.isascii():
                out.append(w)
                break
    clean = []
    for p in out:
        # Transcribe's Hindi/Punjabi character sets exclude the nukta: decompose and drop it.
        p = unicodedata.normalize("NFD", p)
        p = re.sub("[\u093c\u0a3c]", "", p)
        p = unicodedata.normalize("NFC", p).replace("\u0b35", "\u0b2c")   # Odia va -> ba
        if p and not any(c.isdigit() for c in p) and "\u0a02" not in p:   # Gurmukhi bindi unsupported
            clean.append(p)
    return sorted(set(clean))


results = {}
for loc in registry.LOCALES:
    name = f"bolbahi-{loc}"
    ph = phrases(loc)
    try:
        try:
            tr.update_vocabulary(VocabularyName=name, LanguageCode=loc, Phrases=ph)
            results[loc] = "updating"
        except Exception as e:
            if "couldn't be found" not in str(e) and "NotFound" not in type(e).__name__:
                raise
            tr.create_vocabulary(VocabularyName=name, LanguageCode=loc, Phrases=ph,
                                 Tags=[{"Key": "Project", "Value": "BolBahi"}])
            results[loc] = "creating"
    except Exception as e:
        results[loc] = f"ERR {str(e)[:120]}"
    print(loc, results[loc], ph[:6])

if "--wait" in sys.argv:
    for _ in range(60):
        st = {v["VocabularyName"]: v["VocabularyState"] for v in tr.list_vocabularies(NameContains="bolbahi-", MaxResults=100)["Vocabularies"]}
        pending = [k for k, v in st.items() if v == "PENDING"]
        print({k: v for k, v in st.items()}, flush=True)
        if not pending:
            break
        time.sleep(20)
    for v in tr.list_vocabularies(NameContains="bolbahi-", MaxResults=100)["Vocabularies"]:
        if v["VocabularyState"] == "FAILED":
            print("FAILED", v["VocabularyName"], tr.get_vocabulary(VocabularyName=v["VocabularyName"]).get("FailureReason"))
