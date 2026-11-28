"""Q13: the prompt caching check builds the right requests and reads the cache fields. No AWS."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("cpc", Path(__file__).resolve().parents[2] / "tools/check_prompt_cache.py")
cpc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cpc)


class FakeClient:
    def __init__(self):
        self.requests = []

    def converse(self, **kw):
        self.requests.append(kw)
        n = len(self.requests)
        padded = len(kw["system"][0]["text"]) > 20000
        usage = {"inputTokens": 30, "outputTokens": 2}
        if padded:
            usage.update({"cacheWriteInputTokens": 5000} if n == 3 else {"cacheReadInputTokens": 5000})
        return {"usage": usage}


def test_q13_requests_have_a_cache_point_after_the_system_prompt_and_rows_read_cache_fields():
    client = FakeClient()
    rows = cpc.run(client)
    assert len(client.requests) == 4
    assert all(r["system"][1] == {"cachePoint": {"type": "default"}} for r in client.requests)
    assert len(cpc.prompts()["padded"]) > 4096 * 4          # past the Haiku 4.5 minimum (about 4 chars a token)
    assert [(r["prompt"], r["cache_write_tokens"], r["cache_read_tokens"]) for r in rows] == [
        ("real", 0, 0), ("real", 0, 0), ("padded", 5000, 0), ("padded", 0, 5000)]
