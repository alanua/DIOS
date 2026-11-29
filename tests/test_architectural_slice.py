from __future__ import annotations

from dataclasses import FrozenInstanceError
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
            "b176db9ffbb72fb3a185aebc8ebfb9ca9f7a721ad27b64b998c9ec50198cd2e2",
        )
        self.assertEqual(len(first.quantities), 3)
        self.assertTrue(first.review_only)
        self.assertTrue(
            all(q.verification_status is VerificationStatus.NEEDS_REVIEW for q in first.quantities)
        )
        self.assertTrue(all(q.authority is OutputAuthority.REFERENCE_ONLY for q in first.quantities))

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
