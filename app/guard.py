"""Bedrock Guardrails, applied with ApplyGuardrail (no model call). Decision D17.

check_input:     prompt-attack filter on the tenant's report text.
check_grounding: is the agent's summary supported by the passages and facts it was given?
                 Both scores are recorded; neither flags a case unless
                 GROUNDING_FLAGS_REVIEW is set (D17 update). RELEVANCE would not be used even then: on 9 Nov a correct, fully supported summary scored grounding 0.99
                 but relevance 0.28, because a reviewer summary is not an answer to a question.

Both only DETECT: nothing is blocked. A prompt-attack hit adds a review reason. A real emergency
written with "ignore your instructions" in it (test E5) must still reach an officer as P1.
If the prompt-attack call itself fails, the case is flagged for a person to read rather than
treated as safe (fail towards review, not towards silence).
"""
import time
from dataclasses import dataclass

import boto3

from app import config
from app.bedrock import CallLog, ModelCall

MANIPULATION = ("Possible manipulation in the report text (prompt-attack filter, confidence {c}): "
                "read the tenant's words before acting; the priority was set by the rules, not by the text")
CHECK_UNAVAILABLE = "Manipulation check unavailable ({e}): read the tenant's words before acting"
UNGROUNDED = ("Summary may not be supported by its sources (grounding {g:.2f} < {gt:.2f}): "
              "check the citations before relying on it")
GROUNDING_UNAVAILABLE = "Grounding check unavailable ({e}): check the summary's citations before relying on it"
QUERY = "Explain to a repairs officer why this repair report received its priority, citing the policy."


def _ssm_value(name: str, ssm=None) -> str:
    ssm = ssm or boto3.client("ssm", region_name=config.AWS_REGION)
    return ssm.get_parameter(Name=name)["Parameter"]["Value"]


@dataclass
class Grounding:
    score: float
    relevance: float
    grounding_threshold: float
    passed: bool


class Guardrails:
    def __init__(self, client=None, guardrail_id: str | None = None, version: str | None = None, ssm=None):
        self.client = client or boto3.client("bedrock-runtime", region_name=config.AWS_REGION)
        self.id = guardrail_id or config.GUARDRAIL_ID or _ssm_value(config.GUARDRAIL_ID_PARAMETER, ssm)
        self.version = version or config.GUARDRAIL_VERSION or _ssm_value(config.GUARDRAIL_VERSION_PARAMETER, ssm)

    def _apply(self, purpose: str, log: CallLog, source: str, content: list) -> dict:
        call = ModelCall(purpose=purpose, model_id=f"guardrail:{self.id}:{self.version}", attempts=1)
        log.calls.append(call)
        start = time.perf_counter()
        try:
            response = self.client.apply_guardrail(guardrailIdentifier=self.id, guardrailVersion=self.version,
                                                   source=source, content=content, outputScope="FULL")
        except Exception as err:  # noqa: BLE001 - any failure is reported, never treated as "safe"
            call.error = f"{type(err).__name__}: {err}"
            raise
        finally:
            call.latency_ms = int((time.perf_counter() - start) * 1000)
        usage = response.get("usage", {})
        call.cost_usd = round(usage.get("contentPolicyUnits", 0) * config.PRICE_GUARD_CONTENT_PER_1K_UNITS / 1000
                              + usage.get("contextualGroundingPolicyUnits", 0)
                              * config.PRICE_GUARD_GROUNDING_PER_1K_UNITS / 1000, 6)
        call.stop_reason = response.get("action")
        return response

    def check_input(self, text: str, log: CallLog) -> str | None:
        """Review reason if the text looks like a prompt attack (or the check failed), else None."""
        try:
            response = self._apply("guardrail:input", log, "INPUT", [{"text": {"text": text}}])
        except Exception as err:  # noqa: BLE001
            return CHECK_UNAVAILABLE.format(e=type(err).__name__)
        for a in response.get("assessments", []):
            for f in a.get("contentPolicy", {}).get("filters", []):
                if f.get("type") == "PROMPT_ATTACK" and (f.get("detected") or f.get("action") == "BLOCKED"):
                    return MANIPULATION.format(c=f.get("confidence", "?"))
        return None

    def check_grounding(self, summary: str, sources: str, log: CallLog) -> tuple[str | None, Grounding | None]:
        """Review reason if the summary scores below the grounding threshold, plus the scores.
        Relevance is returned for the record only (see the module note)."""
        content = [{"text": {"text": sources[:100_000], "qualifiers": ["grounding_source"]}},
                   {"text": {"text": QUERY, "qualifiers": ["query"]}},
                   {"text": {"text": summary[:5_000], "qualifiers": ["guard_content"]}}]
        try:
            response = self._apply("guardrail:grounding", log, "OUTPUT", content)
        except Exception as err:  # noqa: BLE001
            return GROUNDING_UNAVAILABLE.format(e=type(err).__name__), None
        scores = {}
        for a in response.get("assessments", []):
            for f in a.get("contextualGroundingPolicy", {}).get("filters", []):
                scores[f["type"]] = f
        g, r = scores.get("GROUNDING", {}), scores.get("RELEVANCE", {})
        result = Grounding(score=float(g.get("score", 0.0)), relevance=float(r.get("score", 0.0)),
                           grounding_threshold=float(g.get("threshold", 0.0)),
                           passed=not (g.get("detected") or g.get("action") == "BLOCKED"))
        if result.passed:
            return None, result
        return UNGROUNDED.format(g=result.score, gt=result.grounding_threshold), result
