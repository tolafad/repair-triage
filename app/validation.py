"""Input validation. Runs before any model call, so bad input costs nothing.

Messages are user-facing: they say what is wrong and what to do, and each
failure has its own message (no bad input falls through to a message about a
different problem).
"""
import re
from dataclasses import dataclass, field

MAX_PHOTOS = 3
MAX_PHOTO_BYTES = 5 * 1024 * 1024          # 5 MB
MIN_TEXT, MAX_TEXT = 10, 5000
PROPERTY_REF = re.compile(r"RH-\d{5}")


class ValidationError(ValueError):
    """A problem with the submission that the person submitting it can fix."""


@dataclass
class Photo:
    name: str
    data: bytes
    format: str                              # "jpeg" | "png" | "webp", as Bedrock expects


@dataclass
class ValidSubmission:
    text: str
    property_ref: str
    photos: list[Photo] = field(default_factory=list)


def detect_image_format(data: bytes) -> str | None:
    """Image type from the file's first bytes ("magic numbers"), not its name.
    A text file renamed to .jpg is still a text file (test E7)."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def validate_submission(text: str, property_ref: str,
                        photos: list[tuple[str, bytes]], known_refs: set[str]) -> ValidSubmission:
    ref = (property_ref or "").strip()
    if not PROPERTY_REF.fullmatch(ref):
        raise ValidationError("That property reference isn't valid. It looks like RH-12345.")
    if ref not in known_refs:
        raise ValidationError("We can't find that property reference. Please check it and try again.")

    body = (text or "").strip()
    if len(body) < MIN_TEXT:
        raise ValidationError("Please describe the problem in a few words.")
    if len(body) > MAX_TEXT:
        raise ValidationError(f"Please keep the description under {MAX_TEXT} characters.")

    if len(photos) > MAX_PHOTOS:
        raise ValidationError(f"You can add up to {MAX_PHOTOS} photos.")

    checked: list[Photo] = []
    for name, data in photos:
        if len(data) > MAX_PHOTO_BYTES:
            raise ValidationError(f"Photos must be under 5 MB. '{name}' is too large.")
        fmt = detect_image_format(data)
        if fmt is None:
            raise ValidationError(f"This file isn't a photo we can read: '{name}'. Use JPEG, PNG or WebP.")
        checked.append(Photo(name=name, data=data, format=fmt))

    return ValidSubmission(text=body, property_ref=ref, photos=checked)
