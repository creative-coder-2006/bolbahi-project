"""Conversation State Manager.

Every financial action follows:
  CONNECTED -> AUTHENTICATED -> INTENT_CAPTURED -> VALIDATING -> READ_BACK
            -> AWAITING_CONFIRMATION -> COMMITTED
with NEEDS_CLARIFICATION / REJECTED / CORRECTION_REQUESTED / RECOVERABLE_ERROR.

Session state is persisted after every turn, so a browser refresh or a dropped
socket resumes exactly where it was. The response language is an explicit
session property: language detection informs recognition but can never change
member identity, permissions or financial context.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass, field

from .engine.ledger import Ctx, EngineError, Ledger, now_iso
from .lang import registry
from .lang.names import MemberRef, NameResolver
from .lang.numbers import format_inr, speak_amount, to_words
from .nlu import bedrock, local_llm
from .nlu.intent import Intent, parse
from .voice import translate
from .seed import GROUP_ID, pin_hash
from .store.base import Store

MAX_SINGLE_AMOUNT = 100_000 * 100  # ₹1,00,000 sanity ceiling for a single voice entry


@dataclass
class Amount:
    paise: int


@dataclass
class Name:
    """Member reference, rendered in the target language's script at render time."""
    member_id: str


@dataclass
class Names:
    member_ids: list


@dataclass
class GroupName:
    pass


@dataclass
class Purpose:
    key: str


@dataclass
class Txns:
    items: list          # [(type, paise)]


@dataclass
class Spell:
    """A code (receipt number) that is spoken character by character."""
    text: str


@dataclass
class Reply:
    key: str
    params: dict = field(default_factory=dict)


@dataclass
class TurnResult:
    display: str
    speech: str
    language: str
    state: str
    trail: list
    cards: list
    intent: dict | None
    session: dict
    display_en: str | None = None
    understood_en: str | None = None
    speech_parts: list = field(default_factory=list)


class Conversation:
    def __init__(self, store: Store):
        self.s = store

    # ------------------------------------------------------------ session lifecycle
    def create(self, mode: str, language: str, group_id: str = GROUP_ID) -> tuple[dict, str]:
        if language not in registry.LOCALES:
            raise ValueError("unsupported language")
        sid = f"ses_{uuid.uuid4().hex[:16]}"
        token = secrets.token_urlsafe(24)
        st = {"PK": f"SESSION#{sid}", "SK": "STATE", "session_id": sid,
              "token_hash": hashlib.sha256(token.encode()).hexdigest(), "mode": mode, "group_id": group_id,
              "language": language, "detected_language": None,
              "language_history": [{"to": language, "at": now_iso(), "via": "onboarding"}],
              "state": "CONNECTED" if mode == "member" else "AUTHENTICATED",
              "actor_id": "sec_durga" if mode != "member" else None, "member_id": None, "pending": None,
              "awaiting": "pin" if mode == "member" else None, "pin_attempts": 0, "keypad_buffer": "",
              "last_commit": None, "turns": 0, "created_at": now_iso(), "started_at": now_iso(), "ended_at": None}
        self.s.put(st)
        return st, token

    def load(self, sid: str, token: str | None = None) -> dict:
        st = self.s.get(f"SESSION#{sid}", "STATE")
        if not st:
            raise KeyError("session not found")
        if token is not None and hashlib.sha256(token.encode()).hexdigest() != st["token_hash"]:
            raise PermissionError("bad session token")
        return st

    def public(self, st: dict) -> dict:
        return {k: st.get(k) for k in ("session_id", "mode", "group_id", "language", "detected_language",
                                       "language_history", "state", "member_id", "awaiting", "turns")} | {
            "pending": (st.get("pending") or {}).get("kind")}

    def greeting(self, st: dict) -> TurnResult:
        led = Ledger(self.s, st["group_id"])
        g = led.group()
        key = "greet_member" if st["mode"] == "member" else "greet_meeting"
        return self._result(st, [Reply(key, {"group": GroupName()})], ["CONNECTED"], [], None)

    # ------------------------------------------------------------ rendering
    def _member_name(self, led: Ledger, mid: str, lang: str) -> str:
        return led.member(mid)["names"][lang]

    def render(self, lang: str, replies: list[Reply], led: Ledger) -> tuple[str, str]:
        pack = registry.get(lang)
        disp, speech = [], []
        for r in replies:
            tmpl = pack.message(r.key)
            dp, sp = {}, {}
            for k, v in r.params.items():
                if isinstance(v, Name):
                    dp[k] = sp[k] = led.member(v.member_id)["names"][lang]
                elif isinstance(v, Names):
                    dp[k] = sp[k] = ", ".join(led.member(x)["names"][lang] for x in v.member_ids) or "—"
                elif isinstance(v, GroupName):
                    dp[k] = sp[k] = led.group()["names"][lang]
                elif isinstance(v, Purpose):
                    dp[k] = sp[k] = pack.purpose_name(v.key)
                elif isinstance(v, Txns):
                    dp[k] = ", ".join(f"{pack.message('txn_' + t)} {format_inr(a)}" for t, a in v.items)
                    sp[k] = ", ".join(f"{pack.message('txn_' + t)} {speak_amount(a, lang)}" for t, a in v.items)
                elif isinstance(v, Amount):
                    dp[k], sp[k] = format_inr(v.paise), speak_amount(v.paise, lang)
                elif isinstance(v, Reply):
                    d, s = self.render(lang, [v], led)
                    dp[k], sp[k] = d, s
                elif isinstance(v, bool):
                    dp[k] = sp[k] = str(v)
                elif isinstance(v, int):
                    # counts / months are spoken as words so every TTS engine can read them
                    dp[k], sp[k] = str(v), to_words(v, lang)
                elif isinstance(v, Spell):
                    dp[k] = v.text
                    sp[k] = " ".join(to_words(int(ch), lang) if ch.isdigit() else ch for ch in v.text)
                else:
                    dp[k] = sp[k] = str(v)
            disp.append(tmpl.format(**dp))
            speech.append(tmpl.format(**sp))
        return " ".join(disp), " ".join(speech)

    def _result(self, st, replies, trail, cards, intent: Intent | None) -> TurnResult:
        led = Ledger(self.s, st["group_id"])
        st["updated_at"] = now_iso()
        st.setdefault("ui_mode", None)
        self.s.put(st)
        d, s = self.render(st["language"], replies, led)
        d_en = self.render("en-IN", replies, led)[0] if st["language"] != "en-IN" and replies else None
        und = gloss(intent, led) if intent else None
        if st.get("_turn_key"):
            row = self.s.get(f"SESSION#{st['session_id']}", st["_turn_key"])
            if row:
                row.update(reply=d, reply_en=d_en, understood_en=und, state=st["state"], trail=trail)
                self.s.put(row)
            st.pop("_turn_key", None)
            self.s.put(st)
        parts = []
        for r in replies:    # sentence-sized chunks: the browser plays chunk 1 while chunk 2 is synthesised
            parts += speech_chunks(self.render(st["language"], [r], led)[1])
        return TurnResult(d, s, st["language"], st["state"], trail, cards,
                          intent.to_dict() if intent else None, self.public(st), d_en, und, parts)

    # ------------------------------------------------------------ transcripts
    def _log_turn(self, st, original: str, intent: Intent | None, asr: dict | None) -> str:
        st["turns"] = st.get("turns", 0) + 1
        tid = f"tr_{st['session_id'][4:12]}_{st['turns']}"
        sk = f"TURN#{now_iso()}#{st['turns']:04d}"
        src = (asr or {}).get("locale") or st["language"]
        is_key = (asr or {}).get("channel") == "keypad"
        self.s.put({"PK": f"SESSION#{st['session_id']}", "SK": sk,
                    "transcript_id": tid, "session_id": st["session_id"], "original_text": original,
                    "channel": "keypad" if is_key else (asr or {}).get("channel", "voice"),
                    "translation_en": None if (is_key or (asr or {}).get("defer_translation")) else translate.to_english(original, src),
                    "normalised_text": intent.transcript_normalised if intent else None,
                    "detected_locale": None if is_key else src, "confidence": (asr or {}).get("confidence"),
                    "asr_mode": (asr or {}).get("mode"),
                    "response_language": st["language"], "intent": intent.intent if intent else None,
                    "nlu_provider": intent.provider if intent else None, "timestamp": now_iso()})
        st["_turn_key"] = sk
        st["last_turn_sk"] = sk
        return tid

    def set_turn_translation(self, sid: str, translation: str | None) -> None:
        """Attach a translation computed in parallel with the turn (keeps translation off the critical path)."""
        st = self.load(sid)
        sk = st.get("last_turn_sk")
        row = self.s.get(f"SESSION#{sid}", sk) if sk else None
        if row is not None and translation:
            row["translation_en"] = translation
            self.s.put(row)

    # ------------------------------------------------------------ main entry points
    def handle_text(self, sid: str, text: str, asr: dict | None = None, token: str | None = None) -> TurnResult:
        st = self.load(sid, token)
        led = Ledger(self.s, st["group_id"])
        asr = asr or {}
        if asr.get("locale"):
            st["detected_language"] = asr["locale"]
        resolver = NameResolver([MemberRef(m["member_id"], m["names"], m.get("aliases", [])) for m in led.members()])
        context = "confirm" if st.get("pending") else st.get("awaiting")   # a pending confirmation wins
        if st.get("pending") and st["pending"]["kind"] == "LOAN_VOTE":
            context = "loan_vote"
        intent = parse(text, asr.get("locale") or st["language"], resolver, context)
        if intent.intent == "UNKNOWN" or intent.confidence < 0.6:
            intent = self._llm_assist(intent, led) or intent
        tref = self._log_turn(st, text, intent, asr)
        trail = ["INTENT_CAPTURED"]
        low_lang_conf = asr.get("confidence") is not None and asr["confidence"] < 0.35
        if intent.intent == "UNKNOWN" and low_lang_conf:
            st["state"] = "NEEDS_CLARIFICATION"
            return self._result(st, [Reply("language_unclear")], trail + ["NEEDS_CLARIFICATION"], [], intent)
        ctx = Ctx(actor_id=st.get("actor_id") or st.get("member_id") or "anonymous",
                  source_language=asr.get("locale") or st["language"], transcript_ref=tref, session_id=sid)
        try:
            return self._dispatch(st, led, intent, ctx, trail)
        except EngineError as e:
            return self._engine_error(st, led, e, intent, trail)

    def understands(self, sid: str, text: str, locale: str | None) -> bool:
        """Side-effect-free check used to arbitrate between ASR hypotheses."""
        st = self.load(sid)
        led = Ledger(self.s, st["group_id"])
        resolver = NameResolver([MemberRef(m["member_id"], m["names"], m.get("aliases", [])) for m in led.members()])
        context = "confirm" if st.get("pending") else st.get("awaiting")   # a pending confirmation wins
        if st.get("pending") and st["pending"]["kind"] == "LOAN_VOTE":
            context = "loan_vote"
        it = parse(text, locale or st["language"], resolver, context)
        return it.intent != "UNKNOWN" and it.clarification != "ask_repeat"

    def handle_keypad(self, sid: str, key: str, token: str | None = None) -> TurnResult:
        st = self.load(sid, token)
        led = Ledger(self.s, st["group_id"])
        ctx = Ctx(actor_id=st.get("actor_id") or st.get("member_id") or "anonymous", source_language="keypad",
                  session_id=sid)
        trail = ["KEYPAD"]
        buf = st.get("keypad_buffer", "")
        shown = "•" if st.get("awaiting") == "pin" else key      # never log PIN digits
        self._log_turn(st, f"[keypad {shown}]", None, {"channel": "keypad"})
        try:
            if st.get("awaiting") == "pin":
                if key.isdigit():
                    buf += key
                    st["keypad_buffer"] = buf
                    if len(buf) < 4:
                        return self._result(st, [], trail, [{"type": "pin_progress", "digits": len(buf)}], None)
                    st["keypad_buffer"] = ""
                    return self._pin(st, led, buf, trail)
                return self._result(st, [Reply("greet_member", {})], trail, [], None)
            if st.get("awaiting") == "amount_keypad":
                if key.isdigit():
                    st["keypad_buffer"] = buf + key
                    return self._result(st, [], trail, [{"type": "keypad_amount", "value": st["keypad_buffer"]}], None)
                if key == "#" and buf:
                    st["keypad_buffer"], st["awaiting"] = "", None
                    fake = Intent("CORRECTION", "keypad", buf, buf, amount_paise=int(buf) * 100)
                    return self._correct(st, led, fake, ctx, trail)
                st["keypad_buffer"] = ""
                return self._result(st, [Reply("ask_amount")], trail, [], None)
            if st.get("pending"):
                # Confirmation is keypad-only: 1 = yes, 0 = no. Every other key re-reads the proposal.
                if key == "1":
                    return self._confirm(st, led, ctx, trail + ["KEYPAD_CONFIRMED"], approve=True)
                if key == "0":
                    return self._confirm(st, led, ctx, trail + ["KEYPAD_REJECTED"], approve=False)
                return self._readback(st, led, trail, None)
            if st["mode"] == "member":
                if not st.get("member_id"):
                    return self._result(st, [Reply("greet_member")], trail, [], None)
                if key == "2":
                    return self._balance(st, led, st["member_id"], trail, None)
                if key == "3":
                    return self._loan_detail(st, led, st["member_id"], trail, None)
                if key == "4":
                    return self._recent(st, led, st["member_id"], trail, None)
                return self._result(st, [Reply("member_help", KEYS)], trail, [], None)
            menu = {"1": "START_MEETING" if not led.current_meeting() else "SUMMARY",
                    "4": "SUMMARY", "5": "GROUP_STATUS", "0": "HELP"}
            name = menu.get(key)
            if not name:
                return self._result(st, [Reply("help")], trail, [], None)
            it = Intent(name, "keypad", f"[keypad {key}]", f"[keypad {key}]", confidence=1.0, provider="keypad")
            return self._dispatch(st, led, it, ctx, trail)
        except EngineError as e:
            return self._engine_error(st, led, e, None, trail)

    def set_language(self, sid: str, locale: str, via: str = "selector", token: str | None = None) -> TurnResult:
        st = self.load(sid, token)
        led = Ledger(self.s, st["group_id"])
        return self._switch_language(st, led, locale, via, ["LANGUAGE_SWITCH"], None)

    # ------------------------------------------------------------ helpers
    def _llm_assist(self, intent: Intent, led: Ledger) -> Intent | None:
        """Bedrock if the account has it; else the self-hosted open model (English via Amazon Translate)."""
        members = led.members()
        roster = [{"member_id": m["member_id"], "all_names": sorted(set(m["names"].values()) | set(m.get("aliases", [])))}
                  for m in members]
        out = bedrock.extract(intent.transcript_original, intent.source_language, roster, intent.numbers)
        provider = f"bedrock:{bedrock.MODEL_ID}"
        if out is None and local_llm.URL:
            for r, m in zip(roster, members):
                r["label"] = f"{m['names'].get('en-IN') or r['all_names'][0]} ({m['names'].get('hi-IN', '')})"
            english = translate.to_english(intent.transcript_original, intent.source_language)
            out = local_llm.extract(intent.transcript_original, english, roster, intent.numbers)
            provider = f"self-hosted:{local_llm.MODEL_ID}"
        if not out or out["intent"] == "UNKNOWN":
            return None
        it = Intent(out["intent"], intent.source_language, intent.transcript_original, intent.transcript_normalised,
                    entries=out.get("entries", []), member_id=out.get("member_id"),
                    amount_paise=out.get("amount_paise"), months=out.get("months"),
                    target_language=out.get("target_language"), confidence=0.7,
                    requires_clarification=out.get("requires_clarification", False),
                    absent=out.get("absent", []), clarification=out.get("clarification"), numbers=intent.numbers,
                    provider=provider)
        if it.intent == "RECORD_SAVING" and not it.entries and it.member_id and it.amount_paise:
            it.entries = [{"member_id": it.member_id, "amount_paise": it.amount_paise}]
        return it

    def _switch_language(self, st, led, locale, via, trail, intent):
        if locale not in registry.LOCALES:
            return self._result(st, [Reply("language_unclear")], trail, [], intent)
        prev = st["language"]
        st["language"] = locale
        st["language_history"] = (st.get("language_history") or []) + [{"from": prev, "to": locale, "at": now_iso(), "via": via}]
        replies = [Reply("lang_switched")]
        cards = [{"type": "language", "from": prev, "to": locale}]
        # The workflow survives the switch: re-read any pending confirmation in the new language.
        if st.get("pending"):
            replies += self._readback_replies(st, led)
        return self._result(st, replies, trail + ["LANGUAGE_SWITCHED"], cards, intent)

    def _engine_error(self, st, led, e: EngineError, intent, trail):
        st["state"] = "REJECTED" if e.code in ("loan_denied", "no_loan") else "RECOVERABLE_ERROR"
        mapping = {"no_meeting": Reply("help_no_meeting"), "meeting_exists": Reply("meeting_exists"),
                   "duplicate": Reply("duplicate"), "invalid_amount": Reply("ask_amount"),
                   "overpayment": Reply("ask_amount"), "unknown_member": Reply("ask_member")}
        if e.code == "no_loan":
            r = Reply("no_loan", {"name": Name(e.info["member_id"])})
        elif e.code == "loan_denied":
            r = self._denied(e.info.get("reason"), e.info.get("limit_paise"))
        else:
            r = mapping.get(e.code, Reply("ask_repeat"))
        if e.code == "duplicate":
            st["pending"], st["state"] = None, "COMMITTED"
        return self._result(st, [r], trail + [st["state"]], [{"type": "error", "code": e.code}], intent)

    def _denied(self, reason, limit):
        params = {"reason": Reply(f"reason_{reason}", {"limit": Amount(limit or 0)})}
        return Reply("loan_denied", params)

    def _require_meeting(self, led) -> dict:
        m = led.current_meeting()
        if not m:
            raise EngineError("no_meeting")
        return m

    def _pin(self, st, led, pin, trail):
        for m in led.members():
            if m["pin_hash"] == pin_hash(m["member_id"], pin):
                st.update(member_id=m["member_id"], actor_id=m["member_id"], state="AUTHENTICATED",
                          awaiting=None, pin_attempts=0)
                return self._result(st, [Reply("pin_ok", {"name": Name(m["member_id"])}), Reply("member_menu", KEYS)],
                                    trail + ["AUTHENTICATED"], [{"type": "auth", "member_id": m["member_id"]}], None)
        st["pin_attempts"] = st.get("pin_attempts", 0) + 1
        return self._result(st, [Reply("pin_bad")], trail + ["REJECTED"], [], None)

    # ------------------------------------------------------------ dispatch
    def _dispatch(self, st, led: Ledger, it: Intent, ctx: Ctx, trail: list) -> TurnResult:
        lang = st["language"]
        if it.intent == "SWITCH_LANGUAGE":
            return self._switch_language(st, led, it.target_language, "voice", trail, it)
        if it.intent == "GOODBYE":
            st["state"], st["ended_at"] = "ENDED", now_iso()
            return self._result(st, [Reply("goodbye")], trail + ["ENDED"], [], it)
        if it.intent == "HELP":
            return self._result(st, [Reply("help")], trail, [], it)

        if st["mode"] == "member":
            if not st.get("member_id"):
                if it.intent == "PIN":
                    return self._pin(st, led, it.member_id, trail)
                st["awaiting"] = "pin"
                return self._result(st, [Reply("greet_member")], trail + ["CONNECTED"], [], it)
            # A member's call is read-only: every question about savings, loans or entries is about HER OWN
            # account. Nothing is ever recorded here. Only naming another member is refused.
            if it.member_id and it.member_id != st["member_id"] and it.intent not in ("SWITCH_LANGUAGE",):
                st["state"] = "REJECTED"
                return self._result(st, [Reply("not_allowed"), Reply("member_help", KEYS)], trail + ["REJECTED"], [], it)
            m = it.matched
            if "history" in m:
                it.intent = "MEMBER_RECENT"
                return self._recent(st, led, st["member_id"], trail, it)
            if {"loan", "loan_request", "repayment"} & m.keys():
                it.intent = "MEMBER_LOAN"
                return self._loan_detail(st, led, st["member_id"], trail, it)
            if {"saving", "balance", "summary", "group_status"} & m.keys() or it.intent in (
                    "BALANCE", "RECORD_SAVING", "SUMMARY", "GROUP_STATUS"):
                it.intent = "MEMBER_SAVINGS"
                return self._balance(st, led, st["member_id"], trail, it)
            st["state"] = "NEEDS_CLARIFICATION"
            return self._result(st, [Reply("member_help", KEYS)], trail + ["NEEDS_CLARIFICATION"], [], it)

        # ---- secretary / meeting mode
        if it.intent in ("YES", "NO", "APPROVE", "REJECT") and st.get("pending"):
            # Spoken yes/no never commits anything: confirmation is on the keypad only.
            st["state"] = "AWAITING_CONFIRMATION"
            return self._result(st, [Reply("press_keypad", KEYS)], trail + ["AWAITING_CONFIRMATION"],
                                [self._pending_card(st, led)], it)
        if it.intent == "BARE_AMOUNT":
            # A bare amount means a corrected amount while a confirmation is pending, otherwise the
            # physical cash count during an open meeting (a count never changes the ledger).
            if st.get("pending"):
                it.intent = "CORRECTION"
            elif led.current_meeting():
                it.intent = "CASH_COUNT"
            else:
                st["state"] = "NEEDS_CLARIFICATION"
                return self._result(st, [Reply("ask_repeat")], trail + ["NEEDS_CLARIFICATION"], [], it)
        if it.intent == "CORRECTION":
            return self._correct(st, led, it, ctx, trail)
        if it.requires_clarification and it.intent not in ("UNKNOWN",):
            st["state"] = "NEEDS_CLARIFICATION"
            if it.clarification == "ambiguous_member":
                a, b = it.ambiguous
                return self._result(st, [Reply("ambiguous_member", {"a": Name(a), "b": Name(b)})],
                                    trail + ["NEEDS_CLARIFICATION"], [], it)
            if (it.clarification or "ask_repeat") == "ask_repeat":
                return self._result(st, [Reply("ask_repeat_short"), self._context_help(st, led)],
                                    trail + ["NEEDS_CLARIFICATION"], [], it)
            return self._result(st, [Reply(it.clarification)], trail + ["NEEDS_CLARIFICATION"], [], it)

        if it.intent == "START_MEETING":
            cur = led.current_meeting()
            if cur:
                st["meeting_id"] = cur["meeting_id"]
                if it.absent or it.matched.get("all_present"):
                    return self._propose_attendance(st, led, cur, it.absent, trail, it, [Reply("meeting_exists")])
                return self._result(st, [Reply("meeting_exists")], trail, [{"type": "meeting", **_mtg(cur)}], it)
            m = led.start_meeting(ctx)
            st["meeting_id"] = m["meeting_id"]
            if it.absent or it.matched.get("all_present"):     # "start the meeting, Sunita didn't come"
                return self._propose_attendance(st, led, m, it.absent, trail, it, [Reply("meeting_started")])
            st["state"], st["awaiting"] = "COMMITTED", "attendance"
            return self._result(st, [Reply("meeting_started"), Reply("ask_attendance")],
                                trail + ["VALIDATING", "COMMITTED"], [{"type": "meeting", **_mtg(m)}], it)
        if it.intent == "ATTENDANCE":
            m = self._require_meeting(led)
            if it.absent or it.matched.get("all_present"):
                return self._propose_attendance(st, led, m, it.absent, trail, it, [])
            st["awaiting"] = "attendance"
            return self._result(st, [Reply("ask_attendance")], trail, [{"type": "meeting", **_mtg(m)}], it)
        if it.intent == "RECORD_SAVING":
            m = self._require_meeting(led)
            if any(e["member_id"] == "*ELSE" for e in it.entries) and m.get("attendance") != "CONFIRMED":
                st["awaiting"], st["state"] = "attendance", "NEEDS_CLARIFICATION"
                return self._result(st, [Reply("ask_attendance")], trail + ["NEEDS_CLARIFICATION"], [], it)
            entries = self._expand_entries(led, m, it.entries)
            if not entries:
                return self._result(st, [Reply("ask_member")], trail + ["NEEDS_CLARIFICATION"], [], it)
            if any(e["amount_paise"] > MAX_SINGLE_AMOUNT for e in entries):
                return self._result(st, [Reply("ask_amount")], trail + ["NEEDS_CLARIFICATION"], [], it)
            st["pending"] = {"kind": "SAVING", "key": _key(), "entries": entries, "meeting_id": m["meeting_id"],
                             "transcript_ref": ctx.transcript_ref, "source_language": ctx.source_language}
            return self._readback(st, led, trail, it)
        if it.intent == "RECORD_REPAYMENT":
            m = self._require_meeting(led)
            b = led.preview_repayment(it.member_id, it.amount_paise, m["meeting_id"])
            st["pending"] = {"kind": "REPAYMENT", "key": _key(), "member_id": it.member_id,
                             "amount_paise": it.amount_paise, "meeting_id": m["meeting_id"], "breakdown": b.__dict__,
                             "transcript_ref": ctx.transcript_ref, "source_language": ctx.source_language}
            return self._readback(st, led, trail, it)
        if it.intent == "LOAN_REQUEST":
            m = self._require_meeting(led)
            chk = led.check_loan(it.member_id, it.amount_paise, it.months or 12)
            if not chk.ok:
                st["state"] = "REJECTED"
                return self._result(st, [self._denied(chk.reason, chk.limit_paise)], trail + ["VALIDATING", "REJECTED"],
                                    [{"type": "loan_check", "ok": False, "reason": chk.reason,
                                      "limit_paise": chk.limit_paise}], it)
            st["pending"] = {"kind": "LOAN_REQUEST", "key": _key(), "member_id": it.member_id,
                             "amount_paise": it.amount_paise, "months": it.months or 12,
                             "purpose": it.purpose or "other", "emi_paise": chk.emi_paise,
                             "meeting_id": m["meeting_id"], "transcript_ref": ctx.transcript_ref,
                             "source_language": ctx.source_language}
            return self._readback(st, led, trail, it)
        if it.intent == "CASH_PROMPT":
            self._require_meeting(led)
            st["awaiting"] = "cash"
            return self._result(st, [Reply("cash_ask")], trail, [], it)
        if it.intent == "CASH_COUNT":
            m = self._require_meeting(led)
            if it.amount_paise is None:
                st["awaiting"] = "cash"
                return self._result(st, [Reply("cash_ask")], trail, [], it)
            r = led.record_cash_count(m["meeting_id"], it.amount_paise, ctx)
            card = {"type": "reconciliation", **r}
            if r["status"] == "MATCHED":
                st["awaiting"] = None
                return self._result(st, [Reply("cash_ok", {"amount": Amount(r["actual_paise"])}), Reply("cash_ok_next")],
                                    trail + ["VALIDATING", "COMMITTED"], [card], it)
            if r["status"] == "RECOUNT_REQUESTED":
                st["awaiting"] = "cash"
                return self._result(st, [Reply("cash_mismatch", {"expected": Amount(r["expected_cash_paise"]),
                                                                  "actual": Amount(r["actual_paise"]),
                                                                  "diff": Amount(abs(r["diff_paise"]))})],
                                    trail + ["VALIDATING", "NEEDS_CLARIFICATION"], [card], it)
            st["awaiting"] = None
            return self._result(st, [Reply("cash_exception", {"diff": Amount(abs(r["diff_paise"]))})],
                                trail + ["VALIDATING", "COMMITTED"], [card], it)
        if it.intent == "SUMMARY":
            m = led.current_meeting()
            if not m:
                return self._group_status(st, led, trail, it)
            return self._result(st, [self._summary_reply(led, m)], trail, [{"type": "summary",
                                                                            **led.meeting_totals(m["meeting_id"])}], it)
        if it.intent == "CLOSE_MEETING":
            m = self._require_meeting(led)
            st["pending"] = {"kind": "CLOSE", "key": _key(), "meeting_id": m["meeting_id"]}
            return self._readback(st, led, trail, it)
        if it.intent == "BALANCE":
            if it.member_id:
                return self._balance(st, led, it.member_id, trail, it)
            return self._group_status(st, led, trail, it)
        if it.intent == "GROUP_STATUS":
            return self._group_status(st, led, trail, it)
        if it.intent in ("YES", "NO", "APPROVE", "REJECT"):
            return self._result(st, [Reply("help")], trail, [], it)
        st["state"] = "NEEDS_CLARIFICATION"
        return self._result(st, [Reply("ask_repeat_short"), self._context_help(st, led)], trail + ["NEEDS_CLARIFICATION"], [], it)

    def _context_help(self, st, led) -> Reply:
        """What the caller can say right now (used whenever BolBahi didn't understand)."""
        if st["mode"] == "member":
            return Reply("member_help", KEYS)
        if st.get("awaiting") == "attendance":
            return Reply("ask_attendance")
        if st.get("awaiting") == "cash":
            return Reply("cash_ask")
        return Reply("help_meeting") if led.current_meeting() else Reply("help_no_meeting")

    # ------------------------------------------------------------ workflow pieces
    def _propose_attendance(self, st, led, meeting, absent, trail, it, prefix):
        """Attendance is a recorded fact, so it is read back and confirmed on the keypad like any entry."""
        st["pending"] = {"kind": "ATTENDANCE", "key": _key(), "absent": sorted(set(absent or [])),
                         "meeting_id": meeting["meeting_id"]}
        st["awaiting"] = None
        st["state"] = "AWAITING_CONFIRMATION"
        replies = prefix + self._readback_replies(st, led) + [Reply("confirm_keys", KEYS)]
        return self._result(st, replies, trail + ["VALIDATING", "READ_BACK", "AWAITING_CONFIRMATION"],
                            [self._pending_card(st, led)], it)

    def _expand_entries(self, led, meeting, entries):
        """'*ELSE' -> members present at this meeting who were not named and have not already saved today."""
        named = {e["member_id"] for e in entries if e["member_id"] != "*ELSE"}
        already = {t.get("member_id") for t in led.txns()
                   if t.get("meeting_id") == meeting["meeting_id"] and t["type"] == "SAVING"}
        out = []
        for e in entries:
            if e["member_id"] == "*ELSE":
                for mid in meeting.get("present", []):
                    if mid not in named and mid not in already:
                        out.append({"member_id": mid, "amount_paise": e["amount_paise"]})
            else:
                out.append(e)
        return out

    def _readback_replies(self, st, led) -> list[Reply]:
        p, lang = st["pending"], st["language"]
        k = p["kind"]
        if k in ("SAVING", "CORRECT") and p.get("entries"):
            es = p["entries"]
            if len(es) == 1:
                return [Reply("rb_saving", {"name": Name(es[0]["member_id"]),
                                            "amount": Amount(es[0]["amount_paise"])})]
            return [Reply("rb_bulk", {"count": len(es), "amount": Amount(sum(e["amount_paise"] for e in es))})]
        if k in ("REPAYMENT", "CORRECT") and p.get("breakdown"):
            b = p["breakdown"]
            return [Reply("rb_repay", {"name": Name(p["member_id"]),
                                       "amount": Amount(b["amount_paise"]), "interest": Amount(b["interest_paise"]),
                                       "principal": Amount(b["principal_paise"]),
                                       "remaining": Amount(b["outstanding_after"])})]
        if k == "LOAN_REQUEST":
            return [Reply("rb_loan", {"name": Name(p["member_id"]),
                                      "amount": Amount(p["amount_paise"]), "months": p["months"],
                                      "purpose": Purpose(p["purpose"])})]
        if k == "LOAN_VOTE":
            return [Reply("loan_vote", KEYS)]
        if k == "CLOSE":
            m = led.s.get(led.pk, f"MEETING#{p['meeting_id']}")
            return [Reply("close_confirm", {"summary": self._summary_reply(led, m)})]
        if k == "ATTENDANCE":
            total = len(led.members())
            return [Reply("rb_attendance", {"present": total - len(p["absent"]), "total": total,
                                            "names": Names(p["absent"])})]
        return [Reply("ask_repeat")]

    def _pending_card(self, st, led):
        p = st["pending"]
        lang = st["language"]
        card = {"type": "confirmation", "kind": p["kind"]}
        if p.get("entries"):
            card["entries"] = [{"member_id": e["member_id"], "name": self._member_name(led, e["member_id"], lang),
                                "amount_paise": e["amount_paise"], "display": format_inr(e["amount_paise"])}
                               for e in p["entries"]]
            card["total_paise"] = sum(e["amount_paise"] for e in p["entries"])
        for k in ("member_id", "amount_paise", "months", "purpose", "breakdown", "emi_paise"):
            if p.get(k) is not None:
                card[k] = p[k]
        if p.get("member_id"):
            card["name"] = self._member_name(led, p["member_id"], lang)
        if p["kind"] == "ATTENDANCE":
            total = len(led.members())
            card["absent_names"] = [self._member_name(led, x, lang) for x in p["absent"]]
            card["present_count"], card["total"] = total - len(p["absent"]), total
        return card

    def _readback(self, st, led, trail, it):
        st["state"] = "AWAITING_CONFIRMATION"
        replies = self._readback_replies(st, led)
        if st["pending"]["kind"] != "LOAN_VOTE":
            replies.append(Reply("confirm_keys", KEYS))
        return self._result(st, replies, trail + ["VALIDATING", "READ_BACK",
                                                                          "AWAITING_CONFIRMATION"],
                            [self._pending_card(st, led)], it)

    def _confirm(self, st, led, ctx, trail, approve: bool, intent=None):
        p = st["pending"]
        lang = st["language"]
        ctx.idempotency_key = p.get("key")
        ctx.transcript_ref = p.get("transcript_ref") or ctx.transcript_ref
        if p.get("source_language"):
            ctx.source_language = p["source_language"]
        if not approve:
            if p["kind"] == "LOAN_VOTE":
                loan = led.decide_loan(p["loan_id"], False, ctx, p["meeting_id"])
                st["pending"], st["state"] = None, "COMMITTED"
                return self._result(st, [Reply("loan_rejected")], trail + ["COMMITTED"],
                                    [{"type": "loan", **_loan(loan)}], intent)
            was = p["kind"]
            st["pending"], st["state"] = None, "REJECTED"
            if was == "ATTENDANCE":
                st["awaiting"] = "attendance"
                return self._result(st, [Reply("ask_attendance")], trail + ["REJECTED"], [], intent)
            return self._result(st, [Reply("not_recorded")], trail + ["REJECTED"], [], intent)
        k = p["kind"]
        if k == "SAVING":
            txs = led.record_savings([(e["member_id"], e["amount_paise"]) for e in p["entries"]], ctx, p["meeting_id"])
            st["last_commit"] = {"kind": "SAVING", "txns": [{"txn_id": t["txn_id"], "member_id": t["member_id"],
                                                              "amount_paise": t["amount_paise"]} for t in txs]}
            cards = [{"type": "committed", "kind": "SAVING", "txns": [_tx(t) for t in txs]}]
            reply = [Reply("committed"), Reply("next_entry")]
        elif k == "REPAYMENT":
            tx, b = led.record_repayment(p["member_id"], p["amount_paise"], ctx, p["meeting_id"])
            st["last_commit"] = {"kind": "REPAYMENT", "txns": [{"txn_id": tx["txn_id"], "member_id": p["member_id"],
                                                                 "amount_paise": p["amount_paise"]}]}
            cards = [{"type": "committed", "kind": "REPAYMENT", "txns": [_tx(tx)]}]
            reply = [Reply("committed"), Reply("next_entry")]
        elif k == "LOAN_REQUEST":
            loan = led.request_loan(p["member_id"], p["amount_paise"], p["months"], p["purpose"], ctx, p["meeting_id"])
            st["pending"] = {"kind": "LOAN_VOTE", "key": _key(), "loan_id": loan["loan_id"],
                             "meeting_id": p["meeting_id"], "member_id": p["member_id"]}
            st["state"] = "AWAITING_CONFIRMATION"
            return self._result(st, [Reply("committed"), Reply("loan_vote", KEYS)], trail + ["COMMITTED", "AWAITING_CONFIRMATION"],
                                [{"type": "loan", **_loan(loan)}], intent)
        elif k == "LOAN_VOTE":
            loan = led.decide_loan(p["loan_id"], True, ctx, p["meeting_id"])
            cards = [{"type": "loan", **_loan(loan)}]
            reply = [Reply("loan_approved", {"name": Name(loan["member_id"]),
                                             "amount": Amount(loan["principal_paise"]),
                                             "emi": Amount(loan["emi_paise"])})]
        elif k == "ATTENDANCE":
            m = led.set_attendance(p["meeting_id"], p["absent"], ctx)
            st["awaiting"] = None
            cards = [{"type": "meeting", **_mtg(m)}]
            reply = [Reply("committed"), Reply("attendance_next")]
        elif k == "CLOSE":
            m = led.close_meeting(p["meeting_id"], ctx)
            cards = [{"type": "sealed", **_mtg(m)}]
            reply = [Reply("closed", {"receipt": Spell(m["receipt"])})]
            st["meeting_id"] = None
        elif k == "CORRECT":
            for tid in p["reverse"]:
                led.reverse(tid, ctx, p["meeting_id"], reason="voice correction")
            ctx.idempotency_key = p["key"] + "-new"
            if p.get("entries"):
                txs = led.record_savings([(e["member_id"], e["amount_paise"]) for e in p["entries"]], ctx,
                                         p["meeting_id"])
            else:
                tx, _ = led.record_repayment(p["member_id"], p["amount_paise"], ctx, p["meeting_id"])
                txs = [tx]
            st["last_commit"] = {"kind": "SAVING" if p.get("entries") else "REPAYMENT",
                                 "txns": [{"txn_id": t["txn_id"], "member_id": t["member_id"],
                                           "amount_paise": t["amount_paise"]} for t in txs]}
            cards = [{"type": "committed", "kind": "CORRECTION", "reversed": p["reverse"], "txns": [_tx(t) for t in txs]}]
            reply = [Reply("corrected")]
        else:
            reply, cards = [Reply("ask_repeat")], []
        st["pending"], st["state"] = None, "COMMITTED"
        return self._result(st, reply, trail + ["COMMITTED"], cards, intent)

    def _correct(self, st, led, it: Intent, ctx, trail):
        """Voice correction. Before commit: edit the pending proposal and read back again.
        After commit: propose REVERSAL of the original + a new entry; the original stays in the audit trail."""
        p = st.get("pending")
        new_amt, new_mid = it.amount_paise, it.member_id
        if p and p["kind"] in ("SAVING", "REPAYMENT", "LOAN_REQUEST", "CORRECT"):
            if not new_amt and not new_mid:
                st["state"] = "CORRECTION_REQUESTED"
                return self._result(st, [Reply("correction_ask")], trail + ["CORRECTION_REQUESTED"], [], it)
            if p.get("entries"):
                if len(p["entries"]) == 1:
                    if new_mid:
                        p["entries"][0]["member_id"] = new_mid
                    if new_amt:
                        p["entries"][0]["amount_paise"] = new_amt
                else:
                    target = next((e for e in p["entries"] if e["member_id"] == new_mid), None)
                    if target and new_amt:
                        target["amount_paise"] = new_amt
            else:
                if new_mid:
                    p["member_id"] = new_mid
                if new_amt:
                    p["amount_paise"] = new_amt
                if p["kind"] in ("REPAYMENT", "CORRECT") and p.get("breakdown"):
                    p["breakdown"] = led.preview_repayment(p["member_id"], p["amount_paise"], p["meeting_id"]).__dict__
            p["key"] = _key()
            st["pending"] = p
            return self._readback(st, led, trail + ["CORRECTION_REQUESTED"], it)
        last = st.get("last_commit")
        if not last:
            return self._result(st, [Reply("ask_repeat")], trail, [], it)
        m = self._require_meeting(led)
        txs = last["txns"]
        target = [t for t in txs if t["member_id"] == new_mid] if (new_mid and len(txs) > 1) else txs[:1]
        if not target or (not new_amt and not new_mid):
            st["state"] = "CORRECTION_REQUESTED"
            return self._result(st, [Reply("correction_ask")], trail + ["CORRECTION_REQUESTED"], [], it)
        t0 = target[0]
        mid = new_mid or t0["member_id"]
        amt = new_amt or t0["amount_paise"]
        corr = {"kind": "CORRECT", "key": _key(), "reverse": [t0["txn_id"]], "meeting_id": m["meeting_id"],
                "transcript_ref": ctx.transcript_ref, "source_language": ctx.source_language}
        if last["kind"] == "SAVING":
            corr["entries"] = [{"member_id": mid, "amount_paise": amt}]
        else:
            corr.update(member_id=mid, amount_paise=amt)
            # Preview against the loan as it will be after the reversal (principal returned,
            # this month's interest charge undone), using the same deterministic formula.
            orig = next(t for t in led.txns() if t["txn_id"] == t0["txn_id"])
            loan = led.active_loan(mid)
            if not loan:
                raise EngineError("no_loan", member_id=mid)
            from .engine.ledger import interest_on
            out = led.outstanding(loan) + (orig.get("principal_paise", 0) if orig.get("member_id") == mid else 0)
            interest = min(amt, interest_on(out, loan["monthly_rate_bps"]))
            if amt > out + interest:
                raise EngineError("overpayment")
            corr["breakdown"] = {"amount_paise": amt, "interest_paise": interest, "principal_paise": amt - interest,
                                 "outstanding_before": out, "outstanding_after": out - (amt - interest)}
        st["pending"] = corr
        return self._readback(st, led, trail + ["CORRECTION_REQUESTED"], it)

    def _summary_reply(self, led, m) -> Reply:
        t = led.meeting_totals(m["meeting_id"])
        return Reply("summary", {"savings": Amount(t["savings_paise"]), "repayments": Amount(t["repayments_paise"]),
                                 "loans": Amount(t["disbursed_paise"]), "cash": Amount(t["expected_cash_paise"])})

    def _balance(self, st, led, mid, trail, it):
        pos = led.member_position(mid)
        name = self._member_name(led, mid, st["language"])
        if pos["loan_outstanding_paise"]:
            r = Reply("balance", {"name": Name(mid), "savings": Amount(pos["savings_paise"]),
                                  "loan": Amount(pos["loan_outstanding_paise"])})
        else:
            r = Reply("balance_noloan", {"name": Name(mid), "savings": Amount(pos["savings_paise"])})
        card = {"type": "balance", "member_id": mid, "name": name, "savings_paise": pos["savings_paise"],
                "loan_outstanding_paise": pos["loan_outstanding_paise"]}
        follow = [Reply("member_next")] if st["mode"] == "member" else []
        return self._result(st, [r] + follow, trail + ["VALIDATING"], [card], it)

    def _loan_detail(self, st, led, mid, trail, it):
        pos = led.member_position(mid)
        ln = pos["loan"]
        if not ln:
            follow = [Reply("member_next")] if st["mode"] == "member" else []
            return self._result(st, [Reply("no_loan", {"name": Name(mid)})] + follow, trail, [], it)
        from .engine.ledger import interest_on
        out = pos["loan_outstanding_paise"]
        emi = -(-ln["principal_paise"] // max(1, ln["months"])) + interest_on(out, ln["monthly_rate_bps"])
        emi = ((emi + 99) // 100) * 100
        replies = [Reply("loan_detail", {"name": Name(mid), "loan": Amount(out),
                                         "rate": ln["monthly_rate_bps"] // 100, "emi": Amount(emi)})]
        reps = [t for t in led._effective() if t["type"] == "REPAYMENT" and t.get("loan_id") == ln["loan_id"]]
        if reps:
            replies.append(Reply("last_repayment", {"amount": Amount(reps[-1]["amount_paise"])}))
        card = {"type": "loan_detail", "member_id": mid, "loan_outstanding_paise": out, "emi_paise": emi,
                "monthly_rate_bps": ln["monthly_rate_bps"], "last_repayment_paise": reps[-1]["amount_paise"] if reps else None}
        if st["mode"] == "member":
            replies.append(Reply("member_next"))
        return self._result(st, replies, trail + ["VALIDATING"], [card], it)

    def _recent(self, st, led, mid, trail, it):
        tx = [t for t in led._effective() if t.get("member_id") == mid][-3:]
        if not tx:
            return self._result(st, [Reply("recent_none")], trail, [], it)
        items = [(t["type"], t["amount_paise"]) for t in reversed(tx)]
        card = {"type": "recent", "member_id": mid,
                "items": [{"type": t["type"], "amount_paise": t["amount_paise"], "at": t["created_at"]} for t in reversed(tx)]}
        follow = [Reply("member_next")] if st["mode"] == "member" else []
        return self._result(st, [Reply("recent", {"items": Txns(items)})] + follow, trail, [card], it)

    def _group_status(self, st, led, trail, it):
        g = led.group_position()
        grp = GroupName()
        return self._result(st, [Reply("group_status", {"group": grp, "members": g["members"],
                                                        "savings": Amount(g["savings_paise"]),
                                                        "loans": Amount(g["loans_outstanding_paise"])})],
                            trail, [{"type": "group", **g}], it)


KEYS = {"one": 1, "zero": 0, "two": 2, "three": 3, "four": 4}


def speech_chunks(text: str, limit: int = 60) -> list[str]:
    """Short, natural chunks (sentences, then clauses) so the first audio starts quickly on CPU TTS."""
    out = []
    for sent in re.split(r"(?<=[।.?!])\s+", text):
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) <= limit:
            out.append(sent)
            continue
        buf = ""
        for piece in re.split(r"(?<=[:,;])\s+", sent):
            if buf and len(buf) + len(piece) > limit:
                out.append(buf)
                buf = piece
            else:
                buf = f"{buf} {piece}".strip()
        if buf:
            out.append(buf)
    return out


def gloss(it: Intent | None, led: Ledger) -> str | None:
    """English summary of what BolBahi understood (language-independent, from structured data)."""
    if not it or it.intent in ("UNKNOWN",) or it.provider == "keypad":
        return None
    def nm(mid):
        try:
            return led.member(mid)["names"]["en-IN"]
        except Exception:
            return "everyone else" if mid == "*ELSE" else mid
    i = it.intent
    if i == "RECORD_SAVING" and it.entries:
        parts = [f"{nm(e['member_id'])} {format_inr(e['amount_paise']) if e.get('amount_paise') else '?'}" for e in it.entries]
        return "Savings · " + ", ".join(parts)
    if i == "RECORD_REPAYMENT":
        return f"Loan repayment · {nm(it.member_id) if it.member_id else '?'} · {format_inr(it.amount_paise) if it.amount_paise else '?'}"
    if i == "LOAN_REQUEST":
        return f"Loan request · {nm(it.member_id) if it.member_id else '?'} · {format_inr(it.amount_paise) if it.amount_paise else '?'} · {it.months} months · {it.purpose}"
    if i in ("CASH_COUNT", "BARE_AMOUNT"):
        return f"Amount / cash count · {format_inr(it.amount_paise)}" if it.amount_paise else "Cash count"
    if i == "SWITCH_LANGUAGE":
        return f"Switch language → {registry.get(it.target_language).english_name if it.target_language else '?'}"
    if i == "ATTENDANCE":
        return "Attendance · absent: " + (", ".join(nm(x) for x in it.absent) or "none (everyone present)")
    if i == "START_MEETING":
        return "Start meeting" + (" · absent: " + ", ".join(nm(x) for x in it.absent) if it.absent else "")
    if i == "CORRECTION":
        bits = [nm(it.member_id)] if it.member_id else []
        if it.amount_paise:
            bits.append(format_inr(it.amount_paise))
        return "Correction · " + (" ".join(bits) or "?")
    if i in ("YES", "NO", "APPROVE", "REJECT"):
        return f"Spoken {i.lower()} (needs keypad 1 / 0)"
    return {"MEMBER_SAVINGS": "Question: my savings", "MEMBER_LOAN": "Question: my loan",
            "MEMBER_RECENT": "Question: my last entries", "CLOSE_MEETING": "Close and seal meeting", "BALANCE": "Balance enquiry", "SUMMARY": "Meeting summary",
            "GROUP_STATUS": "Group status", "CASH_PROMPT": "Start cash count", "HELP": "Help", "GOODBYE": "End call"}.get(i, i)


def _key() -> str:
    return f"idem_{uuid.uuid4().hex}"


def _tx(t):
    return {k: t.get(k) for k in ("txn_id", "type", "member_id", "amount_paise", "interest_paise", "principal_paise",
                                  "source_language", "audit_hash", "confirmed_at")}


def _mtg(m):
    return {k: m.get(k) for k in ("meeting_id", "status", "present", "absent", "attendance", "reconciliation", "receipt",
                                  "seal_hash", "opened_at", "closed_at")}


def _loan(l):
    return {k: l.get(k) for k in ("loan_id", "member_id", "principal_paise", "months", "purpose", "status",
                                  "emi_paise")}
