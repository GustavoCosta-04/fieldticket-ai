"""C3 GenAI Extraction Service.

Turns ticket and nameplate images into CandidateFields: value, confidence (0-100), and a
source reference (document + bounding box). Output is untrusted input (Section 8.7 C2): it is
schema-validated here, and a batch with any invalid field is rejected whole (PR-03).

Two extractors share one interface:

* ClaudeExtractor: calls a Claude vision model (needs ANTHROPIC_API_KEY or an
  `ant auth login` profile).
* SimulatedExtractor: offline. Replays a recorded model output stored next to each synthetic
  sample ticket in sample_data/tickets/. It only knows the sample images; any other image
  raises ExtractionError, which sends the case to manual entry (NFR-18). It exists so the
  demo and tests run without a key, and it never claims to measure AI accuracy.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .config import PROJECT_ROOT
from .ticket_schema import ALL_FIELDS, FIELD_NAMES

PROMPT_VERSION = "p-1"
SAMPLE_DIR = PROJECT_ROOT / "sample_data" / "tickets"


class ExtractionError(Exception):
    """Timeout, provider error, refusal, or invalid output. The case goes to
    EXTRACTION_FAILED and then to manual entry (Section 7.7)."""


@dataclass(frozen=True)
class DocumentInput:
    doc_id: str
    type: str
    path: Path
    mime_type: str


@dataclass(frozen=True)
class ExtractedField:
    field_name: str
    value: str | None
    confidence: int
    unreadable: bool
    doc_id: str
    region: tuple[float, float, float, float]


@dataclass(frozen=True)
class ExtractionResult:
    fields: list[ExtractedField]
    extractor_version: str
    prompt_version: str


class Extractor(Protocol):
    name: str

    def extract(self, documents: list[DocumentInput]) -> ExtractionResult: ...


# ---- validation (PR-01, PR-03) --------------------------------------------------------

def validate_batch(raw: Any, documents: list[DocumentInput]) -> list[ExtractedField]:
    """Check model output field by field. Any problem rejects the whole batch."""
    doc_ids = {d.doc_id for d in documents}
    if not isinstance(raw, dict) or not isinstance(raw.get("fields"), list):
        raise ExtractionError("output must be an object with a 'fields' list")
    seen: set[str] = set()
    out: list[ExtractedField] = []
    for i, item in enumerate(raw["fields"]):
        where = f"fields[{i}]"
        if not isinstance(item, dict):
            raise ExtractionError(f"{where} is not an object")
        name = item.get("field_name")
        if name not in FIELD_NAMES:
            raise ExtractionError(f"{where}: unknown field_name {name!r}")
        if name in seen:
            raise ExtractionError(f"{where}: duplicate field {name}")
        seen.add(name)
        conf = item.get("confidence")
        if not isinstance(conf, int) or isinstance(conf, bool) or not 0 <= conf <= 100:
            raise ExtractionError(f"{where} ({name}): confidence must be an integer 0-100")
        unreadable = item.get("unreadable")
        if not isinstance(unreadable, bool):
            raise ExtractionError(f"{where} ({name}): unreadable must be true or false")
        value = item.get("value")
        if value is not None and not isinstance(value, str):
            raise ExtractionError(f"{where} ({name}): value must be a string or null")
        if unreadable and value not in (None, ""):
            raise ExtractionError(f"{where} ({name}): an unreadable field must not carry a value")
        if not unreadable and (value is None or not value.strip()):
            raise ExtractionError(f"{where} ({name}): empty value must be marked unreadable")
        if item.get("doc_id") not in doc_ids:
            raise ExtractionError(f"{where} ({name}): source doc_id is missing or unknown")
        region = item.get("region")
        if (
            not isinstance(region, list)
            or len(region) != 4
            or not all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in region)
            or not (region[0] < region[2] and region[1] < region[3])
        ):
            raise ExtractionError(f"{where} ({name}): region must be [x0, y0, x1, y1] fractions")
        out.append(
            ExtractedField(
                field_name=name,
                value=None if unreadable else value.strip(),
                confidence=0 if unreadable else conf,
                unreadable=unreadable,
                doc_id=item["doc_id"],
                region=tuple(float(v) for v in region),  # type: ignore[arg-type]
            )
        )
    return out


# ---- simulated (offline) --------------------------------------------------------------

def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SimulatedExtractor:
    """Replays a recorded output for known synthetic sample images (matched by SHA-256)."""

    name = "simulated"

    def __init__(self, sample_dir: Path = SAMPLE_DIR) -> None:
        self._by_hash: dict[str, dict[str, Any]] = {}
        for sidecar in sorted(sample_dir.glob("*.simulated.json")):
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            self._by_hash[data["image_sha256"]] = data

    def extract(self, documents: list[DocumentInput]) -> ExtractionResult:
        ticket = next((d for d in documents if d.type == "ticket"), None)
        if ticket is None:
            raise ExtractionError("no ticket image was submitted")
        recorded = self._by_hash.get(_sha256(ticket.path))
        if recorded is None:
            raise ExtractionError(
                "simulated extractor has no recorded output for this image "
                "(only the synthetic sample tickets are known); use manual entry"
            )
        behavior = recorded.get("behavior", "normal")
        if behavior == "timeout":
            raise ExtractionError("simulated provider timeout (recorded scenario)")
        # Recorded outputs name their source as "ticket" or "nameplate"; bind those names to
        # the doc_ids of this submission. A missing nameplate photo leaves the name unbound,
        # and validation then rejects the batch like any other bad source reference.
        by_type = {d.type: d.doc_id for d in documents}
        raw = {
            "fields": [
                {**f, "doc_id": by_type.get(f["doc_id"], f["doc_id"])}
                for f in recorded["output"]["fields"]
            ]
        }
        fields = validate_batch(raw, documents)
        return ExtractionResult(fields, extractor_version="simulated-1", prompt_version=PROMPT_VERSION)


# ---- Claude ---------------------------------------------------------------------------

_FIELD_GUIDE = "\n".join(f"- {name}: {label}" for name, label in ALL_FIELDS)

SYSTEM_PROMPT = f"""You transcribe handwritten service tickets from commercial HVAC technicians.
Your output is a candidate draft. A dispatch coordinator checks every field against the image
before anything is billed, so accuracy about what is actually written matters more than
completeness.

Rules:
- Copy what is written. Do not correct spelling, complete partial numbers, or infer values
  from other fields. A model or serial number with one unclear character is unreadable, not a
  best guess.
- If a field appears on the ticket but you cannot read it reliably, return it with
  unreadable=true and value=null.
- If a field does not appear on the ticket at all (for example, there is no third part line),
  leave it out.
- Dates as YYYY-MM-DD. Yes/no fields as "yes" or "no". labor_hours, refrigerant_qty_lb and
  part quantities as plain numbers.
- confidence: an integer 0-100, your honest estimate that the value exactly matches what is
  written. Use lower numbers for messy handwriting.
- doc_id: the id of the image the value came from (given before each image).
- region: [x0, y0, x1, y1], the box around the handwriting the value came from, as fractions of
  that image's width and height (0 to 1).

Fields:
{_FIELD_GUIDE}
"""

_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "fields": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field_name": {"type": "string", "enum": sorted(FIELD_NAMES)},
                    "value": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    "confidence": {"type": "integer"},
                    "unreadable": {"type": "boolean"},
                    "doc_id": {"type": "string"},
                    "region": {"type": "array", "items": {"type": "number"}},
                },
                "required": ["field_name", "value", "confidence", "unreadable", "doc_id", "region"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["fields"],
    "additionalProperties": False,
}


class ClaudeExtractor:
    name = "claude"

    def __init__(self, model: str = "claude-opus-5-5", timeout_s: float = 60.0) -> None:
        import anthropic  # imported here so the offline mode does not need the SDK

        self._anthropic = anthropic
        self.model = model
        # One retry at most, so a slow provider reaches the manual-entry fallback quickly.
        self.client = anthropic.Anthropic(timeout=timeout_s, max_retries=1)

    def extract(self, documents: list[DocumentInput]) -> ExtractionResult:
        anthropic = self._anthropic
        content: list[dict[str, Any]] = []
        for doc in documents:
            content.append({"type": "text", "text": f"doc_id={doc.doc_id} ({doc.type} image):"})
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": doc.mime_type,
                        "data": base64.standard_b64encode(doc.path.read_bytes()).decode("ascii"),
                    },
                }
            )
        content.append({"type": "text", "text": "Transcribe this service ticket."})

        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": content}],
                output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": _OUTPUT_SCHEMA},
                },
                # If a safety classifier declines, the API retries on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.APITimeoutError as exc:
            raise ExtractionError("model provider timed out") from exc
        except anthropic.APIConnectionError as exc:
            raise ExtractionError("could not reach the model provider") from exc
        except anthropic.AuthenticationError as exc:
            raise ExtractionError("model provider rejected the credentials") from exc
        except anthropic.RateLimitError as exc:
            raise ExtractionError("model provider rate limit reached") from exc
        except anthropic.APIStatusError as exc:
            raise ExtractionError(f"model provider error {exc.status_code}") from exc

        if response.stop_reason == "refusal":
            raise ExtractionError("the model declined this request")
        if response.stop_reason == "max_tokens":
            raise ExtractionError("model output was cut off")
        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise ExtractionError("model returned no output")
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ExtractionError("model output was not valid JSON") from exc
        fields = validate_batch(raw, documents)
        return ExtractionResult(fields, extractor_version=response.model, prompt_version=PROMPT_VERSION)


def make_extractor(kind: str, *, model: str = "claude-opus-5-5", timeout_s: float = 60.0) -> Extractor:
    if kind == "claude":
        return ClaudeExtractor(model=model, timeout_s=timeout_s)
    if kind == "simulated":
        return SimulatedExtractor()
    raise ValueError(f"unknown extractor {kind!r} (use 'simulated' or 'claude')")
