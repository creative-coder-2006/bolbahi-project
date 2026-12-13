"""The ten mandatory tests for EVERY supported language, plus code-switching and the
cross-language canonical-record invariant."""
import pytest

from app.engine.ledger import Ledger
from app.lang import registry
from app.lang.names import MemberRef, NameResolver
from app.lang.numbers import to_words
from app.nlu.intent import parse
from app.seed import GROUP_ID

from .conftest import bookkeeper, meeting_session, unlock
from .lang_cases import CASES, CODE_SWITCH

LOCALES = registry.LOCALES


def say(conv, sid, text, loc):
    return conv.handle_text(sid, text, {"locale": loc})


@pytest.mark.parametrize("loc", LOCALES)
def test_01_greeting(conv, ledger, loc):
    st, _ = conv.create("meeting", loc)
    r = conv.greeting(st)
    assert r.language == loc
    assert ledger.group()["names"][loc] not in r.display      # the group is not named before the PIN
    r = unlock(conv, st["session_id"])
    assert r.state == "AUTHENTICATED" and ledger.group()["names"][loc] in r.display


@pytest.mark.parametrize("loc", LOCALES)
def test_02_meeting_initiation(conv, ledger, loc):
    sid = meeting_session(conv, loc, start=False)
    r = say(conv, sid, CASES[loc]["start"], loc)
    assert r.intent["intent"] == "START_MEETING", r.intent
    assert ledger.current_meeting() is not None


@pytest.mark.parametrize("loc", LOCALES)
def test_03_attendance(conv, ledger, loc):
    sid = meeting_session(conv, loc)
    assert ledger.current_meeting()["attendance"] == "PENDING"      # never assumed
    r = say(conv, sid, CASES[loc]["absent"], loc)
    assert r.intent["intent"] == "ATTENDANCE", r.intent
    assert r.state == "AWAITING_CONFIRMATION" and ledger.current_meeting()["absent"] == []
    conv.handle_keypad(sid, "1")
    m = ledger.current_meeting()
    assert m["absent"] == ["m03"] and len(m["present"]) == 4 and m["attendance"] == "CONFIRMED"


@pytest.mark.parametrize("loc", LOCALES)
def test_04_savings_transaction(conv, ledger, loc):
    sid = meeting_session(conv, loc)
    r = say(conv, sid, CASES[loc]["saving"], loc)
    assert r.intent["intent"] == "RECORD_SAVING", r.intent
    assert r.state == "AWAITING_CONFIRMATION"
    assert not [t for t in ledger.txns() if t["type"] == "SAVING"]      # nothing written before "yes"
    r = say(conv, sid, CASES[loc]["yes"], loc)            # spoken yes never commits
    assert r.state == "AWAITING_CONFIRMATION" and not [t for t in ledger.txns() if t["type"] == "SAVING"]
    r = conv.handle_keypad(sid, "1")                      # keypad 1 = yes
    assert r.state == "COMMITTED"
    t = [t for t in ledger.txns() if t["type"] == "SAVING"]
    assert len(t) == 1 and t[0]["member_id"] == "m01" and t[0]["amount_paise"] == 10000
    assert t[0]["source_language"] == loc


@pytest.mark.parametrize("loc", LOCALES)
def test_05_loan_repayment(conv, ledger, loc):
    sid = meeting_session(conv, loc)
    r = say(conv, sid, CASES[loc]["repay"], loc)
    assert r.intent["intent"] == "RECORD_REPAYMENT", r.intent
    card = r.cards[0]
    assert card["breakdown"]["interest_paise"] == 12000      # 2% of ₹6,000 outstanding
    assert card["breakdown"]["principal_paise"] == 88000
    conv.handle_keypad(sid, "1")
    assert ledger.outstanding(ledger.active_loan("m03")) == 512000


@pytest.mark.parametrize("loc", LOCALES)
def test_06_amount_correction(conv, ledger, loc):
    sid = meeting_session(conv, loc)
    say(conv, sid, CASES[loc]["saving"], loc)
    r = say(conv, sid, CASES[loc]["correct"], loc)
    assert r.intent["intent"] == "CORRECTION", r.intent
    assert r.cards[0]["entries"][0]["amount_paise"] == 15000
    conv.handle_keypad(sid, "1")
    t = [t for t in ledger.txns() if t["type"] == "SAVING"]
    assert [x["amount_paise"] for x in t] == [15000]


@pytest.mark.parametrize("loc", LOCALES)
def test_07_member_balance(conv, loc):
    st, _ = conv.create("member", loc)
    for k in "1001":
        r = conv.handle_keypad(st["session_id"], k)
    assert r.state == "AUTHENTICATED"
    r = conv.handle_text(st["session_id"], CASES[loc]["balance"], {"locale": loc})
    assert r.cards and r.cards[0]["type"] == "balance", r.intent
    assert r.cards[0]["member_id"] == "m01" and r.cards[0]["savings_paise"] == 240000
    assert r.language == loc


@pytest.mark.parametrize("loc", LOCALES)
def test_08_currency_readback(conv, loc):
    sid = meeting_session(conv, loc)
    r = say(conv, sid, CASES[loc]["saving"], loc)
    assert "₹100" in r.display
    assert to_words(100, loc) in r.speech
    assert registry.get(loc).currency_word in r.speech
    assert "100" not in r.speech       # speech carries words, never digits


@pytest.mark.parametrize("loc", LOCALES)
def test_09_language_stays_fixed_and_workflow_survives(conv, ledger, loc):
    """No mid-call switching: a 'speak in X' phrase neither changes the language nor drops the pending entry."""
    sid = meeting_session(conv, loc)
    say(conv, sid, CASES[loc]["saving"], loc)
    text, _ = CASES[loc]["switch"]
    r = say(conv, sid, text, loc)
    assert r.language == loc and r.intent["intent"] != "SWITCH_LANGUAGE"
    assert r.session["pending"] == "SAVING"            # the saving is still waiting for keypad 1
    r = conv.handle_keypad(sid, "1")
    assert r.state == "COMMITTED"
    assert [t["amount_paise"] for t in ledger.txns() if t["type"] == "SAVING"] == [10000]


@pytest.mark.parametrize("loc", LOCALES)
def test_10_invalid_input(conv, ledger, loc):
    sid = meeting_session(conv, loc)
    before = len(ledger.txns())
    r = say(conv, sid, CASES[loc]["invalid"], loc)
    assert r.state == "NEEDS_CLARIFICATION", r.intent
    assert len(ledger.txns()) == before


def test_same_saving_same_canonical_record_in_all_languages():
    """₹100 is ₹100 in every language: identical canonical financial records."""
    from app.conversation import Conversation
    from app.seed import seed
    from app.store.base import MemoryStore
    canon = {}
    for loc in LOCALES:
        s = MemoryStore()
        seed(s)
        c = Conversation(s)
        sid = meeting_session(c, loc)
        c.handle_text(sid, CASES[loc]["saving"], {"locale": loc})
        c.handle_keypad(sid, "1")
        t = [t for t in Ledger(s, GROUP_ID).txns() if t["type"] == "SAVING"][0]
        canon[loc] = {k: t[k] for k in ("type", "group_id", "member_id", "amount_paise", "currency")}
    assert len({tuple(sorted(v.items())) for v in canon.values()}) == 1, canon
    assert canon["hi-IN"] == {"type": "SAVING", "group_id": GROUP_ID, "member_id": "m01",
                              "amount_paise": 10000, "currency": "INR"}


@pytest.mark.parametrize("text,intent,member,rupees", CODE_SWITCH)
def test_code_switching(ledger, text, intent, member, rupees):
    res = NameResolver([MemberRef(m["member_id"], m["names"], m["aliases"]) for m in ledger.members()])
    it = parse(text, "hi-IN", res)
    assert it.intent == intent, it
    if intent == "RECORD_SAVING":
        assert it.entries == [{"member_id": member, "amount_paise": rupees * 100}]
    else:
        assert it.member_id == member and it.amount_paise == rupees * 100
    assert it.transcript_original == text           # original preserved verbatim


def test_bulk_savings_hindi(conv, ledger):
    sid = meeting_session(conv, "hi-IN")
    say(conv, sid, "सुनीता आज नहीं आई", "hi-IN")
    conv.handle_keypad(sid, "1")
    say(conv, sid, "रेखा ने सौ रुपये बचत जमा किए", "hi-IN")
    conv.handle_keypad(sid, "1")
    r = say(conv, sid, "बाकी सबने सौ-सौ जमा किए, गीता ने पचास", "hi-IN")
    entries = {e["member_id"]: e["amount_paise"] for e in r.cards[0]["entries"]}
    # Rekha already saved, Sunita is absent -> excluded. Geeta 50, Meena and Lakshmi 100 each.
    assert "m01" not in entries and "m03" not in entries
    assert entries["m02"] == 5000
    assert len(entries) == 3 and sum(entries.values()) == 2 * 10000 + 5000


ASR_GARBLED = [
    # Real Amazon Transcribe outputs from the spoken E2E run (synthetic voices), name misheard.
    ("ਠੇਖਾ ਨੇ ਸੌ ਰੁਪਏ ਬੱਚਤ ਜਮ੍ਹ ਨਾ ਕੀਤੇ", "m01", 100),      # ਰੇਖਾ heard as ਠੇਖਾ
    ("வேக ₹100 சேமிப்பாகச் செலுத்தினார்.", "m01", 100),        # ரேகா heard as வேக
    ("రేక వంద రూపాయలు పొదుపు జమ చేశారు.", "m01", 100),
    ("রেখা ৳100 সঞ্চয় জমা দিয়েছেন।", "m01", 100),                 # Bengali taka sign
]


@pytest.mark.parametrize("text,member,rupees", ASR_GARBLED)
def test_asr_garbled_names_single_best_match(ledger, text, member, rupees):
    res = NameResolver([MemberRef(m["member_id"], m["names"], m["aliases"]) for m in ledger.members()])
    it = parse(text, "hi-IN", res)
    assert it.intent == "RECORD_SAVING"
    assert it.entries == [{"member_id": member, "amount_paise": rupees * 100}], it.entries


TOLERANT = [
    # Off-script phrasings a mentor might use (colloquial verbs, no "savings" keyword, ASR slips).
    ("रेखा ने आज सौ रुपये दिए", "RECORD_SAVING", "m01", 100),
    ("मीना ने पचास रुपये डाले", "RECORD_SAVING", "m04", 50),
    ("Rekha gave one hundred rupees", "RECORD_SAVING", "m01", 100),
    ("Rekha wants to deposit 100", "RECORD_SAVING", "m01", 100),
    ("ರೇಖಾ ನೂರು ರೂಪಾಯಿ ಕೊಟ್ಟರು", "RECORD_SAVING", "m01", 100),
    ("ರೇಖಾ ನೂರು ರೂಪಾಯಿ ಉಳಿತಯ ಜಮಾ", "RECORD_SAVING", "m01", 100),
    ("రేఖ వంద రూపాయలు ఇచ్చారు", "RECORD_SAVING", "m01", 100),
    ("ரேகா நூறு ரூபாய் கொடுத்தார்", "RECORD_SAVING", "m01", 100),
    ("সুনীতা এক হাজার টাকা ঋণ শোধ করেছেন", "RECORD_REPAYMENT", "m03", 1000),
    ("सुनीता ने हज़ार रुपये कर्ज़ लौटाया", "RECORD_REPAYMENT", "m03", 1000),
    ("Meena needs a loan of five thousand for her shop", "LOAN_REQUEST", "m04", 5000),
]


@pytest.mark.parametrize("text,intent,member,rupees", TOLERANT)
def test_tolerant_phrasings(ledger, text, intent, member, rupees):
    res = NameResolver([MemberRef(m["member_id"], m["names"], m["aliases"]) for m in ledger.members()])
    it = parse(text, "hi-IN", res)
    assert it.intent == intent, it
    if intent == "RECORD_SAVING":
        assert it.entries == [{"member_id": member, "amount_paise": rupees * 100}]
    else:
        assert (it.member_id, it.amount_paise) == (member, rupees * 100)


def test_fuzzy_cash_keyword():
    from app.lang.names import NameResolver as NR
    it = parse("ನದದು ಎಣಿಕೆ ಮಾಡಿ", "kn-IN", NR([]))
    assert it.intent == "CASH_PROMPT"


def test_sandbox_groups_are_isolated():
    from app.conversation import Conversation
    from app.seed import seed
    from app.store.base import MemoryStore
    s = MemoryStore()
    seed(s)
    seed(s, group_id="sbx-aaaaaaaa")
    seed(s, group_id="sbx-bbbbbbbb")
    c = Conversation(s)
    a = bookkeeper(c, "hi-IN", group_id="sbx-aaaaaaaa")
    c.handle_keypad(a["session_id"], "1")
    c.handle_text(a["session_id"], "रेखा ने सौ रुपये बचत जमा किए")
    c.handle_keypad(a["session_id"], "1")
    assert len([t for t in Ledger(s, "sbx-aaaaaaaa").txns() if t["type"] == "SAVING"]) == 1
    assert not [t for t in Ledger(s, "sbx-bbbbbbbb").txns() if t["type"] == "SAVING"]
    assert Ledger(s, "sbx-bbbbbbbb").current_meeting() is None
    assert Ledger(s, "sbx-aaaaaaaa").verify_chain()["valid"] and Ledger(s, "sbx-bbbbbbbb").verify_chain()["valid"]


def test_meeting_start_does_not_assume_attendance(conv, ledger):
    st = bookkeeper(conv, "hi-IN")
    r = conv.handle_text(st["session_id"], "बैठक शुरू करो")
    m = ledger.current_meeting()
    assert m["attendance"] == "PENDING" and m["present"] == [] and "5 में से 5" not in r.display
    assert r.session["awaiting"] == "attendance"
    r = conv.handle_text(st["session_id"], "सब आए हैं")
    assert r.intent["intent"] == "ATTENDANCE" and r.state == "AWAITING_CONFIRMATION" and "5 में से 4" not in r.display and "5 में से 5" in r.display
    conv.handle_keypad(st["session_id"], "1")
    assert len(ledger.current_meeting()["present"]) == 5


def test_start_with_absentee_reads_back(conv, ledger):
    st = bookkeeper(conv, "hi-IN")
    r = conv.handle_text(st["session_id"], "बैठक शुरू करो, सुनीता आज नहीं आई")
    assert r.state == "AWAITING_CONFIRMATION" and "सुनीता" in r.display and "5 में से 4" in r.display
    conv.handle_keypad(st["session_id"], "0")                 # wrong -> asked again, nothing stored
    assert ledger.current_meeting()["attendance"] == "PENDING"
    r = conv.handle_text(st["session_id"], "सुनीता और गीता")
    assert r.state == "AWAITING_CONFIRMATION" and "5 में से 3" in r.display
    conv.handle_keypad(st["session_id"], "1")
    assert ledger.current_meeting()["absent"] == ["m02", "m03"]


def test_bulk_needs_attendance_first(conv, ledger):
    sid = meeting_session(conv, "hi-IN")
    r = conv.handle_text(sid, "बाकी सबने सौ-सौ जमा किए")
    assert r.state == "NEEDS_CLARIFICATION" and r.session["awaiting"] == "attendance"
    assert not [t for t in ledger.txns() if t["type"] == "SAVING"]


def test_payer_marked_present_before_attendance(conv, ledger):
    sid = meeting_session(conv, "hi-IN")
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    conv.handle_keypad(sid, "1")
    assert ledger.current_meeting()["present"] == ["m01"]
