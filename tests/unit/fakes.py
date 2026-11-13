"""Shared fakes for tests that must not call AWS."""
import copy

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
    def __init__(self, texts=None):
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
