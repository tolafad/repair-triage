"""Shared fakes for tests that must not call AWS."""
import copy
import io
import json

from app.kb import Passage


def tool_call(name, args, use_id="t1"):
    """A Converse response in which the model calls one tool."""
    return {"output": {"message": {"role": "assistant",
                                   "content": [{"toolUse": {"toolUseId": use_id, "name": name, "input": args}}]}},
            "usage": {"inputTokens": 100, "outputTokens": 20}, "stopReason": "tool_use"}


class ScriptedClient:
    """Plays back Converse responses in order and records every request."""
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def converse(self, **kwargs):
        # Snapshot: the caller keeps appending to the same messages list after the call.
        self.requests.append(copy.deepcopy(kwargs))
        return self.responses.pop(0)


class FakeSearch:
    """Stands in for PolicySearch: returns fixed passages, numbered S1, S2..."""
    def __init__(self, texts=None, **_):  # search_factory passes reported_at= and log=
        self.texts = texts or [("Riverside Homes repairs policy, RHP-8", "A contained leak is P3.")]
        self.passages = {}
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        found = []
        for source, text in self.texts:
            existing = next((p for p in self.passages.values() if p.text == text), None)
            if existing:
                found.append(existing)
                continue
            p = Passage(id=f"S{len(self.passages) + 1}", source=source, uri="s3://b/kb/x", page=None,
                        score=0.9, text=text)
            self.passages[p.id] = p
            found.append(p)
        return found


class FakeTitan:
    """bedrock-runtime invoke_model for Titan V2: a vector derived from the text."""
    def __init__(self, dimensions=256, fail_after=None, wrong_length=False):
        self.dimensions, self.fail_after, self.wrong_length = dimensions, fail_after, wrong_length
        self.requests = []

    def invoke_model(self, **kw):
        body = json.loads(kw["body"])
        self.requests.append({**kw, "body": body})
        if self.fail_after is not None and len(self.requests) > self.fail_after:
            raise RuntimeError("Titan unavailable")
        n = body["dimensions"] - (1 if self.wrong_length else 0)
        vec = [float((hash(body["inputText"]) >> i) % 7) for i in range(n)]
        payload = {"embedding": vec, "inputTextTokenCount": len(body["inputText"].split())}
        return {"body": io.BytesIO(json.dumps(payload).encode())}


class FakeVectors:
    """The s3vectors calls we use, in memory."""
    def __init__(self):
        self.store = {}
        self.calls = []

    def put_vectors(self, vectorBucketName, indexName, vectors):
        self.calls.append(("put", len(vectors)))
        assert len(vectors) <= 500
        for v in vectors:
            assert set(v["data"]) == {"float32"}
            self.store[v["key"]] = {"data": v["data"]["float32"], "metadata": v["metadata"]}
        return {}

    def delete_vectors(self, vectorBucketName, indexName, keys):
        self.calls.append(("delete", len(keys)))
        assert len(keys) <= 500
        for k in keys:
            self.store.pop(k, None)
        return {}

    def list_vectors(self, vectorBucketName, indexName, maxResults=1000, nextToken=None, returnMetadata=False):
        keys = sorted(self.store)
        start = int(nextToken or 0)
        page = keys[start:start + maxResults]
        out = {"vectors": [{"key": k, **({"metadata": self.store[k]["metadata"]} if returnMetadata else {})}
                           for k in page]}
        if start + maxResults < len(keys):
            out["nextToken"] = str(start + maxResults)
        return out

    def writes(self):
        return sum(n for op, n in self.calls if op == "put")

    def deletes(self):
        return sum(n for op, n in self.calls if op == "delete")
