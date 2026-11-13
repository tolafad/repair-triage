"""DynamoStore against moto (an in-memory fake of DynamoDB and S3): same behaviour as LocalStore.
The table is created exactly as infra/app.yaml defines it (key, GSI)."""
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from app.pipeline import CaseResult
from app.store import AlreadyDecided, CaseNotFound, DynamoStore

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


@pytest.fixture
def store(monkeypatch):
    for k in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")       # moto only; never real keys
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        db = boto3.client("dynamodb", region_name="eu-west-2")
        db.create_table(
            TableName="cases", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("id", "status", "created_at")],
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[{"IndexName": "status-index", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "status", "KeyType": "HASH"},
                                                   {"AttributeName": "created_at", "KeyType": "RANGE"}]}])
        s3 = boto3.client("s3", region_name="eu-west-2")
        s3.create_bucket(Bucket="uploads", CreateBucketConfiguration={"LocationConstraint": "eu-west-2"})
        yield DynamoStore("cases", "uploads", dynamodb=db, s3=s3)


def result(status="needs_review", priority=2):
    return CaseResult(status=status, decision={"priority": priority, "issues": [], "review_reasons": []},
                      summary="Summary [S1].")


def save(store, case_id="C-0000000001", **kw):
    store.save_case(case_id, "Mould in bedroom", "RH-10482", datetime(2026, 11, 10, 9, tzinfo=timezone.utc),
                    [("m.png", PNG)], result(**kw))


def test_save_and_read_back(store):
    save(store)
    c = store.get("C-0000000001")
    assert c["status"] == "needs_review" and c["priority"] == 2 and c["text"] == "Mould in bedroom"
    assert c["result"]["summary"] == "Summary [S1]." and c["decision"] is None
    assert store.photo(c["photos"][0]["stored"]) == PNG


def test_queue_lists_open_cases_only(store):
    save(store, "C-0000000001")
    save(store, "C-0000000002", status="triaged", priority=4)
    store.decide("C-0000000002", "approve", "A")
    assert [c["id"] for c in store.list_cases(("needs_review", "manual_triage", "triaged"))] == ["C-0000000001"]
    assert len(store.list_cases()) == 2


def test_r3_second_decision_is_refused(store):
    save(store)
    store.decide("C-0000000001", "approve", "First")
    with pytest.raises(AlreadyDecided):
        store.decide("C-0000000001", "override", "Second", 1, "x")
    c = store.get("C-0000000001")
    assert c["status"] == "approved" and c["decision"]["reviewer"] == "First"


def test_override_keeps_the_original_assessment(store):
    save(store)
    store.decide("C-0000000001", "override", "A", 4, "Tenant confirmed small patch")
    c = store.get("C-0000000001")
    assert c["status"] == "overridden" and c["decision"]["priority"] == 4
    assert c["priority"] == 2 and c["result"]["decision"]["priority"] == 2


def test_unknown_case(store):
    with pytest.raises(CaseNotFound):
        store.get("C-FFFFFFFFFF")
    with pytest.raises(CaseNotFound):
        store.decide("C-FFFFFFFFFF", "approve", "A")


def test_case_id_cannot_be_written_twice(store):
    save(store)
    with pytest.raises(Exception):
        save(store)


def test_photo_key_must_be_one_the_store_wrote(store):
    with pytest.raises(CaseNotFound):
        store.photo("../kb/riverside.md")
