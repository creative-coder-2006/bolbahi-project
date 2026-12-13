"""Runs the real DynamoStore against a mocked DynamoDB (moto): transactions, conditional
writes, idempotency, Decimal round-trips and hash-chain verification."""
import os

import boto3
import pytest

moto = pytest.importorskip("moto")


@pytest.fixture
def dstore(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    with moto.mock_aws():
        boto3.client("dynamodb", region_name="ap-south-1").create_table(
            TableName="bolbahi", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"}, {"AttributeName": "SK", "AttributeType": "S"}])
        from app.store.dynamo import DynamoStore
        yield DynamoStore("bolbahi", "ap-south-1")


def test_full_flow_on_dynamodb(dstore):
    from app.conversation import Conversation
    from app.engine.ledger import Ledger
    from app.seed import GROUP_ID, reset, seed
    seed(dstore)
    c = Conversation(dstore)
    st, tok = c.create("meeting", "hi-IN")
    sid = st["session_id"]
    for k in "12345":                                          # bookkeeper PIN
        c.handle_keypad(sid, k)
    c.handle_keypad(sid, "1")
    c.handle_text(sid, "रेखा ने सौ रुपये बचत जमा किए", {"locale": "hi-IN", "confidence": 0.92})
    r = c.handle_keypad(sid, "1")
    assert r.state == "COMMITTED"
    c.handle_keypad(sid, "1")                                  # duplicate 1 -> no second write
    led = Ledger(dstore, GROUP_ID)
    assert [t["amount_paise"] for t in led.txns() if t["type"] == "SAVING"] == [10000]
    c.handle_text(sid, "सब आए हैं")
    c.handle_keypad(sid, "1")
    c.handle_text(sid, "बाकी सबने सौ-सौ जमा किए, गीता ने पचास")
    c.handle_keypad(sid, "1")
    assert len([t for t in led.txns() if t["type"] == "SAVING"]) == 5
    assert led.verify_chain()["valid"]
    assert isinstance(led.cash_on_hand(), int)
    reset(dstore)
    assert led.txns() and not [t for t in led.txns() if t["type"] == "SAVING"]
    assert led.verify_chain()["valid"]
