from __future__ import annotations

from dataclasses import FrozenInstanceError
import unittest

from dios.pdf_evidence_bindings import (
    CoordinateTransform,
    ManualPdfEvidenceMapping,
    PdfEvidenceClaimKind,
    PdfEvidenceRejectionCode,
    bind_pdf_evidence,
)
from dios.pdf_observations import (
    PageBox, PdfObservation, PdfObservationBatch, PdfOmissionReceipt, PdfPageMetadata,
)


HASH = "a" * 64
SOURCE_ID = f"{HASH}:p1:path:0:item:0"
TRANSFORM = CoordinateTransform("PDF_PAGE_SPACE_POINTS_TOP_LEFT", "REVIEW_SPACE", 1, 0, 0, 1, 0, 0)


def batch(*, raster: bool = False, omitted: bool = False) -> PdfObservationBatch:
    box = PageBox(0, 0, 100, 100)
    observation = PdfObservation(
        "PDF_RASTER_CONTENT_PRESENCE" if raster else "PDF_VECTOR_PATH_ITEM",
        {"presence": "PARSER_REPORTED"} if raster else {"parser_operator": "l", "operands": ((0, 0), (1, 1))},
        1, box, SOURCE_ID,
    )
    omissions = (PdfOmissionReceipt(SOURCE_ID, 1, 0, 0, "future"),) if omitted else ()
    observations = () if omitted else (observation,)
    return PdfObservationBatch(HASH, "synthetic", "rev-1", 1, (PdfPageMetadata(1, 0, box, box),), observations, omissions)


def mapping(**changes: object) -> ManualPdfEvidenceMapping:
    values: dict[str, object] = {
        "mapping_id": "review-map-1", "source_artifact_id": "synthetic",
        "artifact_revision_id": "rev-1", "content_sha256": HASH,
        "observation_source_id": SOURCE_ID, "page_number": 1,
        "reviewed_by_operator_id": "reviewer-7", "coordinate_transform": TRANSFORM,
        "parser_operator": "l",
    }
    values.update(changes)
    return ManualPdfEvidenceMapping(**values)  # type: ignore[arg-type]


class PdfEvidenceBindingTests(unittest.TestCase):
    def test_exact_mapping_emits_stable_immutable_review_candidate(self) -> None:
        first = bind_pdf_evidence(batch(), [mapping()])
        second = bind_pdf_evidence(batch(), [mapping()])
        self.assertEqual(first, second)
        self.assertEqual(first.rejections, ())
        candidate = first.candidates[0]
        self.assertEqual(candidate.status, "REVIEW_ONLY")
        self.assertTrue(candidate.candidate_id.startswith("pdf-evidence-"))
        with self.assertRaises(FrozenInstanceError):
            candidate.page_number = 2  # type: ignore[misc]

    def test_stable_fail_closed_reasons(self) -> None:
        cases = (
            (mapping(artifact_revision_id=None), batch(), PdfEvidenceRejectionCode.AMBIGUOUS_REVISION),
            (mapping(artifact_revision_id="rev-old"), batch(), PdfEvidenceRejectionCode.AMBIGUOUS_REVISION),
            (mapping(content_sha256="b" * 64), batch(), PdfEvidenceRejectionCode.STALE_CONTENT_HASH),
            (mapping(page_number=2), batch(), PdfEvidenceRejectionCode.PAGE_MISMATCH),
            (mapping(parser_operator="c"), batch(), PdfEvidenceRejectionCode.OPERATOR_MISMATCH),
            (mapping(coordinate_transform=None), batch(), PdfEvidenceRejectionCode.MISSING_COORDINATE_TRANSFORM),
            (mapping(coordinate_transform=CoordinateTransform("OTHER", "REVIEW_SPACE", 1, 0, 0, 1, 0, 0)), batch(), PdfEvidenceRejectionCode.UNSUPPORTED_COORDINATE_TRANSFORM),
            (mapping(parser_operator=None), batch(raster=True), PdfEvidenceRejectionCode.RASTER_PROMOTION_FORBIDDEN),
            (mapping(parser_operator="future"), batch(omitted=True), PdfEvidenceRejectionCode.UNSUPPORTED_GEOMETRY),
            (mapping(claim_kind=PdfEvidenceClaimKind.TECHNICAL_COUNT), batch(), PdfEvidenceRejectionCode.TECHNICAL_COUNT_INFERENCE_FORBIDDEN),
        )
        for reviewed_mapping, source_batch, expected in cases:
            with self.subTest(expected=expected):
                result = bind_pdf_evidence(source_batch, [reviewed_mapping])
                self.assertEqual(result.candidates, ())
                self.assertEqual(result.rejections[0].code, expected)

    def test_output_order_is_deterministic_and_duplicates_are_rejected(self) -> None:
        mappings = [mapping(mapping_id="z"), mapping(mapping_id="a"), mapping(mapping_id="a")]
        result = bind_pdf_evidence(batch(), mappings)
        self.assertEqual([item.mapping_id for item in result.candidates], ["a", "z"])
        self.assertEqual(result.rejections[0].code, PdfEvidenceRejectionCode.DUPLICATE_BINDING)


if __name__ == "__main__":
    unittest.main()
