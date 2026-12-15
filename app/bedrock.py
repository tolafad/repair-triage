"""The one place the app calls the model.

- Forced tool use: the model must answer by filling a JSON schema.
- Retries with backoff for throttling and outages, done here (not inside boto3)
  so every attempt is visible in the case's trace.
- Every call recorded: purpose, tokens, latency, cost, attempts, outcome.
- Fault injection for testing the failure path (test plan E12):
    FAULT_INJECT=throttle     every call is throttled
    FAULT_INJECT=throttle:2   the first 2 attempts are throttled, then calls succeed
"""
import os
import time
from dataclasses import asdict, dataclass, field

import boto3
from botocore.config import Config
from botocore.exceptions import (ClientError, ConnectionClosedError, ConnectTimeoutError, EndpointConnectionError,
                                 ReadTimeoutError)

from app import config

RETRYABLE = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException",
             "InternalServerException"}
# botocore's own network errors are not ClientErrors, so they were not retried and not hidden:
# a read timeout (60 s) crashed the call instead of falling back (F2, test plan AJ).
# Missing credentials and other botocore errors are deliberately not listed: they fail loudly.
NETWORK_ERRORS = (ReadTimeoutError, ConnectTimeoutError, EndpointConnectionError, ConnectionClosedError)


class BedrockError(Exception):
    """The model call failed. The case goes to manual triage (or, after the rules, to review)."""


class BedrockUnavailable(BedrockError):
    """Throttling or an outage that persisted through every retry."""


class BedrockRequestRejected(BedrockError):
    """An error retrying can't fix: access denied, use-case form missing, wrong model ID.
    (9 Nov: an unhandled ResourceNotFoundException crashed a whole run instead of
    ending the case cleanly.)"""


@dataclass
class ModelCall:
    purpose: str                  # e.g. "extraction", "photo:tap-drip.png"
    model_id: str
    attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    stop_reason: str | None = None
    error: str | None = None
    prompt_version: str | None = None   # which prompt was sent (R4)


@dataclass
class CallLog:
    """All model calls for one case, so the case can report total tokens and cost."""
    calls: list[ModelCall] = field(default_factory=list)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(c.cost_usd for c in self.calls), 6)

    def as_dicts(self) -> list[dict]:
        return [asdict(c) for c in self.calls]


class _FaultInjector:
    """Raises ThrottlingException on demand, from the FAULT_INJECT setting."""
    def __init__(self):
        self.failed = 0

    def maybe_fail(self):
        setting = os.environ.get("FAULT_INJECT", "")
        if not setting.startswith("throttle"):
            return
        _, _, limit = setting.partition(":")
        if limit and self.failed >= int(limit):
            return
        self.failed += 1
        raise ClientError({"Error": {"Code": "ThrottlingException",
                                     "Message": "Injected fault (FAULT_INJECT)"}}, "Converse")


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    return round(input_tokens * config.PRICE_INPUT_PER_M / 1e6
                 + output_tokens * config.PRICE_OUTPUT_PER_M / 1e6, 6)


def forced_tool(name: str, description: str, schema: dict) -> dict:
    """Converse toolConfig that makes the model answer only by calling this one tool."""
    return {
        "tools": [{"toolSpec": {"name": name, "description": description,
                                "inputSchema": {"json": schema}}}],
        "toolChoice": {"tool": {"name": name}},
    }


def schema_for(model) -> dict:
    """JSON schema for a pydantic model, with $ref/$defs inlined and titles removed.
    A flat schema is the most widely accepted form for tool input schemas, and
    leaves only the field descriptions as guidance for the model."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            return {k: resolve(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


def tool_input(response: dict, name: str) -> dict:
    """The arguments the model passed to the named tool."""
    for block in response["output"]["message"]["content"]:
        use = block.get("toolUse")
        if use and use.get("name") == name:
            return use["input"]
    raise ValueError(f"Model did not call the tool '{name}'")


class Bedrock:
    def __init__(self, client=None, model_id: str | None = None, sleep=time.sleep):
        # boto3's own retries are off (max_attempts=1): retries happen in converse()
        # below, so each attempt is counted and logged.
        self.client = client or boto3.client(
            "bedrock-runtime", region_name=config.AWS_REGION,
            config=Config(retries={"max_attempts": 1, "mode": "standard"}, read_timeout=60))
        self.model_id = model_id or config.MODEL_ID
        self.sleep = sleep
        self.faults = _FaultInjector()

    def converse(self, purpose: str, log: CallLog, messages: list, system: str | None = None,
                 tool_config: dict | None = None, max_tokens: int = 1024,
                 temperature: float = 0.0, prompt_version: str | None = None) -> dict:
        """One model call, traced as an 'llm' span (inputs and outputs masked by the tracer's client)."""
        from app.tracing import tracer
        with tracer().span(f"bedrock:{purpose}", "llm",
                           inputs={"purpose": purpose, "system": system, "messages": messages},
                           metadata={"ls_model_name": self.model_id, "ls_provider": "amazon_bedrock",
                                     "prompt_version": prompt_version}) as span:
            response = None
            try:
                response = self._converse(purpose, log, messages, system, tool_config, max_tokens, temperature,
                                          prompt_version)
                return response
            finally:
                call = log.calls[-1]
                span.end({"output": (response or {}).get("output"), **asdict(call),
                          "usage_metadata": {"input_tokens": call.input_tokens, "output_tokens": call.output_tokens,
                                             "total_tokens": call.input_tokens + call.output_tokens}})

    def _converse(self, purpose: str, log: CallLog, messages: list, system: str | None,
                  tool_config: dict | None, max_tokens: int, temperature: float,
                  prompt_version: str | None) -> dict:
        call = ModelCall(purpose=purpose, model_id=self.model_id, prompt_version=prompt_version)
        log.calls.append(call)
        kwargs = {"modelId": self.model_id, "messages": messages,
                  "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature}}
        if system:
            kwargs["system"] = [{"text": system}]
        if tool_config:
            kwargs["toolConfig"] = tool_config

        start = time.perf_counter()
        for attempt in range(1, config.MAX_ATTEMPTS + 1):
            call.attempts = attempt
            try:
                self.faults.maybe_fail()
                response = self.client.converse(**kwargs)
                break
            except NETWORK_ERRORS as err:
                call.error = f"{type(err).__name__}: {err}"[:300]
                if attempt == config.MAX_ATTEMPTS:
                    call.latency_ms = int((time.perf_counter() - start) * 1000)
                    raise BedrockUnavailable(call.error) from err
                self.sleep(config.RETRY_BASE_SECONDS * 2 ** (attempt - 1))   # 2s, 4s, 8s
            except ClientError as err:
                code = err.response["Error"]["Code"]
                call.error = f"{code}: {err.response['Error'].get('Message', '')}"
                if code not in RETRYABLE or attempt == config.MAX_ATTEMPTS:
                    call.latency_ms = int((time.perf_counter() - start) * 1000)
                    if code in RETRYABLE:
                        raise BedrockUnavailable(call.error) from err
                    raise BedrockRequestRejected(call.error) from err
                self.sleep(config.RETRY_BASE_SECONDS * 2 ** (attempt - 1))   # 2s, 4s, 8s

        call.latency_ms = int((time.perf_counter() - start) * 1000)
        call.error = None
        usage = response.get("usage", {})
        call.input_tokens = usage.get("inputTokens", 0)
        call.output_tokens = usage.get("outputTokens", 0)
        call.cost_usd = cost_usd(call.input_tokens, call.output_tokens)
        call.stop_reason = response.get("stopReason")
        return response
