"""Storage abstraction. DynamoStore (production) and MemoryStore (tests) share it.

Single-table layout (PK / SK):
  GROUP#g            META                  group config
  GROUP#g            MEMBER#m              member profile
  GROUP#g            TXN#<iso>#<id>        append-only ledger entry
  GROUP#g            LOAN#<id>             loan state
  GROUP#g            MEETING#<id>          meeting state, cash counts, seal
  GROUP#g            AUDITHEAD             {seq, hash} chain head (optimistic lock)
  GROUP#g            AUDIT#<seq:010d>      hash-chained audit event
  SESSION#s          STATE                 durable conversation state
  SESSION#s          TURN#<iso>#<n>        transcript: original + normalised + locale
  IDEMP#k            META                  idempotency key -> result
"""
from __future__ import annotations

import copy
import threading
from typing import Iterable, Protocol


class ConditionFailed(Exception):
    pass


class Store(Protocol):
    def get(self, pk: str, sk: str) -> dict | None: ...
    def put(self, item: dict, if_not_exists: bool = False) -> None: ...
    def query(self, pk: str, prefix: str = "") -> list[dict]: ...
    def transact(self, puts: Iterable[dict], conditions: Iterable[tuple[str, str, str, object]] = ()) -> None: ...
    def scan_prefix(self, pk_prefix: str) -> list[dict]: ...


class MemoryStore:
    def __init__(self):
        self._d: dict[tuple[str, str], dict] = {}
        self._lock = threading.RLock()

    def get(self, pk, sk):
        with self._lock:
            v = self._d.get((pk, sk))
            return copy.deepcopy(v) if v else None

    def put(self, item, if_not_exists=False):
        with self._lock:
            key = (item["PK"], item["SK"])
            if if_not_exists and key in self._d:
                raise ConditionFailed(key)
            self._d[key] = copy.deepcopy(item)

    def query(self, pk, prefix=""):
        with self._lock:
            rows = [copy.deepcopy(v) for (p, s), v in self._d.items() if p == pk and s.startswith(prefix)]
        return sorted(rows, key=lambda r: r["SK"])

    def transact(self, puts, conditions=()):
        """conditions: (pk, sk, attribute, expected_value) where expected None means 'item must not exist'."""
        with self._lock:
            for pk, sk, attr, expected in conditions:
                cur = self._d.get((pk, sk))
                if expected is None:
                    if cur is not None:
                        raise ConditionFailed((pk, sk))
                elif cur is None or cur.get(attr) != expected:
                    raise ConditionFailed((pk, sk, attr))
            for it in puts:
                self._d[(it["PK"], it["SK"])] = copy.deepcopy(it)

    def delete_many(self, keys):
        with self._lock:
            for k in keys:
                self._d.pop(tuple(k), None)

    def scan_prefix(self, pk_prefix):
        with self._lock:
            return [copy.deepcopy(v) for (p, _), v in self._d.items() if p.startswith(pk_prefix)]
