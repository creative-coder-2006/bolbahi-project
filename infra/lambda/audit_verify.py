"""Hourly, independent re-verification of each group's hash-chained audit log.
Publishes BolBahi/AuditChainValid (1 = intact, 0 = broken); an alarm notifies on 0."""
import hashlib
import json
import os
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

ddb = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
cw = boto3.client("cloudwatch")
GENESIS = "0" * 64


def _plain(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v


def verify(group_id: str) -> dict:
    items, kw = [], {"KeyConditionExpression": Key("PK").eq(f"GROUP#{group_id}") & Key("SK").begins_with("AUDIT#")}
    while True:
        r = ddb.query(**kw)
        items += r["Items"]
        if "LastEvaluatedKey" not in r:
            break
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    prev = GENESIS
    for e in sorted((_plain(i) for i in items), key=lambda x: x["seq"]):
        body = {k: e[k] for k in ("seq", "group_id", "event_type", "entity_id", "actor_id", "language",
                                  "timestamp", "payload", "previous_hash")}
        h = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        if e["previous_hash"] != prev or h != e["event_hash"]:
            return {"valid": False, "broken_at": e["seq"], "events": len(items)}
        prev = h
    return {"valid": True, "events": len(items), "head": prev}


def handler(event, context):
    out = {}
    for gid in os.environ.get("GROUP_IDS", "").split(","):
        res = verify(gid)
        out[gid] = res
        cw.put_metric_data(Namespace="BolBahi", MetricData=[
            {"MetricName": "AuditChainValid", "Dimensions": [{"Name": "GroupId", "Value": gid}],
             "Value": 1 if res["valid"] else 0, "Unit": "Count"},
            {"MetricName": "AuditEvents", "Dimensions": [{"Name": "GroupId", "Value": gid}],
             "Value": res["events"], "Unit": "Count"}])
    print(json.dumps(out))
    return out
