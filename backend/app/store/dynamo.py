"""DynamoDB implementation of the Store protocol (single table, on-demand, KMS-encrypted)."""
from __future__ import annotations

import os
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from .base import ConditionFailed


def _to_ddb(v):
    # Money never reaches here as a float (the ledger rejects non-integer paise).
    # Non-financial floats (ASR confidence) are stored as exact decimals.
    if isinstance(v, float):
        return Decimal(str(v))
    if isinstance(v, dict):
        return {k: _to_ddb(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_to_ddb(x) for x in v]
    return v


def _from_ddb(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else v
    if isinstance(v, dict):
        return {k: _from_ddb(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_from_ddb(x) for x in v]
    return v


class DynamoStore:
    def __init__(self, table_name: str | None = None, region: str | None = None):
        self.table_name = table_name or os.environ["TABLE_NAME"]
        region = region or os.environ.get("AWS_REGION", "ap-south-1")
        self.ddb = boto3.resource("dynamodb", region_name=region)
        # Low-level client: the resource's meta client would serialise our typed values a second time.
        self.client = boto3.client("dynamodb", region_name=region)
        self.t = self.ddb.Table(self.table_name)

    def get(self, pk, sk):
        r = self.t.get_item(Key={"PK": pk, "SK": sk}, ConsistentRead=True)
        return _from_ddb(r["Item"]) if "Item" in r else None

    def put(self, item, if_not_exists=False):
        kw = {"Item": _to_ddb(item)}
        if if_not_exists:
            kw["ConditionExpression"] = "attribute_not_exists(PK)"
        try:
            self.t.put_item(**kw)
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise ConditionFailed(item["PK"], item["SK"]) from e
            raise

    def query(self, pk, prefix=""):
        cond = Key("PK").eq(pk) & Key("SK").begins_with(prefix) if prefix else Key("PK").eq(pk)
        items, kw = [], {"KeyConditionExpression": cond, "ConsistentRead": True}
        while True:
            r = self.t.query(**kw)
            items += r["Items"]
            if "LastEvaluatedKey" not in r:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return [_from_ddb(i) for i in items]

    def transact(self, puts, conditions=()):
        from boto3.dynamodb.types import TypeSerializer
        ser = TypeSerializer()
        tx = []
        cond_keys = set()
        for pk, sk, attr, expected in conditions:
            cond_keys.add((pk, sk))
        for it in puts:
            item = {k: ser.serialize(v) for k, v in _to_ddb(it).items()}
            entry = {"TableName": self.table_name, "Item": item}
            match = [c for c in conditions if (c[0], c[1]) == (it["PK"], it["SK"])]
            if match:
                _, _, attr, expected = match[0]
                if expected is None:
                    entry["ConditionExpression"] = "attribute_not_exists(PK)"
                else:
                    entry["ConditionExpression"] = "#a = :v"
                    entry["ExpressionAttributeNames"] = {"#a": attr}
                    entry["ExpressionAttributeValues"] = {":v": ser.serialize(_to_ddb(expected))}
            tx.append({"Put": entry})
        for pk, sk, attr, expected in conditions:
            if any((p["Put"]["Item"]["PK"]["S"], p["Put"]["Item"]["SK"]["S"]) == (pk, sk) for p in tx):
                continue
            check = {"TableName": self.table_name, "Key": {"PK": {"S": pk}, "SK": {"S": sk}}}
            if expected is None:
                check["ConditionExpression"] = "attribute_not_exists(PK)"
            else:
                check["ConditionExpression"] = "#a = :v"
                check["ExpressionAttributeNames"] = {"#a": attr}
                check["ExpressionAttributeValues"] = {":v": ser.serialize(_to_ddb(expected))}
            tx.append({"ConditionCheck": check})
        try:
            self.client.transact_write_items(TransactItems=tx)
        except ClientError as e:
            if e.response["Error"]["Code"] in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                raise ConditionFailed(str(e)) from e
            raise

    def delete_many(self, keys):
        with self.t.batch_writer() as b:
            for pk, sk in keys:
                b.delete_item(Key={"PK": pk, "SK": sk})

    def scan_prefix(self, pk_prefix):
        from boto3.dynamodb.conditions import Attr
        items, kw = [], {"FilterExpression": Attr("PK").begins_with(pk_prefix)}
        while True:
            r = self.t.scan(**kw)
            items += r["Items"]
            if "LastEvaluatedKey" not in r:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return [_from_ddb(i) for i in items]
