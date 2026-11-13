"""Where cases live. One record per case, written once by the pipeline, then changed only
by a reviewer's decision.

Two stores with the same behaviour:
  LocalStore   - SQLite file + photo folder, for local runs and tests.
  DynamoStore  - DynamoDB table + S3 bucket, on AWS (infra/app.yaml).

The reviewer decision is a CONDITIONAL write: it succeeds only while the case is still
open (needs_review, manual_triage or triaged). A second decision on the same case, from another tab or
another reviewer, is refused rather than overwriting the first (test R3; pattern P8 from
the A4 parallel-overwrite bug). In SQLite that is one UPDATE ... WHERE status IN (...);
in DynamoDB it will be a ConditionExpression.
"""
import json
import re
import sqlite3
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

# Statuses a reviewer can still decide. manual_triage (AI unavailable) can only be overridden:
# the officer sets the priority, as there is no AI assessment to approve.
OPEN = ("needs_review", "manual_triage", "triaged")
DECIDED = ("approved", "overridden")


class AlreadyDecided(Exception):
    """The case was decided by someone else first (R3)."""


class CaseNotFound(KeyError):
    pass


def new_case_id() -> str:
    return "C-" + uuid.uuid4().hex[:10].upper()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LocalStore:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self.photos = self.folder / "photos"
        self.photos.mkdir(parents=True, exist_ok=True)
        self.db = self.folder / "cases.db"
        with self._connect() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS cases (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, status TEXT NOT NULL,
                priority INTEGER, property_ref TEXT NOT NULL, record TEXT NOT NULL, decision TEXT)""")

    def _connect(self):
        conn = sqlite3.connect(self.db, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ---- write -------------------------------------------------------------------
    def save_case(self, case_id: str, text: str, property_ref: str, reported_at: datetime,
                  photos: list[tuple[str, bytes]], result) -> None:
        """Store the pipeline's result in full (the AI's assessment is never edited later)."""
        names = []
        for i, (name, data) in enumerate(photos):
            stored = f"{case_id}-{i}{Path(name).suffix.lower() or '.img'}"
            (self.photos / stored).write_bytes(data)
            names.append({"name": name, "stored": stored})
        record = {"text": text, "property_ref": property_ref, "reported_at": reported_at.isoformat(),
                  "photos": names, "result": asdict(result)}
        priority = (result.decision or {}).get("priority")
        with self._connect() as c:
            c.execute("INSERT INTO cases (id, created_at, status, priority, property_ref, record) "
                      "VALUES (?, ?, ?, ?, ?, ?)",
                      (case_id, _now(), result.status, priority, property_ref, json.dumps(record, default=str)))

    def decide(self, case_id: str, action: str, reviewer: str, priority: int | None = None,
               reason: str = "") -> dict:
        """Approve or override. Conditional: only an open case can be decided."""
        if action not in ("approve", "override"):
            raise ValueError("Unknown action")
        decision = {"action": action, "reviewer": reviewer, "decided_at": _now(),
                    "priority": priority, "reason": reason}
        status = "approved" if action == "approve" else "overridden"
        with self._connect() as c:
            cur = c.execute(f"UPDATE cases SET status = ?, decision = ? WHERE id = ? "
                            f"AND status IN ({','.join('?' * len(OPEN))})",
                            (status, json.dumps(decision), case_id, *OPEN))
            if cur.rowcount == 0:
                if c.execute("SELECT 1 FROM cases WHERE id = ?", (case_id,)).fetchone() is None:
                    raise CaseNotFound(case_id)
                raise AlreadyDecided(case_id)
        return decision

    # ---- read --------------------------------------------------------------------
    def get(self, case_id: str) -> dict:
        with self._connect() as c:
            row = c.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if row is None:
            raise CaseNotFound(case_id)
        return self._case(row)

    def list_cases(self, statuses: tuple[str, ...] | None = None) -> list[dict]:
        sql, args = "SELECT * FROM cases", ()
        if statuses:
            sql += f" WHERE status IN ({','.join('?' * len(statuses))})"
            args = statuses
        with self._connect() as c:
            rows = c.execute(sql + " ORDER BY created_at DESC", args).fetchall()
        return [self._case(r) for r in rows]

    def photo(self, stored: str) -> bytes:
        path = (self.photos / stored).resolve()
        if path.parent != self.photos.resolve():          # no ../ out of the folder
            raise CaseNotFound(stored)
        return path.read_bytes()

    @staticmethod
    def _case(row) -> dict:
        record = json.loads(row["record"])
        return {"id": row["id"], "created_at": row["created_at"], "status": row["status"],
                "priority": row["priority"], "property_ref": row["property_ref"],
                "decision": json.loads(row["decision"]) if row["decision"] else None, **record}


STORED_PHOTO = re.compile(r"C-[0-9A-F]{10}-\d\.[a-z]{2,4}")


class DynamoStore:
    """Cases in DynamoDB (one item per case), photos in S3 under uploads/.

    Table: partition key `id`; GSI `status-index` (status, created_at) for the queue, so the
    queue is a Query per open status, not a Scan of every case. The record (facts, decision,
    summary, passages, calls) is one JSON string attribute: about 20-40 KB per case, well under
    DynamoDB's 400 KB item limit.
    """
    def __init__(self, table: str, bucket: str, dynamodb=None, s3=None):
        import boto3
        from app import config
        self.table, self.bucket = table, bucket
        self.db = dynamodb or boto3.client("dynamodb", region_name=config.AWS_REGION)
        self.s3 = s3 or boto3.client("s3", region_name=config.AWS_REGION)

    def save_case(self, case_id, text, property_ref, reported_at, photos, result) -> None:
        names = []
        for i, (name, data) in enumerate(photos):
            stored = f"{case_id}-{i}{Path(name).suffix.lower() or '.img'}"
            self.s3.put_object(Bucket=self.bucket, Key=f"uploads/{stored}", Body=data,
                               ServerSideEncryption="AES256")
            names.append({"name": name, "stored": stored})
        record = {"text": text, "property_ref": property_ref, "reported_at": reported_at.isoformat(),
                  "photos": names, "result": asdict(result)}
        item = {"id": {"S": case_id}, "created_at": {"S": _now()}, "status": {"S": result.status},
                "property_ref": {"S": property_ref}, "record": {"S": json.dumps(record, default=str)}}
        priority = (result.decision or {}).get("priority")
        if priority is not None:
            item["priority"] = {"N": str(int(priority))}
        self.db.put_item(TableName=self.table, Item=item, ConditionExpression="attribute_not_exists(id)")

    def decide(self, case_id, action, reviewer, priority=None, reason="") -> dict:
        if action not in ("approve", "override"):
            raise ValueError("Unknown action")
        decision = {"action": action, "reviewer": reviewer, "decided_at": _now(),
                    "priority": priority, "reason": reason}
        values = {f":o{i}": {"S": s} for i, s in enumerate(OPEN)}
        values.update({":new": {"S": "approved" if action == "approve" else "overridden"},
                       ":d": {"S": json.dumps(decision)}})
        try:
            self.db.update_item(
                TableName=self.table, Key={"id": {"S": case_id}},
                UpdateExpression="SET #s = :new, decision = :d",
                ConditionExpression=f"attribute_exists(id) AND #s IN ({', '.join(f':o{i}' for i in range(len(OPEN)))})",
                ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues=values)
        except self.db.exceptions.ConditionalCheckFailedException:
            self.get(case_id)            # raises CaseNotFound if it doesn't exist
            raise AlreadyDecided(case_id)
        return decision

    def get(self, case_id) -> dict:
        item = self.db.get_item(TableName=self.table, Key={"id": {"S": case_id}}, ConsistentRead=True).get("Item")
        if not item:
            raise CaseNotFound(case_id)
        return self._case(item)

    def list_cases(self, statuses=None) -> list[dict]:
        items = []
        if statuses:
            for status in statuses:
                kwargs = {"TableName": self.table, "IndexName": "status-index",
                          "KeyConditionExpression": "#s = :s", "ExpressionAttributeNames": {"#s": "status"},
                          "ExpressionAttributeValues": {":s": {"S": status}}}
                items += self._all_pages(self.db.query, kwargs)
        else:
            items = self._all_pages(self.db.scan, {"TableName": self.table})
        cases = [self._case(i) for i in items]
        return sorted(cases, key=lambda c: c["created_at"], reverse=True)

    def photo(self, stored: str) -> bytes:
        if not STORED_PHOTO.fullmatch(stored):          # only keys this store wrote
            raise CaseNotFound(stored)
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=f"uploads/{stored}")["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            raise CaseNotFound(stored)

    @staticmethod
    def _all_pages(call, kwargs) -> list[dict]:
        items, start = [], None
        while True:
            page = call(**kwargs, **({"ExclusiveStartKey": start} if start else {}))
            items += page.get("Items", [])
            start = page.get("LastEvaluatedKey")
            if not start:
                return items

    @staticmethod
    def _case(item) -> dict:
        record = json.loads(item["record"]["S"])
        return {"id": item["id"]["S"], "created_at": item["created_at"]["S"], "status": item["status"]["S"],
                "priority": int(item["priority"]["N"]) if "priority" in item else None,
                "property_ref": item["property_ref"]["S"],
                "decision": json.loads(item["decision"]["S"]) if "decision" in item else None, **record}
