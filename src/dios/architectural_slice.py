"""Deterministic, read-only architectural measurement vertical slice.

This module deliberately has no intake, persistence, application bridge, or mutation
surface.  It consumes already registered, synthetic record values and returns an
immutable review result whose derivative authority is always reference-only.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from hashlib import sha256
import json
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from dios.models import DataClass, SourceRef, VerificationStatus


class SliceFailureReason(StrEnum):
    """Typed, stable fail-closed reason codes for this bounded slice."""

    INVALID_INPUT = "INVALID_INPUT"
    REVISION_MISMATCH = "REVISION_MISMATCH"
    STALE_REVISION = "STALE_REVISION"
    MISSING_EVIDENCE = "MISSING_EVIDENCE"
    UNVERIFIED_SCALE = "UNVERIFIED_SCALE"
    CONFLICTING_SCALE = "CONFLICTING_SCALE"
    INVALID_SCALE_CONTROL = "INVALID_SCALE_CONTROL"
    DUPLICATE_IDENTITY_CONFLICT = "DUPLICATE_IDENTITY_CONFLICT"
    STRUCTURAL_GEOMETRY_CONFLICT = "STRUCTURAL_GEOMETRY_CONFLICT"


class SliceStatus(StrEnum):
    REVIEW_READY = "REVIEW_READY"
    BLOCKED = "BLOCKED"


class OutputAuthority(StrEnum):
    REFERENCE_ONLY = "REFERENCE_ONLY"


@dataclass(frozen=True)
class EvidenceLocation:
    evidence_id: str
    source: SourceRef
    locator: str


@dataclass(frozen=True)
class RevisionMember:
    technical_source_revision_id: str
    content_hash: str
    current_content_hash: str


@dataclass(frozen=True)
class ScaleControl:
    status: str
    drawing_value: Decimal | None
    real_value: Decimal | None
    drawing_unit: str | None
    real_unit: str | None
    evidence_refs: tuple[str, ...]

    @property
    def factor(self) -> Decimal | None:
        if self.drawing_value is None or self.real_value is None or self.drawing_value == 0:
            return None
        return self.real_value / self.drawing_value


@dataclass(frozen=True)
class Representation:
    representation_id: str
    technical_entity_id: str
    role: str
    physical_identity_status: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class Measurement:
    measurement_id: str
    technical_entity_id: str
    kind: str
    value: Decimal
    unit: str
    method_id: str
    formula: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class StructuralCrossCheck:
    technical_entity_id: str
    architectural_offset_mm: Decimal
    structural_offset_mm: Decimal
    tolerance_mm: Decimal
    architectural_evidence_ref: str
    structural_evidence_ref: str


@dataclass(frozen=True)
class ProvisionalQuantity:
    """A review-only quantity; it cannot represent canonical acceptance."""

    quantity_id: str
    technical_entity_id: str
    measurement_id: str
    kind: str
    value: Decimal
    unit: str
    data_class: DataClass
    verification_status: VerificationStatus
    evidence_refs: tuple[str, ...]
    authority: OutputAuthority = OutputAuthority.REFERENCE_ONLY


@dataclass(frozen=True)
class ArchitecturalSliceResult:
    status: SliceStatus
    failure_reasons: tuple[SliceFailureReason, ...]
    quantities: tuple[ProvisionalQuantity, ...]
    installed_entity_ids: tuple[str, ...]
    deterministic_receipt: str
    authority: OutputAuthority = OutputAuthority.REFERENCE_ONLY

    @property
    def review_only(self) -> bool:
        return True

    def to_reference_dict(self) -> Mapping[str, Any]:
        """Return a recursively immutable, JSON-shaped reference value."""

        value = {
            "status": self.status.value,
            "failure_reasons": tuple(reason.value for reason in self.failure_reasons),
            "authority": self.authority.value,
            "review_only": True,
            "installed_entity_ids": self.installed_entity_ids,
            "quantities": tuple(
                MappingProxyType(
                    {
                        "quantity_id": q.quantity_id,
                        "technical_entity_id": q.technical_entity_id,
                        "measurement_id": q.measurement_id,
                        "kind": q.kind,
                        "value": str(q.value),
                        "unit": q.unit,
                        "data_class": q.data_class.value,
                        "verification_status": q.verification_status.value,
                        "evidence_refs": q.evidence_refs,
                        "authority": q.authority.value,
                    }
                )
                for q in self.quantities
            ),
            "deterministic_receipt": self.deterministic_receipt,
        }
        return MappingProxyType(value)


def _decimal(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("boolean is not a numeric measurement")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid decimal value: {value!r}") from exc
    if not result.is_finite():
        raise ValueError("measurement values must be finite")
    return result


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("expected a list of strings")
    return tuple(value)


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return sha256(encoded.encode("utf-8")).hexdigest()


def _deduplicated_reasons(
    reasons: Iterable[SliceFailureReason],
) -> tuple[SliceFailureReason, ...]:
    return tuple(sorted(set(reasons), key=lambda reason: reason.value))


def evaluate_architectural_slice(packet: Mapping[str, Any]) -> ArchitecturalSliceResult:
    """Evaluate registered values without mutating the input or external state.

    Any malformed or incomplete packet produces ``INVALID_INPUT`` rather than an
    exception.  No quantities are returned whenever a hard gate fails.
    """

    reasons: list[SliceFailureReason] = []
    installed_entity_ids: tuple[str, ...] = ()
    measurements: tuple[Measurement, ...] = ()
    try:
        revision_set = packet["revision_set"]
        expected_revision_set_id = str(revision_set["revision_set_id"])
        members = tuple(
            RevisionMember(
                technical_source_revision_id=str(member["technical_source_revision_id"]),
                content_hash=str(member["content_hash"]),
                current_content_hash=str(member["current_content_hash"]),
            )
            for member in revision_set["members"]
        )
        if not members:
            raise ValueError("revision set must have members")
        if any(member.content_hash != member.current_content_hash for member in members):
            reasons.append(SliceFailureReason.STALE_REVISION)

        evidence = tuple(
            EvidenceLocation(
                evidence_id=str(item["evidence_id"]),
                source=SourceRef(
                    document_id=str(item["document_id"]),
                    revision=str(item["revision"]),
                    sheet=str(item["sheet"]),
                    page=int(item["page"]),
                    evidence_reference=str(item["locator"]),
                ),
                locator=str(item["locator"]),
            )
            for item in packet["evidence_locations"]
        )
        evidence_ids = {item.evidence_id for item in evidence}
        if len(evidence_ids) != len(evidence) or any(item.source.validate() for item in evidence):
            raise ValueError("invalid or duplicate evidence")

        scale_data = packet["scale_control"]
        scale = ScaleControl(
            status=str(scale_data["status"]),
            drawing_value=_decimal(scale_data["drawing_value"]) if "drawing_value" in scale_data else None,
            real_value=_decimal(scale_data["real_value"]) if "real_value" in scale_data else None,
            drawing_unit=str(scale_data["drawing_unit"]) if "drawing_unit" in scale_data else None,
            real_unit=str(scale_data["real_unit"]) if "real_unit" in scale_data else None,
            evidence_refs=_strings(scale_data.get("evidence_refs", [])),
        )
        if scale.status == "UNVERIFIED":
            reasons.append(SliceFailureReason.UNVERIFIED_SCALE)
        elif scale.status == "CONFLICT":
            reasons.append(SliceFailureReason.CONFLICTING_SCALE)
        elif scale.status != "VERIFIED":
            reasons.append(SliceFailureReason.INVALID_SCALE_CONTROL)
        elif (
            scale.factor is None
            or scale.factor <= 0
            or scale.drawing_unit != scale.real_unit
            or not scale.evidence_refs
        ):
            reasons.append(SliceFailureReason.INVALID_SCALE_CONTROL)
        if any(ref not in evidence_ids for ref in scale.evidence_refs):
            reasons.append(SliceFailureReason.MISSING_EVIDENCE)

        representations = tuple(
            Representation(
                representation_id=str(item["representation_id"]),
                technical_entity_id=str(item["technical_entity_id"]),
                role=str(item["role"]),
                physical_identity_status=str(item["physical_identity_status"]),
                evidence_refs=_strings(item["evidence_refs"]),
            )
            for item in packet["representations"]
        )
        instance_representations = tuple(
            item for item in representations if item.role == "INSTALLED_INSTANCE"
        )
        if any(
            item.physical_identity_status not in {"UNIQUE_INSTANCE", "DUPLICATE_REPRESENTATION"}
            for item in instance_representations
        ):
            reasons.append(SliceFailureReason.DUPLICATE_IDENTITY_CONFLICT)
        installed_entity_ids = tuple(
            sorted({item.technical_entity_id for item in instance_representations})
        )
        if any(ref not in evidence_ids for item in representations for ref in item.evidence_refs):
            reasons.append(SliceFailureReason.MISSING_EVIDENCE)

        measurements = tuple(
            Measurement(
                measurement_id=str(item["measurement_id"]),
                technical_entity_id=str(item["technical_entity_id"]),
                kind=str(item["kind"]),
                value=_decimal(item["value"]),
                unit=str(item["unit"]),
                method_id=str(item["method_id"]),
                formula=str(item["formula"]),
                evidence_refs=_strings(item["evidence_refs"]),
            )
            for item in packet["measurements"]
        )
        if any(str(item.get("revision_set_id")) != expected_revision_set_id for item in packet["measurements"]):
            reasons.append(SliceFailureReason.REVISION_MISMATCH)
        if any(
            not item.evidence_refs
            or any(ref not in evidence_ids for ref in item.evidence_refs)
            or not item.method_id
            or not item.formula
            for item in measurements
        ):
            reasons.append(SliceFailureReason.MISSING_EVIDENCE)
        measurement_ids = {item.measurement_id for item in measurements}
        if len(measurement_ids) != len(measurements) or any(
            item.technical_entity_id not in installed_entity_ids for item in measurements
        ):
            reasons.append(SliceFailureReason.DUPLICATE_IDENTITY_CONFLICT)

        checks = tuple(
            StructuralCrossCheck(
                technical_entity_id=str(item["technical_entity_id"]),
                architectural_offset_mm=_decimal(item["architectural_offset_mm"]),
                structural_offset_mm=_decimal(item["structural_offset_mm"]),
                tolerance_mm=_decimal(item["tolerance_mm"]),
                architectural_evidence_ref=str(item["architectural_evidence_ref"]),
                structural_evidence_ref=str(item["structural_evidence_ref"]),
            )
            for item in packet["structural_cross_checks"]
        )
        for check in checks:
            if (
                check.tolerance_mm < 0
                or check.architectural_evidence_ref not in evidence_ids
                or check.structural_evidence_ref not in evidence_ids
            ):
                reasons.append(SliceFailureReason.MISSING_EVIDENCE)
            elif abs(check.architectural_offset_mm - check.structural_offset_mm) > check.tolerance_mm:
                reasons.append(SliceFailureReason.STRUCTURAL_GEOMETRY_CONFLICT)
    except (KeyError, TypeError, ValueError):
        reasons.append(SliceFailureReason.INVALID_INPUT)

    failure_reasons = _deduplicated_reasons(reasons)
    quantities: tuple[ProvisionalQuantity, ...] = ()
    if not failure_reasons:
        quantities = tuple(
            ProvisionalQuantity(
                quantity_id=f"quantity:{measurement.measurement_id}",
                technical_entity_id=measurement.technical_entity_id,
                measurement_id=measurement.measurement_id,
                kind=measurement.kind,
                value=measurement.value,
                unit=measurement.unit,
                data_class=DataClass.CALCULATED,
                verification_status=VerificationStatus.NEEDS_REVIEW,
                evidence_refs=measurement.evidence_refs,
            )
            for measurement in sorted(measurements, key=lambda item: item.measurement_id)
        )

    receipt_payload = {
        "input_hash": _canonical_hash(packet),
        "failure_reasons": [reason.value for reason in failure_reasons],
        "installed_entity_ids": list(installed_entity_ids),
        "quantities": [
            {
                "measurement_id": item.measurement_id,
                "entity_id": item.technical_entity_id,
                "value": str(item.value),
                "unit": item.unit,
            }
            for item in quantities
        ],
        "authority": OutputAuthority.REFERENCE_ONLY.value,
    }
    return ArchitecturalSliceResult(
        status=SliceStatus.BLOCKED if failure_reasons else SliceStatus.REVIEW_READY,
        failure_reasons=failure_reasons,
        quantities=quantities,
        installed_entity_ids=installed_entity_ids,
        deterministic_receipt=_canonical_hash(receipt_payload),
    )
