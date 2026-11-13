"""vision.py without AWS."""
import io
from pathlib import Path

import pytest
from PIL import Image

from app.bedrock import Bedrock, CallLog
from app.validation import Photo
from app.vision import MAX_EDGE, PhotoAnalysisFailed, analyse_photo, downscale

PHOTOS = Path(__file__).resolve().parents[1] / "photos"


def answer(tool_input, stop="tool_use"):
    return {"output": {"message": {"content": [{"toolUse": {"name": "record_photo", "input": tool_input}}]}},
            "usage": {"inputTokens": 1600, "outputTokens": 120}, "stopReason": stop}


class FakeClient:
    def __init__(self, response):
        self.response = response

    def converse(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def photo(name, fmt="png"):
    return Photo(name=name, data=(PHOTOS / name).read_bytes(), format=fmt)


def run(response, p=None):
    client = FakeClient(response)
    log = CallLog()
    result = analyse_photo(Bedrock(client=client, model_id="m", sleep=lambda s: None), log,
                           p or photo("tap-drip.png"), "Kitchen tap dripping.")
    return result, client.kwargs, log


def test_valid_answer(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    result, sent, log = run(answer({"matches_description": True, "summary": "A dripping tap"}))
    assert result.matches_description and log.calls[0].purpose == "photo:tap-drip.png"
    content = sent["messages"][0]["content"]
    assert content[0]["image"]["format"] == "png"
    assert content[1]["text"].startswith("<report>")
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": "record_photo"}}


def test_bad_answer_fails_loudly(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    with pytest.raises(PhotoAnalysisFailed):
        run(answer({"matches_description": "maybe", "hazards_seen": ["dragon"]}))


def test_large_image_is_downscaled():
    big = Image.new("RGB", (3000, 2000), "white")
    buf = io.BytesIO()
    big.save(buf, format="PNG")
    small = Image.open(io.BytesIO(downscale(Photo("big.png", buf.getvalue(), "png"))))
    assert max(small.size) == MAX_EDGE and small.format == "PNG"


def test_small_image_is_sent_unchanged():
    p = photo("tap-drip.png")
    assert downscale(p) == p.data
