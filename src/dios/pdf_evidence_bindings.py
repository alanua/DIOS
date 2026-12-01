"""Atomic, review-only evidence packets for explicit PDF observations."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
import math
import re
from typing import Iterable

from .pdf_observations import PdfObservation, PdfObservationBatch


class PdfEvidenceRejectionCode(StrEnum):
    INVALID_MAPPING = "PDF_EVIDENCE_INVALID_MAPPING"
    PACKET_LIMIT_EXCEEDED = "PDF_EVIDENCE_PACKET_LIMIT_EXCEEDED"
    AMBIGUOUS_REVISION = "PDF_EVIDENCE_AMBIGUOUS_REVISION"
    DUPLICATE_REVISION = "PDF_EVIDENCE_DUPLICATE_REVISION"
    SOURCE_MISMATCH = "PDF_EVIDENCE_SOURCE_MISMATCH"
    SOURCE_ROLE_MISMATCH = "PDF_EVIDENCE_SOURCE_ROLE_MISMATCH"
    STALE_CONTENT_HASH = "PDF_EVIDENCE_STALE_CONTENT_HASH"
    OBSERVATION_NOT_FOUND = "PDF_EVIDENCE_OBSERVATION_NOT_FOUND"
    AMBIGUOUS_OBSERVATION = "PDF_EVIDENCE_AMBIGUOUS_OBSERVATION"
    PAGE_MISMATCH = "PDF_EVIDENCE_PAGE_MISMATCH"
    OPERATOR_MISMATCH = "PDF_EVIDENCE_OPERATOR_MISMATCH"
    MISSING_COORDINATE_TRANSFORM = "PDF_EVIDENCE_MISSING_COORDINATE_TRANSFORM"
    UNAPPROVED_COORDINATE_TRANSFORM = "PDF_EVIDENCE_UNAPPROVED_COORDINATE_TRANSFORM"
    UNSUPPORTED_COORDINATE_TRANSFORM = "PDF_EVIDENCE_UNSUPPORTED_COORDINATE_TRANSFORM"
    RASTER_PROMOTION_FORBIDDEN = "PDF_EVIDENCE_RASTER_PROMOTION_FORBIDDEN"
    UNSUPPORTED_GEOMETRY = "PDF_EVIDENCE_UNSUPPORTED_GEOMETRY"
    TECHNICAL_COUNT_INFERENCE_FORBIDDEN = "PDF_EVIDENCE_TECHNICAL_COUNT_INFERENCE_FORBIDDEN"
    DUPLICATE_BINDING = "PDF_EVIDENCE_DUPLICATE_BINDING"


class PdfEvidenceClaimKind(StrEnum):
    OBSERVATION = "OBSERVATION"
    TECHNICAL_COUNT = "TECHNICAL_COUNT"


class PdfEvidenceSourceRole(StrEnum):
    PRIMARY = "PRIMARY"
    SUPPORTING = "SUPPORTING"
    REFERENCE = "REFERENCE"


@dataclass(frozen=True)
class PdfEvidenceLimits:
    max_sources: int = 16
    max_mappings: int = 256

    def is_valid(self) -> bool:
        return self.max_sources > 0 and self.max_mappings > 0


@dataclass(frozen=True)
class CoordinateTransform:
    from_coordinate_system: str
    to_coordinate_system: str
    a: float
    b: float
    c: float
    d: float
    e: float
    f: float
    approved_for_geometry: bool = False
    approval_ref: str | None = None

    def is_supported(self) -> bool:
        return (bool(self.from_coordinate_system.strip()) and bool(self.to_coordinate_system.strip())
                and all(math.isfinite(v) for v in (self.a, self.b, self.c, self.d, self.e, self.f))
                and not math.isclose(self.a * self.d - self.b * self.c, 0.0, abs_tol=1e-15))

    def has_geometry_approval(self) -> bool:
        return self.approved_for_geometry and isinstance(self.approval_ref, str) and bool(self.approval_ref.strip())


@dataclass(frozen=True)
class PdfEvidenceSource:
    batch: PdfObservationBatch
    document_ref: str
    source_role: PdfEvidenceSourceRole
    view_or_zone_ref: str | None = None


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
    source_role: PdfEvidenceSourceRole = PdfEvidenceSourceRole.PRIMARY
    parser_operator: str | None = None
    claim_kind: PdfEvidenceClaimKind = PdfEvidenceClaimKind.OBSERVATION


@dataclass(frozen=True)
class PdfEvidenceLocation:
    """The exact seven-key ``evidence_locations`` view frozen by PR81."""
    source_artifact_id: str
    technical_source_revision_id: str
    document_ref: str
    view_or_zone_ref: str | None
    coordinate_system_ref: str | None
    content_fragment_hash: str | None
    locator: dict[str, object]

    def as_dict(self) -> dict[str, object]:
        return {"source_artifact_id": self.source_artifact_id,
                "technical_source_revision_id": self.technical_source_revision_id,
                "document_ref": self.document_ref, "view_or_zone_ref": self.view_or_zone_ref,
                "coordinate_system_ref": self.coordinate_system_ref,
                "content_fragment_hash": self.content_fragment_hash, "locator": dict(self.locator)}


@dataclass(frozen=True)
class PdfEvidenceCandidate:
    candidate_id: str
    mapping_id: str
    observation_source_id: str
    observation_type: str
    source_role: PdfEvidenceSourceRole
    parser_operator: str | None
    reviewed_by_operator_id: str
    transform_approval_ref: str
    evidence_locations: tuple[PdfEvidenceLocation, ...]
    authority: str = "REFERENCE_ONLY"
    verification_status: str = "NEEDS_REVIEW"


@dataclass(frozen=True)
class PdfEvidencePacket:
    packet_id: str
    candidates: tuple[PdfEvidenceCandidate, ...]
    authority: str = "REFERENCE_ONLY"
    verification_status: str = "NEEDS_REVIEW"


@dataclass(frozen=True)
class PdfEvidenceRejection:
    mapping_id: str
    code: PdfEvidenceRejectionCode
    observation_source_id: str


@dataclass(frozen=True)
class PdfEvidenceBindingResult:
    packet: PdfEvidencePacket | None
    rejections: tuple[PdfEvidenceRejection, ...]

    @property
    def candidates(self) -> tuple[PdfEvidenceCandidate, ...]:
        return () if self.packet is None else self.packet.candidates


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _hash(prefix: str, value: object) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return prefix + hashlib.sha256(raw.encode("ascii")).hexdigest()


def _reject(m: ManualPdfEvidenceMapping, code: PdfEvidenceRejectionCode) -> PdfEvidenceRejection:
    return PdfEvidenceRejection(m.mapping_id, code, m.observation_source_id)


def bind_pdf_evidence_packet(sources: Iterable[PdfEvidenceSource], mappings: Iterable[ManualPdfEvidenceMapping],
                             *, limits: PdfEvidenceLimits = PdfEvidenceLimits()) -> PdfEvidenceBindingResult:
    """Build a bounded packet atomically; any ambiguity suppresses all candidates."""
    source_items = tuple(sources)
    mapping_items = tuple(sorted(mappings, key=lambda x: (x.mapping_id, x.observation_source_id)))
    if not limits.is_valid() or len(source_items) > limits.max_sources or len(mapping_items) > limits.max_mappings:
        return PdfEvidenceBindingResult(None, (PdfEvidenceRejection(
            "__packet__", PdfEvidenceRejectionCode.PACKET_LIMIT_EXCEEDED, ""),))
    if not source_items or not mapping_items:
        return PdfEvidenceBindingResult(None, (PdfEvidenceRejection(
            "__packet__", PdfEvidenceRejectionCode.INVALID_MAPPING, ""),))

    by_artifact: dict[str, PdfEvidenceSource] = {}
    duplicate_artifacts: set[str] = set()
    revision_ids: set[str] = set()
    duplicate_revisions: set[str] = set()
    for source in source_items:
        batch = source.batch
        if batch.source_artifact_id in by_artifact:
            duplicate_artifacts.add(batch.source_artifact_id)
        by_artifact[batch.source_artifact_id] = source
        if batch.artifact_revision_id in revision_ids:
            duplicate_revisions.add(batch.artifact_revision_id)
        revision_ids.add(batch.artifact_revision_id)

    candidates: list[PdfEvidenceCandidate] = []
    rejections: list[PdfEvidenceRejection] = []
    seen: set[tuple[str, str]] = set()
    for m in mapping_items:
        code = None
        source = by_artifact.get(m.source_artifact_id)
        if (not all((m.mapping_id.strip(), m.source_artifact_id.strip(), m.content_sha256.strip(),
                     m.observation_source_id.strip(), m.reviewed_by_operator_id.strip()))
                or m.page_number < 1 or not _SHA256.fullmatch(m.content_sha256)):
            code = PdfEvidenceRejectionCode.INVALID_MAPPING
        elif m.artifact_revision_id is None or not m.artifact_revision_id.strip():
            code = PdfEvidenceRejectionCode.AMBIGUOUS_REVISION
        elif m.source_artifact_id in duplicate_artifacts:
            code = PdfEvidenceRejectionCode.AMBIGUOUS_REVISION
        elif source is None:
            code = PdfEvidenceRejectionCode.SOURCE_MISMATCH
        elif m.artifact_revision_id in duplicate_revisions:
            code = PdfEvidenceRejectionCode.DUPLICATE_REVISION
        elif m.artifact_revision_id != source.batch.artifact_revision_id:
            code = PdfEvidenceRejectionCode.AMBIGUOUS_REVISION
        elif m.content_sha256 != source.batch.content_sha256:
            code = PdfEvidenceRejectionCode.STALE_CONTENT_HASH
        elif m.source_role != source.source_role:
            code = PdfEvidenceRejectionCode.SOURCE_ROLE_MISMATCH
        elif m.claim_kind == PdfEvidenceClaimKind.TECHNICAL_COUNT:
            code = PdfEvidenceRejectionCode.TECHNICAL_COUNT_INFERENCE_FORBIDDEN
        else:
            observations = [x for x in source.batch.observations if x.source_id == m.observation_source_id]
            omissions = [x for x in source.batch.omission_receipts if x.source_id == m.observation_source_id]
            if omissions:
                code = PdfEvidenceRejectionCode.UNSUPPORTED_GEOMETRY
            elif len(observations) > 1:
                code = PdfEvidenceRejectionCode.AMBIGUOUS_OBSERVATION
            elif not observations:
                code = PdfEvidenceRejectionCode.OBSERVATION_NOT_FOUND
            else:
                observation = observations[0]
                if observation.observation_type == "PDF_RASTER_CONTENT_PRESENCE":
                    code = PdfEvidenceRejectionCode.RASTER_PROMOTION_FORBIDDEN
                elif m.page_number != observation.page_number:
                    code = PdfEvidenceRejectionCode.PAGE_MISMATCH
                elif m.parser_operator != _parser_operator(observation):
                    code = PdfEvidenceRejectionCode.OPERATOR_MISMATCH
                elif m.coordinate_transform is None:
                    code = PdfEvidenceRejectionCode.MISSING_COORDINATE_TRANSFORM
                elif not m.coordinate_transform.has_geometry_approval():
                    code = PdfEvidenceRejectionCode.UNAPPROVED_COORDINATE_TRANSFORM
                elif (m.coordinate_transform.from_coordinate_system != observation.coordinate_system
                      or not m.coordinate_transform.is_supported()):
                    code = PdfEvidenceRejectionCode.UNSUPPORTED_COORDINATE_TRANSFORM
                elif (m.mapping_id, m.observation_source_id) in seen:
                    code = PdfEvidenceRejectionCode.DUPLICATE_BINDING
        if code is not None:
            rejections.append(_reject(m, code))
            continue

        assert source is not None and m.coordinate_transform is not None
        observation = next(x for x in source.batch.observations if x.source_id == m.observation_source_id)
        box = observation.bounding_box
        location = PdfEvidenceLocation(source.batch.source_artifact_id, source.batch.artifact_revision_id,
            source.document_ref, source.view_or_zone_ref, m.coordinate_transform.to_coordinate_system,
            source.batch.content_sha256,
            {"kind": "PAGE_BOX", "page_number": observation.page_number,
             "box": [box.x0, box.y0, box.x1, box.y1]})
        transform = m.coordinate_transform
        identity = {"mapping_id": m.mapping_id, "observation_source_id": m.observation_source_id,
                    "source_role": m.source_role, "parser_operator": m.parser_operator,
                    "reviewed_by_operator_id": m.reviewed_by_operator_id,
                    "transform": {"from": transform.from_coordinate_system, "to": transform.to_coordinate_system,
                    "affine": (transform.a, transform.b, transform.c, transform.d, transform.e, transform.f),
                    "approval_ref": transform.approval_ref}, "evidence_location": location.as_dict()}
        seen.add((m.mapping_id, m.observation_source_id))
        candidates.append(PdfEvidenceCandidate(_hash("pdf-evidence-", identity), m.mapping_id,
            observation.source_id, observation.observation_type, m.source_role, m.parser_operator,
            m.reviewed_by_operator_id, transform.approval_ref or "", (location,)))

    if rejections:
        return PdfEvidenceBindingResult(None, tuple(rejections))
    packet = PdfEvidencePacket(_hash("pdf-evidence-packet-", [x.candidate_id for x in candidates]), tuple(candidates))
    return PdfEvidenceBindingResult(packet, ())


def bind_pdf_evidence(batch: PdfObservationBatch,
                      mappings: Iterable[ManualPdfEvidenceMapping]) -> PdfEvidenceBindingResult:
    """Compatibility wrapper for one explicitly PRIMARY source."""
    return bind_pdf_evidence_packet((PdfEvidenceSource(
        batch, batch.source_artifact_id, PdfEvidenceSourceRole.PRIMARY),), mappings)


def _parser_operator(observation: PdfObservation) -> str | None:
    if observation.observation_type != "PDF_VECTOR_PATH_ITEM" or not isinstance(observation.value, dict):
        return None
    value = observation.value.get("parser_operator")
    return value if isinstance(value, str) else None
