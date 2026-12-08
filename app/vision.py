"""Step 4: one photo -> PhotoFindings, using forced tool use.

Photos are downscaled before sending: Claude doesn't use detail beyond about
1568 px on the long edge, and smaller images cost fewer input tokens.
"""
import io

from PIL import Image
from pydantic import ValidationError

from app.bedrock import Bedrock, CallLog, forced_tool, schema_for, tool_input
from app.extraction import load_prompt, wrap_report
from app.rules.models import PhotoFindings
from app.validation import Photo

PROMPT_VERSION = "vision_v2"
TOOL_NAME = "record_photo"
MAX_EDGE = 1568


class PhotoAnalysisFailed(Exception):
    def __init__(self, message: str, raw=None):
        super().__init__(message)
        self.raw = raw


def downscale(photo: Photo) -> bytes:
    """Same format, long edge at most MAX_EDGE px. Unchanged if already small enough."""
    image = Image.open(io.BytesIO(photo.data))
    if max(image.size) <= MAX_EDGE:
        return photo.data
    image.thumbnail((MAX_EDGE, MAX_EDGE))
    out = io.BytesIO()
    if photo.format == "jpeg":
        image.convert("RGB").save(out, format="JPEG", quality=90)
    else:
        image.save(out, format=photo.format.upper())
    return out.getvalue()


def analyse_photo(bedrock: Bedrock, log: CallLog, photo: Photo, report_text: str) -> PhotoFindings:
    messages = [{"role": "user", "content": [
        {"image": {"format": photo.format, "source": {"bytes": downscale(photo)}}},
        {"text": wrap_report(report_text)},
    ]}]
    tool = forced_tool(TOOL_NAME, "Record what this photo shows, compared with the tenant's description.",
                       schema_for(PhotoFindings))
    response = bedrock.converse(f"photo:{photo.name}", log, messages,
                                system=load_prompt(PROMPT_VERSION), prompt_version=PROMPT_VERSION, tool_config=tool, max_tokens=800)

    if response.get("stopReason") == "max_tokens":
        raise PhotoAnalysisFailed("Model answer was cut off (max_tokens)")
    try:
        raw = tool_input(response, TOOL_NAME)
    except ValueError as err:
        raise PhotoAnalysisFailed(str(err)) from err
    try:
        return PhotoFindings.model_validate(raw)
    except ValidationError as err:
        raise PhotoAnalysisFailed(f"Answer did not match the schema: {err.error_count()} error(s)", raw) from err
