import pytest

from app.engine.ledger import Ctx, EngineError, interest_on
from app.seed import GROUP_ID

from .conftest import meeting_session


def ctx(key=None):
    return Ctx(actor_id="test", source_language="hi-IN", idempotency_key=key)


def test_interest_integer_round_half_up():
    assert interest_on(600000, 200) == 12000
    assert interest_on(12345, 200) == 247      # 246.9 -> 247
    assert interest_on(25, 200) == 1           # 0.5 -> 1


def test_floats_are_rejected(ledger):
    m = ledger.start_meeting(ctx())
    with pytest.raises(EngineError):
        ledger.record_savings([("m01", 100.0)], ctx(), m["meeting_id"])  # type: ignore[list-item]


def test_idempotent_commit(ledger):
    m = ledger.start_meeting(ctx())
    ledger.record_savings([("m01", 10000)], ctx("k1"), m["meeting_id"])
    with pytest.raises(EngineError) as e:
        ledger.record_savings([("m01", 10000)], ctx("k1"), m["meeting_id"])
    assert e.value.code == "duplicate"
    assert len([t for t in ledger.txns() if t["type"] == "SAVING"]) == 1


def test_double_yes_does_not_double_write(conv, ledger):
    sid = meeting_session(conv)
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    conv.handle_keypad(sid, "1")
    r = conv.handle_keypad(sid, "1")
    assert len([t for t in ledger.txns() if t["type"] == "SAVING"]) == 1
    assert r.state != "AWAITING_CONFIRMATION"


def test_correction_after_commit_reverses_not_edits(conv, ledger):
    sid = meeting_session(conv)
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    conv.handle_keypad(sid, "1")
    conv.handle_text(sid, "गलती, रेखा ने अस्सी दिए")
    conv.handle_keypad(sid, "1")
    types = [(t["type"], t["amount_paise"]) for t in ledger.txns() if t["type"] in ("SAVING", "REVERSAL")]
    assert ("SAVING", 10000) in types and ("REVERSAL", 10000) in types and ("SAVING", 8000) in types
    assert ledger.member_savings("m01") == 240000 + 8000


def test_loan_limits_and_liquidity(ledger):
    m = ledger.start_meeting(ctx())
    assert ledger.check_loan("m03", 100000, 10).reason == "existing"
    assert ledger.check_loan("m01", 800000, 10).reason == "limit"           # > 3x savings (₹7,200)
    chk = ledger.check_loan("m01", 500000, 10)
    assert chk.ok and chk.emi_paise == 60000
    loan = ledger.request_loan("m01", 500000, 10, "business", ctx(), m["meeting_id"])
    ledger.decide_loan(loan["loan_id"], True, ctx(), m["meeting_id"])
    assert ledger.cash_on_hand() == 1500000 - 500000


def test_cash_reconciliation_never_changes_ledger(ledger):
    m = ledger.start_meeting(ctx())
    ledger.record_savings([("m01", 10000)], ctx(), m["meeting_id"])
    before = ledger.txns()
    r1 = ledger.record_cash_count(m["meeting_id"], 1500000, ctx())
    assert r1["status"] == "RECOUNT_REQUESTED" and r1["diff_paise"] == -10000
    r2 = ledger.record_cash_count(m["meeting_id"], 1500000, ctx())
    assert r2["status"] == "EXCEPTION"
    assert ledger.txns() == before
    r3 = ledger.record_cash_count(m["meeting_id"], 1510000, ctx())
    assert r3["status"] == "MATCHED"


def test_audit_chain_detects_tampering(store, ledger):
    m = ledger.start_meeting(ctx())
    ledger.record_savings([("m01", 10000)], ctx(), m["meeting_id"])
    assert ledger.verify_chain()["valid"]
    ev = ledger.audit_events()[2]
    ev["payload"] = {"tampered": True}
    store.put(ev)
    v = ledger.verify_chain()
    assert not v["valid"] and v["broken_at"] == ev["seq"]


def test_meeting_seal(conv, ledger):
    sid = meeting_session(conv)
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    conv.handle_keypad(sid, "1")
    conv.handle_text(sid, "बैठक बंद करो")
    r = conv.handle_keypad(sid, "1")
    m = [x for x in ledger.meetings() if x["meeting_id"].startswith("mtg_2")][-1]
    assert m["status"] == "CLOSED" and len(m["receipt"]) == 8 and m["receipt"].isdigit()
    assert m["receipt"] in r.display


def test_member_privacy(conv):
    st, _ = conv.create("member", "hi-IN")
    for k in "1001":
        conv.handle_keypad(st["session_id"], k)
    r = conv.handle_text(st["session_id"], "गीता का बैलेंस बताओ")
    assert r.state == "REJECTED"
    assert not r.cards or r.cards[0].get("member_id") != "m02"


def test_call_language_is_fixed_for_the_whole_call(conv):
    """The language is chosen before dialling; asking to switch mid-call changes nothing."""
    st, _ = conv.create("member", "hi-IN")
    for k in "1001":
        conv.handle_keypad(st["session_id"], k)
    r = conv.handle_text(st["session_id"], "తెలుగులో మాట్లాడండి")
    assert r.language == "hi-IN" and r.session["member_id"] == "m01" and r.intent["intent"] != "SWITCH_LANGUAGE"


def test_wrong_pin(conv):
    st, _ = conv.create("member", "hi-IN")
    for k in "9999":
        r = conv.handle_keypad(st["session_id"], k)
    assert r.state != "AUTHENTICATED"


def test_cross_group_isolation(store):
    from app.engine.ledger import Ledger
    other = Ledger(store, "other-group")
    with pytest.raises(EngineError):
        other.group()
    assert other.txns() == [] and other.members() == []


def test_unknown_member_not_invented(conv, ledger):
    sid = meeting_session(conv)
    r = conv.handle_text(sid, "सीमा ने सौ रुपये बचत जमा किए")
    assert r.state == "NEEDS_CLARIFICATION"
    assert not [t for t in ledger.txns() if t["type"] == "SAVING"]


def test_keypad_confirmation_language_independent(conv, ledger):
    sid = meeting_session(conv, "ta-IN")
    conv.handle_text(sid, "ரேகா நூறு ரூபாய் சேமிப்பாக செலுத்தினார்", {"locale": "ta-IN"})
    r = conv.handle_keypad(sid, "1")
    assert r.state == "COMMITTED"
    assert [t["amount_paise"] for t in ledger.txns() if t["type"] == "SAVING"] == [10000]


def test_keypad_zero_rejects_and_keeps_meeting_open(conv, ledger):
    sid = meeting_session(conv)
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    r = conv.handle_keypad(sid, "0")
    assert r.state == "REJECTED" and not [t for t in ledger.txns() if t["type"] == "SAVING"]
    assert ledger.current_meeting() is not None
    conv.handle_text(sid, "रेखा ने डेढ़ सौ रुपये बचत जमा किए")       # re-say the entry
    conv.handle_keypad(sid, "1")
    assert [t["amount_paise"] for t in ledger.txns() if t["type"] == "SAVING"] == [15000]


def test_spoken_yes_never_commits(conv, ledger):
    sid = meeting_session(conv)
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    for word in ("हाँ", "yes", "ok", "मंज़ूर"):
        r = conv.handle_text(sid, word)
        assert r.state == "AWAITING_CONFIRMATION"
    assert not [t for t in ledger.txns() if t["type"] == "SAVING"]
    assert "1" in r.display and "0" in r.display


def test_other_keys_reread_proposal(conv, ledger):
    sid = meeting_session(conv)
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    r = conv.handle_keypad(sid, "5")
    assert r.state == "AWAITING_CONFIRMATION" and "₹100" in r.display


def test_member_menu_loan_and_recent(conv):
    st, _ = conv.create("member", "en-IN")
    for k in "1003":                                   # Sunita: running loan
        r = conv.handle_keypad(st["session_id"], k)
    assert "Press" in r.display
    r = conv.handle_keypad(st["session_id"], "3")
    assert r.cards[0]["type"] == "loan_detail" and r.cards[0]["loan_outstanding_paise"] == 600000
    assert "2 percent" in r.display
    r = conv.handle_keypad(st["session_id"], "4")
    assert r.cards[0]["type"] == "recent" and r.cards[0]["items"][0]["amount_paise"] == 260000


def test_english_versions_and_gloss(conv):
    sid = meeting_session(conv, "kn-IN")
    r = conv.handle_text(sid, "ರೇಖಾ ನೂರು ರೂಪಾಯಿ ಉಳಿತಾಯ ಜಮಾ ಮಾಡಿದರು", {"locale": "kn-IN"})
    assert r.display_en.startswith("Rekha deposits ₹100 as savings.")
    assert r.understood_en == "Savings · Rekha ₹100"


def test_session_resumes_after_reload(store):
    """Browser refresh: a new Conversation object (new process) sees the same pending state."""
    from app.conversation import Conversation
    c1 = Conversation(store)
    sid = meeting_session(c1)
    c1.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    c2 = Conversation(store)
    r = c2.handle_keypad(sid, "1")
    assert r.state == "COMMITTED"


def test_bare_amount_is_cash_count_in_meeting(conv, ledger):
    sid = meeting_session(conv, "kn-IN")
    r = conv.handle_text(sid, "ಹದಿನೈದು ಸಾವಿರ ರೂಪಾಯಿ", {"locale": "kn-IN"})
    assert r.cards[0]["type"] == "reconciliation" and r.cards[0]["status"] == "MATCHED"  # fresh meeting expects ₹15,000
    assert not [t for t in ledger.txns() if t["type"] == "SAVING"]


def test_bare_amount_during_confirmation_is_correction(conv):
    sid = meeting_session(conv)
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    r = conv.handle_text(sid, "डेढ़ सौ")
    assert r.cards[0]["entries"][0]["amount_paise"] == 15000



def test_member_savings_question_is_never_a_write(conv, ledger):
    """Regression from live testing: 'मेरे सेविंग्स के बारे में मुझे पूछना है' was parsed as RECORD_SAVING and refused."""
    st, _ = conv.create("member", "hi-IN")
    for k in "1001":
        conv.handle_keypad(st["session_id"], k)
    before = len(ledger.txns())
    r = conv.handle_text(st["session_id"], "मेरे सेविंग्स के बारे में मुझे पूछना है")
    assert r.cards and r.cards[0]["type"] == "balance" and r.cards[0]["savings_paise"] == 240000
    assert "और कुछ जानना है" in r.display                       # conversational follow-up
    r = conv.handle_text(st["session_id"], "और मेरा कर्ज़?")
    assert r.intent["intent"] == "MEMBER_LOAN"
    r = conv.handle_text(st["session_id"], "पिछली प्रविष्टियाँ बताओ")
    assert r.cards[0]["type"] == "recent"
    r = conv.handle_text(st["session_id"], "आज मौसम अच्छा है")
    assert r.state == "NEEDS_CLARIFICATION" and "2" in r.display  # tells her what she can ask
    r = conv.handle_text(st["session_id"], "गीता की बचत कितनी है")
    assert r.state == "REJECTED"
    assert len(ledger.txns()) == before
    r = conv.handle_text(st["session_id"], "धन्यवाद")
    assert r.state == "ENDED"


def test_bookkeeper_gets_next_step_prompts(conv):
    sid = meeting_session(conv)
    conv.handle_text(sid, "सब आए हैं")
    r = conv.handle_keypad(sid, "1")
    assert "अब बचत बोलिए" in r.display
    conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    r = conv.handle_keypad(sid, "1")
    assert "अगली बचत" in r.display
    r = conv.handle_text(sid, "आज मौसम अच्छा है")
    assert "नकद गिनती" in r.display                           # contextual help, not a bare 'say again'


def test_self_hosted_llm_fallback_is_guarded(conv, ledger, monkeypatch):
    """Free phrasing the lexicon misses goes to the self-hosted model; its answer is held to the guards."""
    from app.nlu import local_llm
    import json as _json

    replies = {}

    class FakeResp:
        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": _json.dumps(self.body)}}]}

    def fake_post(url, timeout, json):
        return FakeResp(replies["next"])

    monkeypatch.setattr(local_llm, "URL", "http://fake")
    monkeypatch.setattr(local_llm.httpx, "post", fake_post)
    monkeypatch.setitem(local_llm._state, "available", None)
    sid = meeting_session(conv)
    conv.handle_text(sid, "सब आए हैं")
    conv.handle_keypad(sid, "1")
    for t in ["चलो आज का काम यहीं ख़त्म करते हैं", "मीना को दुकान के लिए कुछ चाहिए", "आज बारिश बहुत हो रही है"]:
        from app.nlu.intent import parse
        from app.lang.names import NameResolver
        assert parse(t, "hi-IN", NameResolver([]), None).intent == "UNKNOWN"      # lexicon can't; the model gets them
    before = len(ledger.txns())
    # 1) a paraphrase the lexicon misses -> the model's intent is used (closing still needs keypad 1)
    replies["next"] = {"intent": "CLOSE_MEETING"}
    r = conv.handle_text(sid, "चलो आज का काम यहीं ख़त्म करते हैं")
    assert r.intent["provider"].startswith("self-hosted") and r.intent["intent"] == "CLOSE_MEETING"
    assert r.state == "AWAITING_CONFIRMATION"
    conv.handle_keypad(sid, "0")
    # 2) the model invents an amount nobody said -> rejected, asks for the amount
    replies["next"] = {"intent": "LOAN_REQUEST", "member": "Meena", "amount_rupees": 5000}
    r = conv.handle_text(sid, "मीना को दुकान के लिए कुछ चाहिए")
    assert r.state == "NEEDS_CLARIFICATION" and r.intent["clarification"] == "ask_amount"
    # 3) the model guesses a member that doesn't exist on off-topic speech -> not understood, contextual help
    replies["next"] = {"intent": "BALANCE", "member": "everyone"}
    r = conv.handle_text(sid, "आज बारिश बहुत हो रही है")
    assert r.state == "NEEDS_CLARIFICATION" and "नकद गिनती" in r.display
    assert len(ledger.txns()) == before


def test_self_hosted_guard_unit():
    from app.nlu.local_llm import guard
    roster = [{"member_id": "m05", "all_names": ["Lakshmi", "लक्ष्मी"]}, {"member_id": "m01", "all_names": ["Rekha", "रेखा"]}]
    g = guard({"intent": "RECORD_SAVING", "entries": [{"member": "Laxmi", "amount_rupees": 200}]}, roster, [20000])
    assert g["entries"] == [{"member_id": "m05", "amount_paise": 20000}]
    g = guard({"intent": "RECORD_SAVING", "entries": [{"member": "Rekha", "amount_rupees": 2000}]}, roster, [10000])
    assert g["requires_clarification"] and g["clarification"] == "ask_amount" and not g["entries"]
    assert guard({"intent": "RECORD_REPAYMENT", "member": "Kamala", "amount_rupees": 100}, roster, [10000])["requires_clarification"]
    assert guard({"intent": "CASH_COUNT"}, roster, [])["intent"] == "UNKNOWN"
    assert guard({"intent": "DELETE_EVERYTHING"}, roster, [])["intent"] == "UNKNOWN"


def test_bookkeeper_call_needs_the_pin(conv, ledger):
    """A 999 call in the bookkeeper role reaches the group only after the 5-digit PIN (12345)."""
    st, _ = conv.create("meeting", "hi-IN")
    sid = st["session_id"]
    g = conv.greeting(st)
    assert st["state"] == "CONNECTED" and "दुर्गा" not in g.display and "पाँच अंकों" in g.display
    # speaking before the PIN does nothing: no meeting, no group details, no AI call
    r = conv.handle_text(sid, "बैठक शुरू करो")
    assert r.state == "CONNECTED" and ledger.current_meeting() is None and "पिन" in r.display
    r = conv.handle_keypad(sid, "1")                  # '1' is a PIN digit here, not "start meeting"
    assert r.cards == [{"type": "pin_progress", "digits": 1, "total": 5}] and ledger.current_meeting() is None
    for k in "2399":                                  # 12399: wrong
        r = conv.handle_keypad(sid, k)
    assert r.state == "CONNECTED" and "पिन सही नहीं" in r.display and r.session["awaiting"] == "pin"
    before = len(ledger.txns())
    r = conv.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए")
    assert r.state == "CONNECTED" and r.session["pending"] is None and len(ledger.txns()) == before
    for k in "1001":                                  # a member's PIN does not open the bookkeeper line
        r = conv.handle_keypad(sid, k)
    assert r.session["awaiting"] == "pin"
    conv.handle_keypad(sid, "1")                      # completes 5 digits "10011" -> wrong, buffer resets
    for k in "12345":
        r = conv.handle_keypad(sid, k)
    assert r.state == "AUTHENTICATED" and "दुर्गा महिला समूह" in r.display
    assert r.session["awaiting"] is None
    r = conv.handle_text(sid, "बैठक शुरू करो")
    assert r.intent["intent"] == "START_MEETING" and ledger.current_meeting() is not None


def test_bookkeeper_pin_digits_are_never_logged(conv, store):
    st, _ = conv.create("meeting", "hi-IN")
    for k in "12345":
        conv.handle_keypad(st["session_id"], k)
    turns = [i for i in store.query(f"SESSION#{st['session_id']}", "TURN#")]
    assert turns and all("12345" not in str(t) and "[keypad 1]" not in str(t) for t in turns)


def test_member_pin_still_four_digits(conv):
    st, _ = conv.create("member", "hi-IN")
    for k in "1005":
        r = conv.handle_keypad(st["session_id"], k)
    assert r.state == "AUTHENTICATED" and r.session["member_id"] == "m05"
