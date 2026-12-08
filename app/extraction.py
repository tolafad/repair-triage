"""Step 3: tenant's text -> ReportFacts, using forced tool use.

The model must fill the ReportFacts schema. Its answer is validated by pydantic;
an answer that doesn't fit is a failed extraction (the case goes to review),
never something patched up here.
"""
import re
from pathlib import Path

from pydantic import ValidationError

from app.bedrock import Bedrock, CallLog, forced_tool, schema_for, tool_input
from app.rules.models import ReportFacts

PROMPT_VERSION = "extraction_v3"
PROMPTS = Path(__file__).resolve().parent / "prompts"
TOOL_NAME = "record_report"


class ExtractionFailed(Exception):
    """The model's answer could not be used. Holds the raw answer for the trace."""
    def __init__(self, message: str, raw=None):
        super().__init__(message)
        self.raw = raw


def load_prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def wrap_report(text: str) -> str:
    """Put the tenant's text inside <report> tags. Any report tags the tenant typed
    are neutralised so the text can't close the tag and add its own instructions."""
    safe = re.sub(r"</?\s*report\s*>", "[tag removed]", text, flags=re.IGNORECASE)
    return f"<report>\n{safe}\n</report>"


def extract_report(bedrock: Bedrock, log: CallLog, text: str) -> ReportFacts:
    messages = [{"role": "user", "content": [{"text": wrap_report(text)}]}]
    tool = forced_tool(TOOL_NAME, "Record the facts extracted from the tenant's repair report.",
                       schema_for(ReportFacts))
    response = bedrock.converse("extraction", log, messages, system=load_prompt(PROMPT_VERSION), prompt_version=PROMPT_VERSION,
                                tool_config=tool, max_tokens=1500)

    if response.get("stopReason") == "max_tokens":
        raise ExtractionFailed("Model answer was cut off (max_tokens)")
    try:
        raw = tool_input(response, TOOL_NAME)
    except ValueError as err:
        raise ExtractionFailed(str(err)) from err
    try:
        facts = ReportFacts.model_validate(raw)
    except ValidationError as err:
        raise ExtractionFailed(f"Answer did not match the schema: {err.error_count()} error(s)", raw) from err

    if facts.is_repair_report and not facts.issues:
        raise ExtractionFailed("Marked as a repair report but no issues recorded", raw)
    return facts
