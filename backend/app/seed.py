"""Fictional demo data: Durga Mahila Samooh, Sitapur (12 members).
All names, PINs and balances are invented for demonstration."""
from __future__ import annotations

import hashlib
import os

from .engine.ledger import Ctx, Ledger, now_iso
from .lang import registry
from .lang.names import to_script
from .store.base import Store

GROUP_ID = "durga-sitapur"
PIN_PEPPER = os.environ.get("PIN_PEPPER", "bolbahi-demo-pepper")

# (id, Devanagari, English, Tamil spelling, preferred language, PIN, savings ₹, active loan outstanding ₹)
MEMBERS = [
    ("m01", "रेखा", "Rekha", "ரேகா", "te-IN", "1001", 2400, 0),
    ("m02", "गीता", "Geeta", "கீதா", "hi-IN", "1002", 2200, 0),
    ("m03", "सुनीता", "Sunita", "சுனிதா", "kn-IN", "1003", 2600, 6000),
    ("m04", "मीना", "Meena", "மீனா", "kn-IN", "1004", 1800, 0),
    ("m05", "लक्ष्मी", "Lakshmi", "லட்சுமி", "ta-IN", "1005", 3000, 4000),
    ("m06", "कविता", "Kavita", "கவிதா", "hi-IN", "1006", 2000, 0),
    ("m07", "सावित्री", "Savitri", "சாவித்திரி", "mr-IN", "1007", 2500, 0),
    ("m08", "पुष्पा", "Pushpa", "புஷ்பா", "bn-IN", "1008", 1900, 0),
    ("m09", "राधा", "Radha", "ராதா", "gu-IN", "1009", 2100, 3000),
    ("m10", "शांति", "Shanti", "சாந்தி", "ml-IN", "1010", 2300, 0),
    ("m11", "उषा", "Usha", "உஷா", "or-IN", "1011", 1700, 0),
    ("m12", "कमला", "Kamala", "கமலா", "pa-IN", "1012", 2000, 0),
]
OPENING_CASH = 15000


def pin_hash(member_id: str, pin: str) -> str:
    return hashlib.sha256(f"{PIN_PEPPER}:{member_id}:{pin}".encode()).hexdigest()


def localized_names(dev: str, en: str, ta: str) -> dict:
    out = {}
    for loc in registry.LOCALES:
        if loc == "en-IN":
            out[loc] = en
        elif loc == "ta-IN":
            out[loc] = ta
        else:
            out[loc] = to_script(dev, loc)
    return out


def seed(store: Store, force: bool = False, group_id: str = GROUP_ID) -> bool:
    led = Ledger(store, group_id)
    if store.get(led.pk, "META") and not force:
        return False
    ctx = Ctx(actor_id="system_seed", source_language="und")
    group_names = localized_names("दुर्गा महिला समूह, सीतापुर", "Durga Mahila Samooh, Sitapur",
                                  "துர்கா மகிளா சமூஹ், சீதாபூர்")
    items = [{
        "PK": led.pk, "SK": "META", "group_id": group_id, "name": "Durga Mahila Samooh, Sitapur",
        "names": group_names, "village": "Sitapur", "default_language": "hi-IN",
        "enabled_languages": ["hi-IN", "kn-IN", "en-IN", "te-IN", "ta-IN"],
        "secretary": {"user_id": "sec_durga", "name": "Rekha (Secretary)", "preferred_language": "hi-IN"},
        "financial_configuration": {"monthly_saving_paise": 10000, "monthly_interest_bps": 200,
                                    "max_loan_multiple_of_savings": 3, "cash_reserve_bps": 1000},
        "data_retention_days": 2555, "voice_retention": "transcripts only; audio not stored",
        "created_at": now_iso(), "fictional": True,
    }]
    for mid, dev, en, ta, pref, pin, sav, loan in MEMBERS:
        names = localized_names(dev, en, ta)
        items.append({
            "PK": led.pk, "SK": f"MEMBER#{mid}", "member_id": mid, "group_id": group_id, "names": names,
            "aliases": [dev, en, ta, en.lower()], "preferred_language": pref, "fallback_language": "hi-IN",
            "supported_languages": sorted({pref, "hi-IN"}), "role": "member", "pin_hash": pin_hash(mid, pin),
            "joined": "2024-04-01",
        })
    led._commit("GROUP_SEEDED", group_id, ctx, {"members": len(MEMBERS)}, items)

    seed_meeting = "mtg_seed_2026_11"
    txs = [led._txn("OPENING_CASH", OPENING_CASH * 100, ctx, seed_meeting, note="cash box + bank at onboarding")]
    for mid, *_rest in MEMBERS:
        sav = _rest[5]
        txs.append(led._txn("OPENING_SAVING", sav * 100, ctx, seed_meeting, member_id=mid))
    loans = []
    for mid, dev, en, ta, pref, pin, sav, loan in MEMBERS:
        if loan:
            lid = f"loan_seed_{mid}"
            loans.append({"PK": led.pk, "SK": f"LOAN#{lid}", "loan_id": lid, "member_id": mid,
                          "principal_paise": loan * 100, "months": 10, "purpose": "business",
                          "monthly_rate_bps": 200, "status": "ACTIVE", "requested_at": "2026-06-05T10:00:00Z",
                          "approved_at": "2026-06-05T10:30:00Z", "emi_paise": (loan * 100) // 10 + 2 * loan,
                          "note": "outstanding carried forward at onboarding", "interest_charged_months": []})
    past = {"PK": led.pk, "SK": f"MEETING#{seed_meeting}", "meeting_id": seed_meeting, "status": "CLOSED",
            "opened_at": "2026-11-08T10:00:00Z", "closed_at": "2026-11-08T11:05:00Z", "opening_cash_paise": 0,
            "present": [m[0] for m in MEMBERS], "absent": [], "cash_counts": [], "reconciliation": "MATCHED",
            "language": "hi-IN", "receipt": "ONBOARD1", "seal_hash": "onboarding",
            "totals": {"savings_paise": 0, "repayments_paise": 0, "disbursed_paise": 0,
                       "expected_cash_paise": OPENING_CASH * 100, "transactions": 0}}
    led._commit("OPENING_BALANCES", seed_meeting, ctx,
                {"opening_cash_paise": OPENING_CASH * 100, "members": len(MEMBERS), "loans": len(loans)},
                txs + loans + [past])
    return True


def reset(store: Store, group_id: str = GROUP_ID) -> None:
    """Demo reset: removes only this demo group's items and re-seeds."""
    pk = f"GROUP#{group_id}"
    rows = store.query(pk)
    if hasattr(store, "delete_many"):
        store.delete_many([(r["PK"], r["SK"]) for r in rows])
    else:
        for r in rows:
            store._d.pop((r["PK"], r["SK"]), None)  # MemoryStore
    seed(store, force=True, group_id=group_id)
