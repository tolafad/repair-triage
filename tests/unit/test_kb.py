"""kb.py without AWS: a fake bedrock-agent-runtime client."""
from app.kb import PolicySearch, source_name


def result(uri, text, score=0.5, page=None):
    meta = {"x-amz-bedrock-kb-document-page-number": float(page)} if page else {}
    return {"content": {"text": text}, "location": {"s3Location": {"uri": uri}}, "score": score, "metadata": meta}


class FakeClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def retrieve(self, **kwargs):
        self.calls.append(kwargs)
        return {"retrievalResults": self.responses.pop(0)}


POLICY = "s3://b/kb/riverside-homes-repairs-policy.md"
P1 = "s3://b/kb/govuk/awaabs-law-phase-1-guidance.pdf"


def test_passages_get_case_ids_sources_and_pages():
    client = FakeClient([result(POLICY, "RHP-8 leaks"), result(P1, "within 10 working days", page=7.0)])
    search = PolicySearch(client=client, kb_id="KB1", results=4)
    found = search.search("leak timescales")
    assert [p.id for p in found] == ["S1", "S2"]
    assert found[0].source == "Riverside Homes repairs policy"
    assert found[1].source == "GOV.UK Awaab's Law Phase 1 guidance" and found[1].page == 7
    assert client.calls[0]["knowledgeBaseId"] == "KB1"
    assert client.calls[0]["retrievalConfiguration"]["vectorSearchConfiguration"]["numberOfResults"] == 4


def test_same_chunk_from_a_second_query_keeps_its_id():
    client = FakeClient([result(POLICY, "RHP-8 leaks")], [result(POLICY, "RHP-8 leaks"), result(P1, "24 hours")])
    search = PolicySearch(client=client, kb_id="KB1")
    search.search("first")
    second = search.search("second")
    assert [p.id for p in second] == ["S1", "S2"]
    assert set(search.passages) == {"S1", "S2"}


def test_unknown_file_keeps_its_file_name():
    assert source_name("s3://b/kb/other.pdf") == "other.pdf"


def test_empty_result_is_an_empty_list():
    search = PolicySearch(client=FakeClient([]), kb_id="KB1")
    assert search.search("anything") == []
