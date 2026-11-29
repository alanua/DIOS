from __future__ import annotations

from dataclasses import FrozenInstanceError
from decimal import Decimal
import json
from pathlib import Path
import sys
from types import MappingProxyType
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dios.architectural_slice import (
    OutputAuthority,
    SliceFailureReason,
    SliceStatus,
    evaluate_architectural_slice,
)
from dios.models import VerificationStatus


FIXTURE = ROOT / "fixtures" / "synthetic" / "architectural_slice_v01.json"


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class ArchitecturalSliceTests(unittest.TestCase):
    def assert_blocked(self, packet: dict, reason: SliceFailureReason) -> None:
        result = evaluate_architectural_slice(packet)
        self.assertEqual(result.status, SliceStatus.BLOCKED)
        self.assertIn(reason, result.failure_reasons)
        self.assertEqual(result.quantities, ())
        self.assertEqual(result.authority, OutputAuthority.REFERENCE_ONLY)

    def test_public_safe_fixture_is_reproducible_evidence_complete_and_review_only(self) -> None:
        packet = fixture()
        first = evaluate_architectural_slice(packet)
        second = evaluate_architectural_slice(packet)

        self.assertEqual(first.status, SliceStatus.REVIEW_READY)
        self.assertEqual(first.failure_reasons, ())
        self.assertEqual(first.deterministic_receipt, second.deterministic_receipt)
        self.assertEqual(
            first.deterministic_receipt,
            "1e07c5d5efdb25a4376a3761397731ffcfcdd1e21495cb7ffebcf98eb9de1b2e",
        )
        self.assertEqual(len(first.quantities), 8)
        self.assertTrue(first.review_only)
        self.assertTrue(
            all(q.verification_status is VerificationStatus.NEEDS_REVIEW for q in first.quantities)
        )
        self.assertTrue(all(q.authority is OutputAuthority.REFERENCE_ONLY for q in first.quantities))

    def test_quantities_are_calculated_from_geometry_and_verified_scale(self) -> None:
        result = evaluate_architectural_slice(fixture())
        values = {quantity.measurement_id: quantity.value for quantity in result.quantities}
        self.assertEqual(values["measurement:room-01-area"], Decimal("20"))

    def test_wall_completion_has_exact_numeric_acceptance(self) -> None:
        result = evaluate_architectural_slice(fixture())
        values = {quantity.measurement_id: quantity.value for quantity in result.quantities}
        self.assertEqual(values["measurement:wall-01-length"], Decimal("5"))
        self.assertEqual(values["measurement:wall-01-height"], Decimal("2.8"))
        self.assertEqual(values["measurement:wall-01-gross-area"], Decimal("14.0"))
        self.assertEqual(values["measurement:wall-01-opening-deduction"], Decimal("1.89"))
        self.assertEqual(values["measurement:wall-01-net-area"], Decimal("12.11"))
        self.assertEqual(values["measurement:wall-01-installed-opening-count"], Decimal("1"))

    def test_wall_height_is_an_explicit_physical_dimension_not_drawing_scale(self) -> None:
        packet = fixture()
        packet["scale_control"]["real_value"] = "10000"
        result = evaluate_architectural_slice(packet)
        values = {quantity.measurement_id: quantity.value for quantity in result.quantities}
        self.assertEqual(values["measurement:wall-01-height"], Decimal("2.8"))

    def test_claimed_measurement_value_cannot_control_calculation(self) -> None:
        packet = fixture()
        packet["measurements"][0]["value"] = "999999"
        result = evaluate_architectural_slice(packet)
        room = next(q for q in result.quantities if q.measurement_id == "measurement:room-01-area")
        self.assertEqual(room.value, Decimal("20"))

    def test_physical_entity_identity_deduplicates_views_and_excludes_legend(self) -> None:
        result = evaluate_architectural_slice(fixture())
        self.assertEqual(
            result.installed_entity_ids,
            ("entity:opening-01", "entity:room-01", "entity:wall-01"),
        )

    def test_records_and_exported_reference_values_are_immutable(self) -> None:
        result = evaluate_architectural_slice(fixture())
        with self.assertRaises(FrozenInstanceError):
            result.status = SliceStatus.BLOCKED  # type: ignore[misc]
        exported = result.to_reference_dict()
        self.assertIsInstance(exported, MappingProxyType)
        self.assertIsInstance(exported["quantities"][0], MappingProxyType)
        with self.assertRaises(TypeError):
            exported["status"] = "CHANGED"  # type: ignore[index]

    def test_unverified_scale_fails_closed(self) -> None:
        packet = fixture()
        packet["scale_control"]["status"] = "UNVERIFIED"
        self.assert_blocked(packet, SliceFailureReason.UNVERIFIED_SCALE)

    def test_conflicting_scale_fails_closed(self) -> None:
        packet = fixture()
        packet["scale_control"]["status"] = "CONFLICT"
        self.assert_blocked(packet, SliceFailureReason.CONFLICTING_SCALE)

    def test_verified_scale_without_control_dimension_fails_closed(self) -> None:
        packet = fixture()
        del packet["scale_control"]["drawing_value"]
        self.assert_blocked(packet, SliceFailureReason.INVALID_SCALE_CONTROL)

    def test_missing_evidence_fails_closed(self) -> None:
        packet = fixture()
        packet["measurements"][0]["evidence_refs"] = ["ev:not-registered"]
        self.assert_blocked(packet, SliceFailureReason.MISSING_EVIDENCE)

    def test_revision_mixing_fails_closed(self) -> None:
        packet = fixture()
        packet["measurements"][0]["revision_set_id"] = "revset:other"
        self.assert_blocked(packet, SliceFailureReason.REVISION_MISMATCH)

    def test_evidence_must_resolve_to_an_exact_pinned_source_revision(self) -> None:
        packet = fixture()
        packet["evidence_locations"][0]["revision"] = "R2"
        self.assert_blocked(packet, SliceFailureReason.REVISION_MISMATCH)

    def test_evidence_must_pin_the_immutable_source_revision_id(self) -> None:
        packet = fixture()
        packet["evidence_locations"][0]["technical_source_revision_id"] = "tsr:unknown"
        self.assert_blocked(packet, SliceFailureReason.REVISION_MISMATCH)

    def test_duplicate_technical_source_revision_id_fails_closed(self) -> None:
        packet = fixture()
        packet["revision_set"]["members"][1]["technical_source_revision_id"] = (
            packet["revision_set"]["members"][0]["technical_source_revision_id"]
        )
        self.assert_blocked(packet, SliceFailureReason.INVALID_INPUT)

    def test_stale_registered_revision_fails_closed(self) -> None:
        packet = fixture()
        packet["revision_set"]["members"][0]["current_content_hash"] = "c" * 64
        self.assert_blocked(packet, SliceFailureReason.STALE_REVISION)

    def test_ambiguous_physical_identity_fails_closed(self) -> None:
        packet = fixture()
        packet["representations"][0]["physical_identity_status"] = "UNRESOLVED"
        self.assert_blocked(packet, SliceFailureReason.DUPLICATE_IDENTITY_CONFLICT)

    def test_cross_source_structural_conflict_fails_closed(self) -> None:
        packet = fixture()
        packet["structural_cross_checks"][0]["structural_offset_mm"] = "85"
        self.assert_blocked(packet, SliceFailureReason.STRUCTURAL_GEOMETRY_CONFLICT)

    def test_structural_cross_check_requires_independent_source_identity(self) -> None:
        packet = fixture()
        structural = next(
            evidence for evidence in packet["evidence_locations"]
            if evidence["evidence_id"] == "ev:struct-grid"
        )
        structural["document_id"] = "synthetic-architectural"
        self.assert_blocked(packet, SliceFailureReason.SOURCE_IDENTITY_CONFLICT)

    def test_degenerate_polygon_fails_closed(self) -> None:
        packet = fixture()
        packet["measurements"][0]["geometry"]["points"] = [[0, 0], [1, 1], [2, 2]]
        self.assert_blocked(packet, SliceFailureReason.INVALID_INPUT)

    def test_self_intersecting_polygon_fails_closed(self) -> None:
        packet = fixture()
        packet["measurements"][0]["geometry"]["points"] = [
            [0, 0], [100, 80], [0, 80], [100, 0], [0, 0]
        ]
        self.assert_blocked(packet, SliceFailureReason.INVALID_INPUT)

    def test_implicitly_closed_polygon_fails_closed_as_ambiguous(self) -> None:
        packet = fixture()
        packet["measurements"][0]["geometry"]["points"].pop()
        self.assert_blocked(packet, SliceFailureReason.INVALID_INPUT)

    def test_zero_length_wall_segment_fails_closed(self) -> None:
        packet = fixture()
        packet["measurements"][1]["geometry"]["points"] = [[0, 0], [0, 0]]
        self.assert_blocked(packet, SliceFailureReason.INVALID_INPUT)

    def test_non_positive_opening_dimension_fails_closed(self) -> None:
        packet = fixture()
        opening = next(
            item for item in packet["measurements"]
            if item["measurement_id"] == "measurement:opening-01-area"
        )
        opening["geometry"]["height"] = "0"
        self.assert_blocked(packet, SliceFailureReason.INVALID_INPUT)

    def test_opening_without_parent_wall_fails_topology_closed(self) -> None:
        packet = fixture()
        opening = next(
            item for item in packet["measurements"]
            if item["measurement_id"] == "measurement:opening-01-area"
        )
        del opening["parent_technical_entity_id"]
        self.assert_blocked(packet, SliceFailureReason.TOPOLOGY_CONFLICT)

    def test_deduction_cannot_omit_a_parent_linked_opening(self) -> None:
        packet = fixture()
        deduction = next(
            item for item in packet["measurements"]
            if item["measurement_id"] == "measurement:wall-01-opening-deduction"
        )
        deduction["geometry"]["opening_measurement_ids"] = []
        self.assert_blocked(packet, SliceFailureReason.TOPOLOGY_CONFLICT)

    def test_net_area_requires_same_wall_gross_dependency(self) -> None:
        packet = fixture()
        net = next(
            item for item in packet["measurements"]
            if item["measurement_id"] == "measurement:wall-01-net-area"
        )
        net["geometry"]["gross_measurement_id"] = "measurement:room-01-area"
        self.assert_blocked(packet, SliceFailureReason.TOPOLOGY_CONFLICT)

    def test_non_positive_wall_height_fails_closed(self) -> None:
        packet = fixture()
        height = next(
            item for item in packet["measurements"]
            if item["measurement_id"] == "measurement:wall-01-height"
        )
        height["geometry"]["physical_height_mm"] = "0"
        self.assert_blocked(packet, SliceFailureReason.INVALID_INPUT)

    def test_malformed_input_returns_typed_failure_instead_of_raising(self) -> None:
        packet = fixture()
        del packet["revision_set"]
        self.assert_blocked(packet, SliceFailureReason.INVALID_INPUT)

    def test_evaluation_does_not_mutate_source_values(self) -> None:
        packet = fixture()
        before = json.dumps(packet, sort_keys=True)
        evaluate_architectural_slice(packet)
        self.assertEqual(json.dumps(packet, sort_keys=True), before)


if __name__ == "__main__":
    unittest.main()
