"""Deterministic, review-only bindings for explicit PDF observations.

This module deliberately does not create technical facts.  It binds a manual
review instruction to one observation from one immutable PDF revision and emits
either a review candidate or a stable rejection receipt.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
import math
from typing import Iterable

from .pdf_observations import PdfObservation, PdfObservationBatch


class PdfEvidenceRejectionCode(StrEnum):
    INVALID_MAPPING = "PDF_EVIDENCE_INVALID_MAPPING"
    AMBIGUOUS_REVISION = "PDF_EVIDENCE_AMBIGUOUS_REVISION"
    SOURCE_MISMATCH = "PDF_EVIDENCE_SOURCE_MISMATCH"
    STALE_CONTENT_HASH = "PDF_EVIDENCE_STALE_CONTENT_HASH"
    OBSERVATION_NOT_FOUND = "PDF_EVIDENCE_OBSERVATION_NOT_FOUND"
    PAGE_MISMATCH = "PDF_EVIDENCE_PAGE_MISMATCH"
    OPERATOR_MISMATCH = "PDF_EVIDENCE_OPERATOR_MISMATCH"
    MISSING_COORDINATE_TRANSFORM = "PDF_EVIDENCE_MISSING_COORDINATE_TRANSFORM"
    UNSUPPORTED_COORDINATE_TRANSFORM = "PDF_EVIDENCE_UNSUPPORTED_COORDINATE_TRANSFORM"
    RASTER_PROMOTION_FORBIDDEN = "PDF_EVIDENCE_RASTER_PROMOTION_FORBIDDEN"
    UNSUPPORTED_GEOMETRY = "PDF_EVIDENCE_UNSUPPORTED_GEOMETRY"
    TECHNICAL_COUNT_INFERENCE_FORBIDDEN = "PDF_EVIDENCE_TECHNICAL_COUNT_INFERENCE_FORBIDDEN"
    DUPLICATE_BINDING = "PDF_EVIDENCE_DUPLICATE_BINDING"


class PdfEvidenceClaimKind(StrEnum):
    OBSERVATION = "OBSERVATION"
    TECHNICAL_COUNT = "TECHNICAL_COUNT"


@dataclass(frozen=True)
class CoordinateTransform:
    """Explicit affine transform: x'=a*x+c*y+e, y'=b*x+d*y+f."""

    from_coordinate_system: str
    to_coordinate_system: str
    a: float
    b: float
    c: float
    d: float
    e: float
    f: float

    def is_supported(self) -> bool:
        return (
            bool(self.from_coordinate_system.strip())
            and bool(self.to_coordinate_system.strip())
            and all(math.isfinite(value) for value in (self.a, self.b, self.c, self.d, self.e, self.f))
            and not math.isclose(self.a * self.d - self.b * self.c, 0.0, abs_tol=1e-15)
        )


@dataclass(frozen=True)
class ManualPdfEvidenceMapping:
    mapping_id: str
    source_artifact_id: str
    artifact_revision_id: str | None
    content_sha256: str
    observation_source_id: str
    page_number: int
    reviewed_by_operator_id: str
    coordinate_transform: CoordinateTransform | None
    parser_operator: str | None = None
    claim_kind: PdfEvidenceClaimKind = PdfEvidenceClaimKind.OBSERVATION


@dataclass(frozen=True)
class PdfEvidenceCandidate:
    """Immutable locator proposed for review; never an accepted technical fact."""

    candidate_id: str
    mapping_id: str
    source_artifact_id: str
    artifact_revision_id: str
    content_sha256: str
    observation_source_id: str
    observation_type: str
    page_number: int
    parser_operator: str | None
    reviewed_by_operator_id: str
    coordinate_transform: CoordinateTransform
    status: str = "REVIEW_ONLY"


@dataclass(frozen=True)
class PdfEvidenceRejection:
    mapping_id: str
    code: PdfEvidenceRejectionCode
    observation_source_id: str


@dataclass(frozen=True)
class PdfEvidenceBindingResult:
    candidates: tuple[PdfEvidenceCandidate, ...]
    rejections: tuple[PdfEvidenceRejection, ...]


def _candidate_id(mapping: ManualPdfEvidenceMapping, observation: PdfObservation) -> str:
    transform = mapping.coordinate_transform
    assert transform is not None
    payload = {
        "artifact_revision_id": mapping.artifact_revision_id,
        "content_sha256": mapping.content_sha256,
        "coordinate_transform": {
            "a": transform.a, "b": transform.b, "c": transform.c,
            "d": transform.d, "e": transform.e, "f": transform.f,
            "from": transform.from_coordinate_system, "to": transform.to_coordinate_system,
        },
        "mapping_id": mapping.mapping_id,
        "observation_source_id": observation.source_id,
        "page_number": mapping.page_number,
        "parser_operator": mapping.parser_operator,
        "reviewed_by_operator_id": mapping.reviewed_by_operator_id,
        "source_artifact_id": mapping.source_artifact_id,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "pdf-evidence-" + hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _reject(mapping: ManualPdfEvidenceMapping, code: PdfEvidenceRejectionCode) -> PdfEvidenceRejection:
    return PdfEvidenceRejection(mapping.mapping_id, code, mapping.observation_source_id)


def bind_pdf_evidence(
    batch: PdfObservationBatch,
    mappings: Iterable[ManualPdfEvidenceMapping],
) -> PdfEvidenceBindingResult:
    """Bind explicit reviewed mappings, rejecting every unsafe promotion path."""

    observations = {item.source_id: item for item in batch.observations}
    omissions = {item.source_id for item in batch.omission_receipts}
    candidates: list[PdfEvidenceCandidate] = []
    rejections: list[PdfEvidenceRejection] = []
    seen_bindings: set[tuple[str, str]] = set()

    for mapping in sorted(tuple(mappings), key=lambda item: (item.mapping_id, item.observation_source_id)):
        code: PdfEvidenceRejectionCode | None = None
        if not all((mapping.mapping_id.strip(), mapping.source_artifact_id.strip(), mapping.content_sha256.strip(),
                    mapping.observation_source_id.strip(), mapping.reviewed_by_operator_id.strip())) or mapping.page_number < 1:
            code = PdfEvidenceRejectionCode.INVALID_MAPPING
        elif mapping.artifact_revision_id is None or not mapping.artifact_revision_id.strip():
            code = PdfEvidenceRejectionCode.AMBIGUOUS_REVISION
        elif mapping.source_artifact_id != batch.source_artifact_id:
            code = PdfEvidenceRejectionCode.SOURCE_MISMATCH
        elif mapping.artifact_revision_id != batch.artifact_revision_id:
            code = PdfEvidenceRejectionCode.AMBIGUOUS_REVISION
        elif mapping.content_sha256 != batch.content_sha256:
            code = PdfEvidenceRejectionCode.STALE_CONTENT_HASH
        elif mapping.claim_kind == PdfEvidenceClaimKind.TECHNICAL_COUNT:
            code = PdfEvidenceRejectionCode.TECHNICAL_COUNT_INFERENCE_FORBIDDEN
        elif mapping.observation_source_id in omissions:
            code = PdfEvidenceRejectionCode.UNSUPPORTED_GEOMETRY
        elif mapping.observation_source_id not in observations:
            code = PdfEvidenceRejectionCode.OBSERVATION_NOT_FOUND
        else:
            observation = observations[mapping.observation_source_id]
            if observation.observation_type == "PDF_RASTER_CONTENT_PRESENCE":
                code = PdfEvidenceRejectionCode.RASTER_PROMOTION_FORBIDDEN
            elif mapping.page_number != observation.page_number:
                code = PdfEvidenceRejectionCode.PAGE_MISMATCH
            elif mapping.parser_operator != _parser_operator(observation):
                code = PdfEvidenceRejectionCode.OPERATOR_MISMATCH
            elif mapping.coordinate_transform is None:
                code = PdfEvidenceRejectionCode.MISSING_COORDINATE_TRANSFORM
            elif (
                mapping.coordinate_transform.from_coordinate_system != observation.coordinate_system
                or not mapping.coordinate_transform.is_supported()
            ):
                code = PdfEvidenceRejectionCode.UNSUPPORTED_COORDINATE_TRANSFORM
            elif (mapping.mapping_id, mapping.observation_source_id) in seen_bindings:
                code = PdfEvidenceRejectionCode.DUPLICATE_BINDING

        if code is not None:
            rejections.append(_reject(mapping, code))
            continue

        observation = observations[mapping.observation_source_id]
        transform = mapping.coordinate_transform
        assert mapping.artifact_revision_id is not None and transform is not None
        seen_bindings.add((mapping.mapping_id, mapping.observation_source_id))
        candidates.append(PdfEvidenceCandidate(
            _candidate_id(mapping, observation), mapping.mapping_id, mapping.source_artifact_id,
            mapping.artifact_revision_id, mapping.content_sha256, observation.source_id,
            observation.observation_type, observation.page_number, mapping.parser_operator,
            mapping.reviewed_by_operator_id, transform,
        ))

    return PdfEvidenceBindingResult(tuple(candidates), tuple(rejections))


def _parser_operator(observation: PdfObservation) -> str | None:
    if observation.observation_type != "PDF_VECTOR_PATH_ITEM":
        return None
    if not isinstance(observation.value, dict):
        return None
    value = observation.value.get("parser_operator")
    return value if isinstance(value, str) else None
