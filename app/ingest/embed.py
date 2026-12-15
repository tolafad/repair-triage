"""Embeddings with Titan Text Embeddings V2, and the embedding cache (F9).

Adapted from the class lab's embeddings.py. The cache key is SHA-256 of the model
signature (model ID, dimensions, normalisation) plus the embedding input, so:
- the same text is embedded once, however many times it is ingested, archived or
  restored;
- vectors from two embedding models or settings are never mixed.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from app import config
from app.bedrock import NETWORK_ERRORS, RETRYABLE

MODEL_ID = "amazon.titan-embed-text-v2:0"
DIMENSIONS = 1024        # the same as Project 2's Knowledge Base, so baseline and improved embed alike
TITAN_DIMENSIONS = (256, 512, 1024)
# Titan Text Embeddings V2 on-demand price, USD per million input tokens: $0.02 in Europe
# (London), eu-west-2. Checked 28 Nov 2026 on aws.amazon.com/bedrock/pricing (region selector).
PRICE_PER_M_TOKENS = 0.02


# The codes the chat model already retries, plus Titan's own timeout. Access and request errors
# are never retried or hidden (as for the rerank, F2).
RETRYABLE_CODES = RETRYABLE | {"ModelTimeoutException"}


class EmbeddingError(Exception):
    pass


class TitanEmbedder:
    def __init__(self, client=None, model_id: str = MODEL_ID, dimensions: int = DIMENSIONS, sleep=time.sleep):
        if dimensions not in TITAN_DIMENSIONS:
            raise ValueError(f"Titan V2 supports {TITAN_DIMENSIONS} dimensions, not {dimensions}")
        self.client = client or boto3.client("bedrock-runtime", region_name=config.AWS_REGION)
        self.model_id, self.dimensions, self.sleep = model_id, dimensions, sleep
        self.calls = 0
        self.input_tokens = 0

    @property
    def signature(self) -> str:
        spec = {"model": self.model_id, "dimensions": self.dimensions, "normalize": True}
        return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()

    @property
    def cost_usd(self) -> float:
        return round(self.input_tokens * PRICE_PER_M_TOKENS / 1e6, 6)

    def embed(self, text: str) -> list[float]:
        body = {"inputText": text, "dimensions": self.dimensions, "normalize": True}
        for attempt in range(1, config.MAX_ATTEMPTS + 1):
            try:
                response = self.client.invoke_model(modelId=self.model_id, contentType="application/json",
                                                    accept="application/json", body=json.dumps(body))
                break
            except NETWORK_ERRORS:   # a timeout is retried like a throttle (test plan AJ5)
                if attempt == config.MAX_ATTEMPTS:
                    raise
                self.sleep(config.RETRY_BASE_SECONDS * 2 ** (attempt - 1))
            except ClientError as err:
                code = err.response["Error"]["Code"]
                if code not in RETRYABLE_CODES or attempt == config.MAX_ATTEMPTS:
                    raise
                self.sleep(config.RETRY_BASE_SECONDS * 2 ** (attempt - 1))   # 2 s, 4 s, 8 s
        payload = json.loads(response["body"].read())
        self.calls += 1
        self.input_tokens += payload.get("inputTextTokenCount", 0)
        vector = payload.get("embedding") or []
        if len(vector) != self.dimensions:
            raise EmbeddingError(f"Titan returned {len(vector)} dimensions, expected {self.dimensions}")
        return vector


class EmbeddingCache:
    """Key -> vector, in SQLite. Kept in runs/ locally and on the instance's disk when deployed."""
    def __init__(self, path: Path | str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)  # used by the worker thread
        self.conn.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def get(self, key: str) -> list[float] | None:
        row = self.conn.execute("SELECT value FROM vectors WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, vector: list[float]) -> None:
        self.conn.execute("INSERT OR REPLACE INTO vectors VALUES (?, ?)", (key, json.dumps(vector)))
        self.conn.commit()


class CachedEmbedder:
    def __init__(self, embedder: TitanEmbedder, cache: EmbeddingCache):
        self.embedder, self.cache = embedder, cache
        self.embedded = 0
        self.cache_hits = 0

    @property
    def signature(self) -> str:
        return self.embedder.signature

    def key(self, text: str) -> str:
        return hashlib.sha256(f"{self.embedder.signature}\n{text}".encode("utf-8")).hexdigest()

    def embed(self, text: str) -> list[float]:
        key = self.key(text)
        vector = self.cache.get(key)
        if vector is not None:
            self.cache_hits += 1
            return vector
        vector = self.embedder.embed(text)  # raises before anything is cached
        self.cache.put(key, vector)
        self.embedded += 1
        return vector
