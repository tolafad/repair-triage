"""Input validation: runs before any model call. Spec: test-plan E7, E8, E9."""
from pathlib import Path

import pytest

from app.validation import ValidationError, validate_submission

PHOTOS = Path(__file__).resolve().parents[1] / "photos"
KNOWN = {"RH-10482", "RH-20117", "RH-30555"}


def photo(name):
    return (name, (PHOTOS / name).read_bytes())


def check(text="Kitchen tap has been dripping for a week.", ref="RH-20117", photos=()):
    return validate_submission(text=text, property_ref=ref, photos=list(photos), known_refs=KNOWN)


def test_valid_submission_passes():
    check(photos=[photo("tap-drip.png")])


def test_no_photo_is_allowed():                 # E1
    check()


def test_text_file_renamed_jpg_is_rejected():   # E7
    with pytest.raises(ValidationError, match="photo"):
        check(photos=[photo("not-an-image.jpg")])


def test_oversized_photo_is_rejected():         # E8
    with pytest.raises(ValidationError, match="5 MB"):
        check(photos=[photo("huge.jpg")])


def test_more_than_three_photos_is_rejected():
    with pytest.raises(ValidationError, match="3"):
        check(photos=[photo("tap-drip.png")] * 4)


def test_unknown_property_is_rejected():        # E9
    with pytest.raises(ValidationError, match="property"):
        check(ref="RH-99999")


@pytest.mark.parametrize("ref", ["rh-20117", "RH-2011", "RH20117", "RH-201170", ""])
def test_malformed_property_ref_is_rejected(ref):
    with pytest.raises(ValidationError):
        check(ref=ref)


@pytest.mark.parametrize("text", ["", "   ", "leak"])
def test_empty_or_too_short_text_is_rejected(text):
    with pytest.raises(ValidationError):
        check(text=text)


def test_too_long_text_is_rejected():
    with pytest.raises(ValidationError):
        check(text="x" * 5001)


def test_returns_detected_image_formats():
    result = check(photos=[photo("tap-drip.png"), photo("blurry.jpg")])
    assert [p.format for p in result.photos] == ["png", "jpeg"]
