"""Q13 / F15: does Bedrock prompt caching apply to our prompts on Haiku 4.5 (eu-west-2)?

Sends each prompt twice with a cachePoint after the system prompt and prints the cache tokens
Bedrock reports (cacheWriteInputTokens on the first call, cacheReadInputTokens on the second).
  real    : the triage agent's system prompt (app/prompts/agent_v2.md), as sent today
  padded  : the same prompt repeated past the 4,096-token minimum for Haiku 4.5, to show caching
            does work for this model and region once a prefix is long enough (synthetic)
Four small calls, about $0.02.

    $env:AWS_PROFILE = "personal"
    uv run python tools/check_prompt_cache.py --out evidence/43-prompt-cache.json
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.bedrock import cost_usd  # noqa: E402

QUESTION = "Leak dripping into a bucket under the kitchen sink. Reply with one word: OK."


def request(system_text: str) -> dict:
    return {"modelId": config.MODEL_ID,
            "system": [{"text": system_text}, {"cachePoint": {"type": "default"}}],
            "messages": [{"role": "user", "content": [{"text": QUESTION}]}],
            "inferenceConfig": {"maxTokens": 10, "temperature": 0.0}}


def usage_row(name: str, attempt: int, usage: dict) -> dict:
    return {"prompt": name, "call": attempt, "input_tokens": usage.get("inputTokens", 0),
            "cache_write_tokens": usage.get("cacheWriteInputTokens", 0),
            "cache_read_tokens": usage.get("cacheReadInputTokens", 0),
            "cost_usd_uncached_price": cost_usd(usage.get("inputTokens", 0) + usage.get("cacheWriteInputTokens", 0)
                                                + usage.get("cacheReadInputTokens", 0), usage.get("outputTokens", 0))}


def prompts() -> dict[str, str]:
    real = (ROOT / "app/prompts/agent_v2.md").read_text(encoding="utf-8")
    return {"real": real, "padded": "\n\n".join([real] * 14)}


def run(client) -> list[dict]:
    rows = []
    for name, text in prompts().items():
        for attempt in (1, 2):
            rows.append(usage_row(name, attempt, client.converse(**request(text)).get("usage", {})))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    import boto3
    session = boto3.Session(region_name=config.AWS_REGION)
    print(f"Account {session.client('sts').get_caller_identity()['Account']} · {config.AWS_REGION} · {config.MODEL_ID}")
    rows = run(session.client("bedrock-runtime"))
    for r in rows:
        print(f"{r['prompt']:7} call {r['call']}: input {r['input_tokens']:5}  cache write {r['cache_write_tokens']:5}  "
              f"cache read {r['cache_read_tokens']:5}")
    if args.out:
        Path(args.out).write_text(json.dumps(rows, indent=2), encoding="utf-8")
        print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
