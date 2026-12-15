"""Observability (R4, F3): LangSmith EU traces with identifiers masked; request IDs.

Only identifiers are masked (see PATTERNS). The tenant's report, officers' questions,
household details and passages are sent otherwise as written.

Off unless TRACING=langsmith. When on:
  - the endpoint is fixed to LangSmith's EU region; anything else is refused at start-up;
  - the key is read from SSM (/gde-final/langsmith-api-key), never from a file;
  - every span's inputs and outputs pass through mask() on the client (hide_inputs /
    hide_outputs), so masking can't be forgotten at a call site. LangGraph's own node spans
    use the same client (LangChain takes the client from the tracing context);
  - LangSmith's own switch (LANGSMITH_TRACING / LANGCHAIN_TRACING_V2) is refused: it would
    trace with a default client, unmasked and possibly to the US endpoint.
A tracing failure never fails a case or an answer (Q10): it is logged and the work goes on.
"""
from __future__ import annotations

import contextlib
import dataclasses
import contextvars
import logging
import os
import re
from typing import Any, Iterator

EU_ENDPOINT = "https://eu.api.smith.langchain.com"
KEY_PARAMETER = "/gde-final/langsmith-api-key"
LANGSMITH_SWITCHES = ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING")
ENDPOINT_VARS = ("LANGSMITH_ENDPOINT", "LANGCHAIN_ENDPOINT")

log = logging.getLogger("app.tracing")
request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)


class TracingConfigError(RuntimeError):
    """Tracing was asked for but can't be set up safely: the app doesn't start."""


# --- masking (F3) -------------------------------------------------------------------------------

# A name is up to three capitalised words. A word may hold capitals, hyphens and apostrophes, straight
# or curly (Word turns ' into the curly one): McDonald, O'Brien, O\u2019Neill, Al-Hassan, Fitz-Gerald;
# lowercase particles (de, van, ...) may come first. Test plan AO1.
_WORD = r"(?:(?:de|del|della|di|da|van|von|der|den|ter|le|la|el|al|bin|ibn)\s+)*[A-Z][A-Za-z'\u2019\-]+"
_NAME = rf"{_WORD}(?:\s+{_WORD}){{0,2}}"
_TITLES = "Mr|Mrs|Ms|Miss|Mx|Dr|MR|MRS|MS|MISS|MX|DR"
PATTERNS = [
    # Secrets first (R4: protect secrets in logs): keys, tokens, passwords, private-key headers (test plan AO2).
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "[SECRET]"),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), "[SECRET]"),
    (re.compile(r"\blsv2_[A-Za-z0-9_]+"), "[SECRET]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), "[SECRET]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{20,}", re.I), "Bearer [SECRET]"),
    (re.compile(r"\b(password|passwd|pwd|secret|api[_-]?key|token)(\s*[=:]\s*)\S+", re.I), r"\1\2[SECRET]"),
    (re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+"), "[EMAIL]"),
    (re.compile(r"\bRH-?\d{3,6}\b", re.I), "[PROPERTY]"),
    (re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b", re.I), "[POSTCODE]"),
    (re.compile(r"(?<!\w)(?:\+44\s?|0)\d(?:[\s\-]?\d){8,9}\b"), "[PHONE]"),   # separators only between digits
    (re.compile(rf"\b({_TITLES})\.?\s+{_NAME}"), r"\1 [NAME]"),
    (re.compile(rf"\b((?:[Mm]y name is|[Mm]y name's|I'm|I am|[Tt]his is|[Ss]igned)\s+){_NAME}"), r"\1[NAME]"),
]


def mask_text(text: str) -> str:
    for pattern, repl in PATTERNS:
        text = pattern.sub(repl, text)
    return text


def mask(value: Any) -> Any:
    """Masked copy at any depth. Bytes (photos) become their size; nothing else is dropped."""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, (bytes, bytearray)):
        return {"bytes": len(value)}
    if isinstance(value, dict):
        return {k: mask(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [mask(v) for v in value]
    if hasattr(value, "model_dump"):
        return mask(value.model_dump(mode="json"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return mask(dataclasses.asdict(value))
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # Anything else (datetimes, CallLog, search objects, ...) would be serialised by LangSmith
    # as-is: send its masked text form instead. Found by Q7: the workflow's `sub` dataclass
    # carried the raw tenant text in every LangGraph node span.
    return mask_text(str(value))


# --- tracers -----------------------------------------------------------------------------------


class Span:
    """What a `with tracer.span(...)` block gets: call end() with the outputs."""
    def __init__(self, run=None):
        self.run, self.outputs = run, None

    def end(self, outputs: dict) -> None:
        self.outputs = outputs
        if self.run is not None:
            try:
                self.run.end(outputs=outputs)
            except Exception:
                log.warning("tracing: could not end span", exc_info=True)


class NullTracer:
    """Tracing off: spans cost nothing and send nothing."""
    enabled = False

    @contextlib.contextmanager
    def span(self, name: str, run_type: str = "chain", inputs: dict | None = None,
             metadata: dict | None = None) -> Iterator[Span]:
        yield Span()


class LangSmithTracer:
    enabled = True

    def __init__(self, client, project: str):
        self.client, self.project = client, project

    @contextlib.contextmanager
    def span(self, name: str, run_type: str = "chain", inputs: dict | None = None,
             metadata: dict | None = None) -> Iterator[Span]:
        from langsmith import run_helpers
        md = {**(metadata or {}), **({"request_id": request_id.get()} if request_id.get() else {})}
        try:
            ctx = run_helpers.tracing_context(enabled=True, client=self.client, project_name=self.project)
            ctx.__enter__()
            tr = run_helpers.trace(name, run_type, inputs=inputs or {}, metadata=md,
                                   client=self.client, project_name=self.project)
            run = tr.__enter__()
        except Exception:   # Q10: tracing must never stop the work
            log.warning("tracing: could not start span %s", name, exc_info=True)
            yield Span()
            return
        span = Span(run)
        error = None
        try:
            yield span
        except BaseException as exc:
            error = exc
            raise
        finally:
            try:
                if error is not None:
                    tr.__exit__(type(error), error, error.__traceback__)
                else:
                    tr.__exit__(None, None, None)
                ctx.__exit__(None, None, None)
            except Exception:
                log.warning("tracing: could not close span %s", name, exc_info=True)


_tracer: NullTracer | LangSmithTracer = NullTracer()


def tracer():
    return _tracer


def set_tracer(t) -> None:
    global _tracer
    _tracer = t


def check_environment(environ=os.environ) -> None:
    """Refuse settings that would send traces past our masked EU client."""
    on = [v for v in LANGSMITH_SWITCHES if environ.get(v, "").lower() in ("true", "1", "yes")]
    if on:
        raise TracingConfigError(f"{', '.join(on)} is set: that traces with LangSmith's default client, "
                                 "unmasked. Unset it and use TRACING=langsmith (F3).")
    for var in ENDPOINT_VARS:
        if environ.get(var) and environ[var].rstrip("/") != EU_ENDPOINT:
            raise TracingConfigError(f"{var} is {environ[var]}: only the EU endpoint {EU_ENDPOINT} is allowed (F3).")


def configure(mode: str, project: str, ssm_client=None, client_factory=None):
    """Set the app's tracer from TRACING. Raises TracingConfigError if 'langsmith' can't be set up safely."""
    check_environment()
    if mode in ("", "off"):
        set_tracer(NullTracer())
        return _tracer
    if mode != "langsmith":
        raise TracingConfigError(f"TRACING must be 'off' or 'langsmith', not {mode!r}")
    try:
        if ssm_client is None:
            import boto3

            from app import config
            ssm_client = boto3.client("ssm", region_name=config.AWS_REGION)
        key = ssm_client.get_parameter(Name=KEY_PARAMETER, WithDecryption=True)["Parameter"]["Value"]
    except Exception as exc:
        raise TracingConfigError(f"TRACING=langsmith but the key {KEY_PARAMETER} can't be read "
                                 f"({type(exc).__name__}); not starting untraced.") from None
    if client_factory is None:
        from langsmith import Client as client_factory
    client = client_factory(api_url=EU_ENDPOINT, api_key=key, hide_inputs=mask, hide_outputs=mask,
                            hide_metadata=mask)
    set_tracer(LangSmithTracer(client, project))
    log.info("tracing: LangSmith EU, project %s", project)
    return _tracer


def flush() -> None:
    """Send any traces still buffered (command-line tools exit before the background sender)."""
    client = getattr(_tracer, "client", None)
    if client is not None:
        try:
            client.flush()
        except Exception:
            log.warning("tracing: flush failed", exc_info=True)
