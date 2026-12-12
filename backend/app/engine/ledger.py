"""Deterministic, language-neutral financial engine for an SHG.

Rules:
* Money is integer paise. No floats. Interest uses integer basis points with
  round-half-up.
* The ledger is append-only. Corrections are REVERSAL + new entry, never edits.
* Every write appends a hash-chained audit event in the same atomic transaction.
* Nothing in this module knows about languages, speech or LLMs. `source_language`
  and `transcript_ref` are opaque metadata carried for audit only.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..store.base import ConditionFailed, Store

GENESIS = "0" * 64


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def interest_on(principal_paise: int, bps: int, months: int = 1) -> int:
    """Simple monthly interest, integer basis points, round half up."""
    num = principal_paise * bps * months
    return (num + 5000) // 10000


class EngineError(Exception):
    def __init__(self, code: str, **info):
        super().__init__(code)
        self.code = code
        self.info = info


@dataclass
class Breakdown:
    member_id: str
    amount_paise: int
    interest_paise: int
    principal_paise: int
    outstanding_before: int
    outstanding_after: int
    loan_id: str


@dataclass
class LoanCheck:
    ok: bool
    reason: str | None = None
    limit_paise: int | None = None
    emi_paise: int | None = None


@dataclass
class Ctx:
    actor_id: str
    source_language: str = "und"
    transcript_ref: str | None = None
    idempotency_key: str | None = None
    session_id: str | None = None


class Ledger:
    def __init__(self, store: Store, group_id: str):
        self.s = store
        self.gid = group_id
        self.pk = f"GROUP#{group_id}"

    # ------------------------------------------------------------ reads
    def group(self) -> dict:
        g = self.s.get(self.pk, "META")
        if not g:
            raise EngineError("unknown_group")
        return g

    def members(self) -> list[dict]:
        return self.s.query(self.pk, "MEMBER#")

    def member(self, mid: str) -> dict:
        m = self.s.get(self.pk, f"MEMBER#{mid}")
        if not m:
            raise EngineError("unknown_member", member_id=mid)
        return m

    def txns(self) -> list[dict]:
        return self.s.query(self.pk, "TXN#")

    def loans(self) -> list[dict]:
        return self.s.query(self.pk, "LOAN#")

    def meetings(self) -> list[dict]:
        return self.s.query(self.pk, "MEETING#")

    def audit_events(self) -> list[dict]:
        return self.s.query(self.pk, "AUDIT#")

    def _effective(self) -> list[dict]:
        txs = self.txns()
        reversed_ids = {t["reverses"] for t in txs if t["type"] == "REVERSAL"}
        return [t for t in txs if t["type"] != "REVERSAL" and t["txn_id"] not in reversed_ids]

    def cash_on_hand(self) -> int:
        cash = 0
        for t in self._effective():
            if t["type"] in ("OPENING_CASH", "SAVING", "REPAYMENT"):
                cash += t["amount_paise"]
            elif t["type"] == "LOAN_DISBURSAL":
                cash -= t["amount_paise"]
        return cash

    def member_savings(self, mid: str) -> int:
        return sum(t["amount_paise"] for t in self._effective()
                   if t["type"] in ("SAVING", "OPENING_SAVING") and t.get("member_id") == mid)

    def active_loan(self, mid: str) -> dict | None:
        for ln in self.loans():
            if ln["member_id"] == mid and ln["status"] == "ACTIVE":
                return ln
        return None

    def outstanding(self, loan: dict) -> int:
        paid = sum(t.get("principal_paise", 0) for t in self._effective()
                   if t["type"] == "REPAYMENT" and t.get("loan_id") == loan["loan_id"])
        return loan["principal_paise"] - paid

    def member_position(self, mid: str) -> dict:
        ln = self.active_loan(mid)
        return {
            "member_id": mid,
            "savings_paise": self.member_savings(mid),
            "loan_outstanding_paise": self.outstanding(ln) if ln else 0,
            "loan": ln,
        }

    def group_position(self) -> dict:
        ms = self.members()
        loans = [l for l in self.loans() if l["status"] == "ACTIVE"]
        return {
            "members": len(ms),
            "savings_paise": sum(self.member_savings(m["member_id"]) for m in ms),
            "loans_outstanding_paise": sum(self.outstanding(l) for l in loans),
            "cash_on_hand_paise": self.cash_on_hand(),
        }

    # ------------------------------------------------------------ audit chain
    def _audit_item(self, head: dict | None, event_type: str, entity_id: str, ctx: Ctx, payload: dict):
        seq = (head["seq"] + 1) if head else 1
        prev = head["hash"] if head else GENESIS
        body = {
            "seq": seq, "group_id": self.gid, "event_type": event_type, "entity_id": entity_id,
            "actor_id": ctx.actor_id, "language": ctx.source_language, "timestamp": now_iso(),
            "payload": payload, "previous_hash": prev,
        }
        h = sha256(canonical(body))
        item = {"PK": self.pk, "SK": f"AUDIT#{seq:010d}", **body, "event_hash": h, "event_id": f"evt_{seq}"}
        new_head = {"PK": self.pk, "SK": "AUDITHEAD", "seq": seq, "hash": h}
        cond = (self.pk, "AUDITHEAD", "seq", head["seq"]) if head else (self.pk, "AUDITHEAD", None, None)
        return item, new_head, cond, h

    def _commit(self, event_type: str, entity_id: str, ctx: Ctx, payload: dict, items: list[dict],
                extra_conditions: list | None = None) -> str:
        """Atomically write `items` + audit event + chain head (+ idempotency marker). Retries on head races."""
        for _ in range(5):
            head = self.s.get(self.pk, "AUDITHEAD")
            audit, new_head, cond, h = self._audit_item(head, event_type, entity_id, ctx, payload)
            for it in items:
                it["audit_hash"] = h
            puts = items + [audit, new_head]
            conds = [cond] + list(extra_conditions or [])
            if ctx.idempotency_key:
                puts.append({"PK": f"IDEMP#{ctx.idempotency_key}", "SK": "META", "entity_id": entity_id,
                             "created_at": now_iso()})
                conds.append((f"IDEMP#{ctx.idempotency_key}", "META", None, None))
            try:
                self.s.transact(puts, conds)
                return h
            except ConditionFailed:
                if ctx.idempotency_key and self.s.get(f"IDEMP#{ctx.idempotency_key}", "META"):
                    raise EngineError("duplicate")
                continue
        raise EngineError("write_conflict")

    def verify_chain(self) -> dict:
        prev = GENESIS
        events = self.audit_events()
        for e in events:
            body = {k: e[k] for k in ("seq", "group_id", "event_type", "entity_id", "actor_id", "language",
                                      "timestamp", "payload", "previous_hash")}
            if e["previous_hash"] != prev:
                return {"valid": False, "broken_at": e["seq"], "reason": "previous_hash mismatch", "events": len(events)}
            if sha256(canonical(body)) != e["event_hash"]:
                return {"valid": False, "broken_at": e["seq"], "reason": "event tampered", "events": len(events)}
            prev = e["event_hash"]
        return {"valid": True, "events": len(events), "head": prev}

    # ------------------------------------------------------------ writes
    def _txn(self, ttype: str, amount: int, ctx: Ctx, meeting_id: str | None, **extra) -> dict:
        if not isinstance(amount, int):
            raise EngineError("amount_not_integer_paise")
        tid = f"txn_{uuid.uuid4().hex[:12]}"
        ts = now_iso()
        return {
            "PK": self.pk, "SK": f"TXN#{ts}#{tid}", "txn_id": tid, "type": ttype, "group_id": self.gid,
            "amount_paise": amount, "currency": "INR", "meeting_id": meeting_id, "created_at": ts,
            "confirmed_at": ts, "actor_id": ctx.actor_id, "source_language": ctx.source_language,
            "original_transcript_reference": ctx.transcript_ref, **extra,
        }

    def open_meeting_or_raise(self, meeting_id: str | None) -> dict:
        if not meeting_id:
            raise EngineError("no_meeting")
        m = self.s.get(self.pk, f"MEETING#{meeting_id}")
        if not m or m["status"] != "OPEN":
            raise EngineError("no_meeting")
        return m

    def record_savings(self, entries: list[tuple[str, int]], ctx: Ctx, meeting_id: str) -> list[dict]:
        """One or many members (bulk collection). One atomic commit, one audit event."""
        meeting = self.open_meeting_or_raise(meeting_id)
        ids = {m["member_id"] for m in self.members()}
        items = []
        for mid, amt in entries:
            if mid not in ids:
                raise EngineError("unknown_member", member_id=mid)
            if amt <= 0:
                raise EngineError("invalid_amount")
            items.append(self._txn("SAVING", amt, ctx, meeting_id, member_id=mid))
        # Paying members are present by definition.
        present = set(meeting.get("present", [])) | {mid for mid, _ in entries}
        meeting["present"] = sorted(present)
        items.append(meeting)
        payload = {"entries": [{"member_id": m, "amount_paise": a} for m, a in entries],
                   "total_paise": sum(a for _, a in entries)}
        self._commit("SAVINGS_RECORDED", meeting_id, ctx, payload, items)
        return [i for i in items if i["SK"].startswith("TXN#")]

    def preview_repayment(self, mid: str, amount: int, meeting_id: str | None = None) -> Breakdown:
        ln = self.active_loan(mid)
        if not ln:
            raise EngineError("no_loan", member_id=mid)
        out = self.outstanding(ln)
        month = (meeting_id or now_iso())[:7] if meeting_id is None else self._meeting_month(meeting_id)
        charged = ln.get("interest_charged_months", [])
        interest = 0 if month in charged else interest_on(out, ln["monthly_rate_bps"])
        if amount <= 0:
            raise EngineError("invalid_amount")
        if amount > out + interest:
            raise EngineError("overpayment", max_paise=out + interest)
        interest_part = min(amount, interest)
        principal = amount - interest_part
        return Breakdown(mid, amount, interest_part, principal, out, out - principal, ln["loan_id"])

    def _meeting_month(self, meeting_id: str) -> str:
        m = self.s.get(self.pk, f"MEETING#{meeting_id}")
        return (m or {}).get("opened_at", now_iso())[:7]

    def record_repayment(self, mid: str, amount: int, ctx: Ctx, meeting_id: str) -> tuple[dict, Breakdown]:
        meeting = self.open_meeting_or_raise(meeting_id)
        b = self.preview_repayment(mid, amount, meeting_id)
        ln = self.active_loan(mid)
        month = meeting["opened_at"][:7]
        if b.interest_paise > 0:
            ln["interest_charged_months"] = sorted(set(ln.get("interest_charged_months", [])) | {month})
        if b.outstanding_after == 0:
            ln["status"] = "CLOSED"
            ln["closed_at"] = now_iso()
        tx = self._txn("REPAYMENT", amount, ctx, meeting_id, member_id=mid, loan_id=b.loan_id,
                       interest_paise=b.interest_paise, principal_paise=b.principal_paise)
        meeting["present"] = sorted(set(meeting.get("present", [])) | {mid})
        self._commit("REPAYMENT_RECORDED", tx["txn_id"], ctx,
                     {"member_id": mid, "amount_paise": amount, "interest_paise": b.interest_paise,
                      "principal_paise": b.principal_paise, "loan_id": b.loan_id}, [tx, ln, meeting])
        return tx, b

    def check_loan(self, mid: str, amount: int, months: int) -> LoanCheck:
        g = self.group()
        cfg = g["financial_configuration"]
        if self.active_loan(mid):
            return LoanCheck(False, "existing")
        limit = self.member_savings(mid) * cfg["max_loan_multiple_of_savings"]
        if amount > limit:
            return LoanCheck(False, "limit", limit_paise=limit)
        reserve = self.cash_on_hand() * cfg["cash_reserve_bps"] // 10000
        if amount > self.cash_on_hand() - reserve:
            return LoanCheck(False, "liquidity", limit_paise=self.cash_on_hand() - reserve)
        months = max(1, months)
        emi = -(-amount // months) + interest_on(amount, cfg["monthly_interest_bps"])
        emi = ((emi + 99) // 100) * 100  # round up to whole rupee
        return LoanCheck(True, emi_paise=emi)

    def request_loan(self, mid: str, amount: int, months: int, purpose: str, ctx: Ctx, meeting_id: str) -> dict:
        self.open_meeting_or_raise(meeting_id)
        chk = self.check_loan(mid, amount, months)
        if not chk.ok:
            raise EngineError("loan_denied", reason=chk.reason, limit_paise=chk.limit_paise)
        cfg = self.group()["financial_configuration"]
        lid = f"loan_{uuid.uuid4().hex[:10]}"
        loan = {"PK": self.pk, "SK": f"LOAN#{lid}", "loan_id": lid, "member_id": mid, "principal_paise": amount,
                "months": months, "purpose": purpose, "monthly_rate_bps": cfg["monthly_interest_bps"],
                "status": "PENDING_APPROVAL", "requested_at": now_iso(), "meeting_id": meeting_id,
                "emi_paise": chk.emi_paise, "source_language": ctx.source_language,
                "original_transcript_reference": ctx.transcript_ref}
        self._commit("LOAN_REQUESTED", lid, ctx, {"member_id": mid, "amount_paise": amount, "months": months,
                                                  "purpose": purpose}, [loan])
        return loan

    def decide_loan(self, loan_id: str, approve: bool, ctx: Ctx, meeting_id: str) -> dict:
        self.open_meeting_or_raise(meeting_id)
        loan = self.s.get(self.pk, f"LOAN#{loan_id}")
        if not loan or loan["status"] != "PENDING_APPROVAL":
            raise EngineError("loan_not_pending")
        items = [loan]
        if approve:
            chk = self.check_loan(loan["member_id"], loan["principal_paise"], loan["months"])
            if not chk.ok:
                raise EngineError("loan_denied", reason=chk.reason, limit_paise=chk.limit_paise)
            loan["status"] = "ACTIVE"
            loan["approved_at"] = now_iso()
            items.append(self._txn("LOAN_DISBURSAL", loan["principal_paise"], ctx, meeting_id,
                                   member_id=loan["member_id"], loan_id=loan_id))
        else:
            loan["status"] = "REJECTED"
            loan["rejected_at"] = now_iso()
        self._commit("LOAN_APPROVED" if approve else "LOAN_REJECTED", loan_id, ctx,
                     {"member_id": loan["member_id"], "amount_paise": loan["principal_paise"]}, items)
        return loan

    def reverse(self, txn_id: str, ctx: Ctx, meeting_id: str, reason: str = "correction") -> dict:
        self.open_meeting_or_raise(meeting_id)
        orig = next((t for t in self.txns() if t["txn_id"] == txn_id), None)
        if not orig:
            raise EngineError("unknown_txn")
        if orig["type"] not in ("SAVING", "REPAYMENT"):
            raise EngineError("not_reversible")
        if any(t["type"] == "REVERSAL" and t.get("reverses") == txn_id for t in self.txns()):
            raise EngineError("already_reversed")
        rev = self._txn("REVERSAL", orig["amount_paise"], ctx, meeting_id, member_id=orig.get("member_id"),
                        reverses=txn_id, reason=reason)
        items = [rev]
        if orig["type"] == "REPAYMENT":
            ln = self.s.get(self.pk, f"LOAN#{orig['loan_id']}")
            if ln:
                if ln["status"] == "CLOSED":
                    ln["status"] = "ACTIVE"
                if orig.get("interest_paise"):
                    month = self._meeting_month(orig["meeting_id"])
                    ln["interest_charged_months"] = [x for x in ln.get("interest_charged_months", []) if x != month]
                items.append(ln)
        self._commit("TXN_REVERSED", txn_id, ctx, {"reverses": txn_id, "reason": reason,
                                                   "amount_paise": orig["amount_paise"]}, items)
        return rev

    # ------------------------------------------------------------ meetings
    def current_meeting(self) -> dict | None:
        for m in reversed(self.meetings()):
            if m["status"] == "OPEN":
                return m
        return None

    def start_meeting(self, ctx: Ctx, absent: list[str] | None = None) -> dict:
        if self.current_meeting():
            raise EngineError("meeting_exists")
        mid = f"mtg_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
        # Attendance is never assumed: it is PENDING until the bookkeeper confirms who is absent.
        # Members who pay during the meeting are marked present as they pay.
        m = {"PK": self.pk, "SK": f"MEETING#{mid}", "meeting_id": mid, "status": "OPEN", "opened_at": now_iso(),
             "opening_cash_paise": self.cash_on_hand(), "present": [], "absent": [], "attendance": "PENDING",
             "cash_counts": [], "reconciliation": "PENDING", "language": ctx.source_language,
             "opened_by": ctx.actor_id}
        self._commit("MEETING_OPENED", mid, ctx, {"attendance": "PENDING"}, [m])
        if absent is not None:
            m = self.set_attendance(mid, absent, ctx)
        return m

    def set_attendance(self, meeting_id: str, absent: list[str], ctx: Ctx) -> dict:
        m = self.open_meeting_or_raise(meeting_id)
        all_ids = [x["member_id"] for x in self.members()]
        m["absent"] = sorted(set(absent))
        m["present"] = [i for i in all_ids if i not in m["absent"]]
        m["attendance"] = "CONFIRMED"
        self._commit("ATTENDANCE_RECORDED", meeting_id, ctx, {"absent": m["absent"], "present": len(m["present"])}, [m])
        return m

    def meeting_totals(self, meeting_id: str) -> dict:
        tx = [t for t in self._effective() if t.get("meeting_id") == meeting_id]
        sav = sum(t["amount_paise"] for t in tx if t["type"] == "SAVING")
        rep = sum(t["amount_paise"] for t in tx if t["type"] == "REPAYMENT")
        dis = sum(t["amount_paise"] for t in tx if t["type"] == "LOAN_DISBURSAL")
        m = self.s.get(self.pk, f"MEETING#{meeting_id}")
        expected = m["opening_cash_paise"] + sav + rep - dis
        return {"savings_paise": sav, "repayments_paise": rep, "disbursed_paise": dis,
                "expected_cash_paise": expected, "opening_cash_paise": m["opening_cash_paise"],
                "transactions": len(tx)}

    def record_cash_count(self, meeting_id: str, actual: int, ctx: Ctx) -> dict:
        """Compares physical count with the ledger. Never changes the ledger.
        1st mismatch -> RECOUNT_REQUESTED. Repeated mismatch -> EXCEPTION documented."""
        m = self.open_meeting_or_raise(meeting_id)
        totals = self.meeting_totals(meeting_id)
        diff = actual - totals["expected_cash_paise"]
        counts = m.get("cash_counts", [])
        counts.append({"actual_paise": actual, "expected_paise": totals["expected_cash_paise"], "diff_paise": diff,
                       "at": now_iso(), "language": ctx.source_language})
        m["cash_counts"] = counts
        if diff == 0:
            status = "MATCHED"
        elif len([c for c in counts if c["diff_paise"] != 0]) >= 2:
            status = "EXCEPTION"
        else:
            status = "RECOUNT_REQUESTED"
        m["reconciliation"] = status
        m["reconciliation_diff_paise"] = diff
        self._commit("CASH_COUNTED", meeting_id, ctx, {"actual_paise": actual, "diff_paise": diff,
                                                        "status": status}, [m])
        return {"status": status, "diff_paise": diff, **totals, "actual_paise": actual}

    def close_meeting(self, meeting_id: str, ctx: Ctx) -> dict:
        m = self.open_meeting_or_raise(meeting_id)
        totals = self.meeting_totals(meeting_id)
        tx = [t for t in self.txns() if t.get("meeting_id") == meeting_id]
        seal = sha256(canonical({"meeting_id": meeting_id, "totals": totals,
                                 "txn_hashes": [t.get("audit_hash") for t in tx]}))
        m.update({"status": "CLOSED", "closed_at": now_iso(), "totals": totals, "seal_hash": seal,
                  "receipt": str(int(seal[:12], 16) % 10**8).zfill(8)})
        self._commit("MEETING_SEALED", meeting_id, ctx, {"totals": totals, "seal_hash": seal}, [m])
        return m
