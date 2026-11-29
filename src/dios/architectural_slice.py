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
    SOURCE_IDENTITY_CONFLICT = "SOURCE_IDENTITY_CONFLICT"
    TOPOLOGY_CONFLICT = "TOPOLOGY_CONFLICT"


class SliceStatus(StrEnum):
    REVIEW_READY = "REVIEW_READY"
    BLOCKED = "BLOCKED"


class OutputAuthority(StrEnum):
    REFERENCE_ONLY = "REFERENCE_ONLY"


@dataclass(frozen=True)
class EvidenceLocation:
    evidence_id: str
    technical_source_revision_id: str
    source: SourceRef
    locator: str


@dataclass(frozen=True)
class RevisionMember:
    technical_source_revision_id: str
    document_id: str
    revision: str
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
    unit: str
    method_id: str
    formula: str
    evidence_refs: tuple[str, ...]
    geometry: Mapping[str, Any]
    parent_technical_entity_id: str | None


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


def _point(value: Any) -> tuple[Decimal, Decimal]:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("a geometry point must contain exactly two coordinates")
    return (_decimal(value[0]), _decimal(value[1]))


def _points(value: Any, minimum: int) -> tuple[tuple[Decimal, Decimal], ...]:
    if not isinstance(value, list):
        raise ValueError("geometry points must be a list")
    points = tuple(_point(item) for item in value)
    if len(points) < minimum:
        raise ValueError("geometry has too few points")
    return points


def _polygon_area(points: tuple[tuple[Decimal, Decimal], ...]) -> Decimal:
    if points[0] != points[-1]:
        raise ValueError("polygon ring must be explicitly closed")
    vertices = points[:-1]
    if len(set(vertices)) != len(vertices) or len(vertices) < 3:
        raise ValueError("polygon must have at least three distinct points")

    def orientation(
        first: tuple[Decimal, Decimal],
        second: tuple[Decimal, Decimal],
        third: tuple[Decimal, Decimal],
    ) -> Decimal:
        return ((second[0] - first[0]) * (third[1] - first[1])) - (
            (second[1] - first[1]) * (third[0] - first[0])
        )

    def on_segment(
        first: tuple[Decimal, Decimal],
        point: tuple[Decimal, Decimal],
        second: tuple[Decimal, Decimal],
    ) -> bool:
        return (
            min(first[0], second[0]) <= point[0] <= max(first[0], second[0])
            and min(first[1], second[1]) <= point[1] <= max(first[1], second[1])
        )

    def intersects(
        first: tuple[Decimal, Decimal],
        second: tuple[Decimal, Decimal],
        third: tuple[Decimal, Decimal],
        fourth: tuple[Decimal, Decimal],
    ) -> bool:
        orientations = (
            orientation(first, second, third),
            orientation(first, second, fourth),
            orientation(third, fourth, first),
            orientation(third, fourth, second),
        )
        if orientations[0] * orientations[1] < 0 and orientations[2] * orientations[3] < 0:
            return True
        return any(
            value == 0 and on_segment(start, point, end)
            for value, start, point, end in (
                (orientations[0], first, third, second),
                (orientations[1], first, fourth, second),
                (orientations[2], third, first, fourth),
                (orientations[3], third, second, fourth),
            )
        )

    segments = tuple(zip(points, points[1:]))
    for first_index, first_segment in enumerate(segments):
        for second_index in range(first_index + 1, len(segments)):
            if second_index in {first_index + 1} or (
                first_index == 0 and second_index == len(segments) - 1
            ):
                continue
            if intersects(*first_segment, *segments[second_index]):
                raise ValueError("polygon ring must not self-intersect")
    twice_area = sum(
        (x1 * y2) - (x2 * y1)
        for (x1, y1), (x2, y2) in segments
    )
    area = abs(twice_area) / Decimal(2)
    if area == 0:
        raise ValueError("polygon area must be positive")
    return area


def _polyline_length(points: tuple[tuple[Decimal, Decimal], ...]) -> Decimal:
    length = Decimal(0)
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        squared = ((x2 - x1) ** 2) + ((y2 - y1) ** 2)
        if squared == 0:
            raise ValueError("polyline segments must be positive")
        length += squared.sqrt()
    return length


def _calculated_value(measurement: Measurement, scale: ScaleControl) -> Decimal:
    """Calculate an SI quantity solely from drawing geometry and verified scale."""

    if scale.factor is None or scale.drawing_unit != "mm" or scale.real_unit != "mm":
        raise ValueError("only verified millimetre controls are supported")
    geometry = measurement.geometry
    if not isinstance(geometry, Mapping) or geometry.get("coordinate_unit") != "mm":
        raise ValueError("geometry must use drawing millimetres")

    if (
        measurement.kind == "LENGTH"
        and measurement.unit == "m"
        and measurement.method_id == "method:wall-height:v1"
    ):
        height = _decimal(geometry.get("physical_height_mm"))
        if height <= 0:
            raise ValueError("wall height must be positive")
        return height / Decimal(1_000)
    if (
        measurement.kind == "AREA"
        and measurement.unit == "m2"
        and measurement.method_id == "method:polygon-area:v1"
    ):
        drawing_area = _polygon_area(_points(geometry.get("points"), 3))
        return drawing_area * (scale.factor ** 2) / Decimal(1_000_000)
    if (
        measurement.kind == "LENGTH"
        and measurement.unit == "m"
        and measurement.method_id == "method:wall-axis:v1"
    ):
        drawing_length = _polyline_length(_points(geometry.get("points"), 2))
        return drawing_length * scale.factor / Decimal(1_000)
    if (
        measurement.kind == "AREA"
        and measurement.unit == "m2"
        and measurement.method_id == "method:opening-area:v1"
    ):
        width = _decimal(geometry.get("width"))
        height = _decimal(geometry.get("height"))
        if width <= 0 or height <= 0:
            raise ValueError("opening dimensions must be positive")
        return width * height * (scale.factor ** 2) / Decimal(1_000_000)
    raise ValueError("measurement kind, unit, and method do not form a supported calculation")


def _calculated_values(
    measurements: tuple[Measurement, ...],
    scale: ScaleControl,
    installed_entity_ids: tuple[str, ...],
) -> Mapping[str, Decimal]:
    """Resolve the bounded wall dependency graph, rejecting disconnected topology."""

    by_id = {item.measurement_id: item for item in measurements}
    values: dict[str, Decimal] = {}
    resolving: set[str] = set()

    def dependency(measurement: Measurement, key: str) -> Measurement:
        dependency_id = measurement.geometry.get(key)
        if not isinstance(dependency_id, str) or dependency_id not in by_id:
            raise LookupError(f"missing measurement dependency: {key}")
        item = by_id[dependency_id]
        if item.technical_entity_id != measurement.technical_entity_id:
            raise LookupError("wall derivations must remain on one technical entity")
        return item

    def resolve(measurement: Measurement) -> Decimal:
        if measurement.measurement_id in values:
            return values[measurement.measurement_id]
        if measurement.measurement_id in resolving:
            raise LookupError("cyclic measurement dependency")
        if not isinstance(measurement.geometry, Mapping):
            raise ValueError("measurement geometry must be an object")
        resolving.add(measurement.measurement_id)
        method = measurement.method_id
        expected_signature = {
            "method:wall-gross-area:v1": ("AREA", "m2"),
            "method:wall-opening-deduction:v1": ("AREA", "m2"),
            "method:wall-net-area:v1": ("AREA", "m2"),
            "method:installed-opening-count:v1": ("COUNT", "each"),
        }.get(method)
        if expected_signature and (measurement.kind, measurement.unit) != expected_signature:
            raise LookupError("derived measurement has an invalid kind or unit")
        if method == "method:wall-gross-area:v1":
            length = dependency(measurement, "length_measurement_id")
            height = dependency(measurement, "height_measurement_id")
            if length.kind != "LENGTH" or height.method_id != "method:wall-height:v1":
                raise LookupError("gross area requires wall length and height")
            value = resolve(length) * resolve(height)
        elif method == "method:wall-opening-deduction:v1":
            opening_ids = _strings(measurement.geometry.get("opening_measurement_ids"))
            if len(opening_ids) != len(set(opening_ids)):
                raise LookupError("an opening may be deducted only once")
            linked = tuple(
                item
                for item in measurements
                if item.method_id == "method:opening-area:v1"
                and item.parent_technical_entity_id == measurement.technical_entity_id
            )
            if set(opening_ids) != {item.measurement_id for item in linked}:
                raise LookupError("deduction must cover exactly the parent-linked openings")
            value = sum((resolve(by_id[item_id]) for item_id in opening_ids), Decimal(0))
        elif method == "method:wall-net-area:v1":
            gross = dependency(measurement, "gross_measurement_id")
            deduction = dependency(measurement, "deduction_measurement_id")
            if (
                gross.method_id != "method:wall-gross-area:v1"
                or deduction.method_id != "method:wall-opening-deduction:v1"
            ):
                raise LookupError("net area requires gross area and opening deduction")
            value = resolve(gross) - resolve(deduction)
            if value < 0:
                raise LookupError("opening deduction exceeds gross wall area")
        elif method == "method:installed-opening-count:v1":
            linked_entity_ids = {
                item.technical_entity_id
                for item in measurements
                if item.method_id == "method:opening-area:v1"
                and item.parent_technical_entity_id == measurement.technical_entity_id
            }
            if not linked_entity_ids or not linked_entity_ids.issubset(installed_entity_ids):
                raise LookupError("count requires installed parent-linked openings")
            value = Decimal(len(linked_entity_ids))
        else:
            if method == "method:opening-area:v1":
                if (
                    not measurement.parent_technical_entity_id
                    or measurement.parent_technical_entity_id not in installed_entity_ids
                ):
                    raise LookupError("opening must identify an installed parent wall")
            value = _calculated_value(measurement, scale)
        resolving.remove(measurement.measurement_id)
        values[measurement.measurement_id] = value
        return value

    for measurement in measurements:
        resolve(measurement)
    return MappingProxyType(values)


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
                document_id=str(member["document_id"]),
                revision=str(member["revision"]),
                content_hash=str(member["content_hash"]),
                current_content_hash=str(member["current_content_hash"]),
            )
            for member in revision_set["members"]
        )
        if not members:
            raise ValueError("revision set must have members")
        if any(member.content_hash != member.current_content_hash for member in members):
            reasons.append(SliceFailureReason.STALE_REVISION)
        revision_members_by_id = {
            member.technical_source_revision_id: member for member in members
        }
        if len(revision_members_by_id) != len(members):
            raise ValueError("technical source revision ids must be unique")

        evidence = tuple(
            EvidenceLocation(
                evidence_id=str(item["evidence_id"]),
                technical_source_revision_id=str(item["technical_source_revision_id"]),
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
        evidence_by_id = {item.evidence_id: item for item in evidence}
        if len(evidence_ids) != len(evidence) or any(item.source.validate() for item in evidence):
            raise ValueError("invalid or duplicate evidence")
        if any(
            item.technical_source_revision_id not in revision_members_by_id
            or item.source.document_id
            != revision_members_by_id[item.technical_source_revision_id].document_id
            or item.source.revision
            != revision_members_by_id[item.technical_source_revision_id].revision
            for item in evidence
        ):
            reasons.append(SliceFailureReason.REVISION_MISMATCH)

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
            or scale.drawing_unit != "mm"
            or scale.real_unit != "mm"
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
                unit=str(item["unit"]),
                method_id=str(item["method_id"]),
                formula=str(item["formula"]),
                evidence_refs=_strings(item["evidence_refs"]),
                geometry=item["geometry"],
                parent_technical_entity_id=(
                    str(item["parent_technical_entity_id"])
                    if "parent_technical_entity_id" in item
                    else None
                ),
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
            elif (
                evidence_by_id[check.architectural_evidence_ref].source.document_id
                == evidence_by_id[check.structural_evidence_ref].source.document_id
            ):
                reasons.append(SliceFailureReason.SOURCE_IDENTITY_CONFLICT)
    except (KeyError, TypeError, ValueError):
        reasons.append(SliceFailureReason.INVALID_INPUT)

    failure_reasons = _deduplicated_reasons(reasons)
    quantities: tuple[ProvisionalQuantity, ...] = ()
    if not failure_reasons:
        try:
            calculated_values = _calculated_values(measurements, scale, installed_entity_ids)
            quantities = tuple(
                ProvisionalQuantity(
                    quantity_id=f"quantity:{measurement.measurement_id}",
                    technical_entity_id=measurement.technical_entity_id,
                    measurement_id=measurement.measurement_id,
                    kind=measurement.kind,
                    value=calculated_values[measurement.measurement_id],
                    unit=measurement.unit,
                    data_class=DataClass.CALCULATED,
                    verification_status=VerificationStatus.NEEDS_REVIEW,
                    evidence_refs=measurement.evidence_refs,
                )
                for measurement in sorted(measurements, key=lambda item: item.measurement_id)
            )
        except LookupError:
            failure_reasons = _deduplicated_reasons(
                (*failure_reasons, SliceFailureReason.TOPOLOGY_CONFLICT)
            )
            quantities = ()
        except (InvalidOperation, TypeError, ValueError):
            failure_reasons = _deduplicated_reasons(
                (*failure_reasons, SliceFailureReason.INVALID_INPUT)
            )
            quantities = ()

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
