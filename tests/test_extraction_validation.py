"""T-03 (FR-02, PR-03): model output is untrusted. One bad field rejects the whole batch."""

from pathlib import Path

import pytest

from fieldticket.extraction import DocumentInput, ExtractionError, validate_batch

DOCS = [DocumentInput("d1", "ticket", Path("x.png"), "image/png")]


def good(**over):
    item = {"field_name": "client_name", "value": "Bayview", "confidence": 90,
            "unreadable": False, "doc_id": "d1", "region": [0.1, 0.1, 0.3, 0.15]}
    item.update(over)
    return item


def test_valid_batch_passes():
    fields = validate_batch({"fields": [good(), good(field_name="labor_hours", value="2")]}, DOCS)
    assert [f.field_name for f in fields] == ["client_name", "labor_hours"]


def test_unreadable_field_is_kept_without_a_value():
    (f,) = validate_batch({"fields": [good(value=None, unreadable=True, confidence=40)]}, DOCS)
    assert f.unreadable and f.value is None and f.confidence == 0


@pytest.mark.parametrize("bad,match", [
    (good(field_name="favorite_color"), "unknown field_name"),
    (good(confidence=101), "confidence"),
    (good(confidence="90"), "confidence"),
    (good(confidence=True), "confidence"),
    (good(doc_id="d-unknown"), "doc_id"),
    (good(region=None), "region"),
    (good(region=[0.5, 0.5, 0.2, 0.9]), "region"),
    (good(region=[0.1, 0.1, 1.4, 0.2]), "region"),
    (good(value=None), "unreadable"),
    (good(value="   "), "unreadable"),
    (good(unreadable=True), "must not carry a value"),
    (good(value=42), "string"),
])
def test_one_bad_field_rejects_the_whole_batch(bad, match):
    with pytest.raises(ExtractionError, match=match):
        validate_batch({"fields": [good(field_name="labor_hours", value="2"), bad]}, DOCS)


def test_duplicate_field_rejected():
    with pytest.raises(ExtractionError, match="duplicate"):
        validate_batch({"fields": [good(), good()]}, DOCS)


@pytest.mark.parametrize("raw", [None, [], {"fields": "x"}, {"other": []}])
def test_wrong_shape_rejected(raw):
    with pytest.raises(ExtractionError):
        validate_batch(raw, DOCS)
