import os
import sys
from pathlib import Path

os.environ.setdefault("BEDROCK_ENABLED", "off")
os.environ.setdefault("TRANSLATE_ENABLED", "off")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app.conversation import Conversation  # noqa: E402
from app.engine.ledger import Ledger  # noqa: E402
from app.seed import GROUP_ID, seed  # noqa: E402
from app.store.base import MemoryStore  # noqa: E402


@pytest.fixture
def store():
    s = MemoryStore()
    seed(s)
    return s


@pytest.fixture
def conv(store):
    return Conversation(store)


@pytest.fixture
def ledger(store):
    return Ledger(store, GROUP_ID)


def unlock(conv, sid, pin="12345"):
    """Bookkeeper calls start locked: key the 5-digit PIN."""
    r = None
    for k in pin:
        r = conv.handle_keypad(sid, k)
    return r


def bookkeeper(conv, lang="hi-IN", **kw):
    st, _ = conv.create("meeting", lang, **kw)
    unlock(conv, st["session_id"])
    return st


def meeting_session(conv, lang="hi-IN", start=True):
    st, _ = conv.create("meeting", lang)
    sid = st["session_id"]
    unlock(conv, sid)
    if start:
        r = conv.handle_keypad(sid, "1")  # keypad 1 = start meeting (language independent)
        assert r.state == "COMMITTED"
    return sid
