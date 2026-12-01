from dataclasses import FrozenInstanceError, replace
import unittest

from dios.pdf_evidence_bindings import (CoordinateTransform, ManualPdfEvidenceMapping,
    PdfEvidenceClaimKind, PdfEvidenceLimits, PdfEvidenceRejectionCode, PdfEvidenceSource,
    PdfEvidenceSourceRole, bind_pdf_evidence_packet)
from dios.pdf_observations import (PageBox, PdfObservation, PdfObservationBatch,
    PdfOmissionReceipt, PdfPageMetadata)

HA, HB = "a" * 64, "b" * 64
TRANSFORM = CoordinateTransform("PDF_PAGE_SPACE_POINTS_TOP_LEFT", "review-space", 1, 0, 0, 1, 0, 0,
                                True, "geometry-approval-7")


def batch(h=HA, artifact="source-a", revision="rev-a", *, raster=False, omitted=False, duplicate=False):
    box = PageBox(0, 0, 100, 100)
    sid = f"{h}:p1:path:0:item:0"
    obs = PdfObservation("PDF_RASTER_CONTENT_PRESENCE" if raster else "PDF_VECTOR_PATH_ITEM",
        {"presence": "PARSER_REPORTED"} if raster else {"parser_operator": "l"}, 1, box, sid)
    observations = () if omitted else ((obs, obs) if duplicate else (obs,))
    omissions = (PdfOmissionReceipt(sid, 1, 0, 0, "future"),) if omitted else ()
    return PdfObservationBatch(h, artifact, revision, 1, (PdfPageMetadata(1, 0, box, box),), observations, omissions)


def source(b=None, role=PdfEvidenceSourceRole.PRIMARY):
    return PdfEvidenceSource(b or batch(), "document-a", role, "view-a")


def mapping(b=None, **changes):
    b = b or batch()
    values = dict(mapping_id=f"map-{b.source_artifact_id}", source_artifact_id=b.source_artifact_id,
        artifact_revision_id=b.artifact_revision_id, content_sha256=b.content_sha256,
        observation_source_id=f"{b.content_sha256}:p1:path:0:item:0", page_number=1,
        reviewed_by_operator_id="reviewer-7", coordinate_transform=TRANSFORM,
        source_role=PdfEvidenceSourceRole.PRIMARY, parser_operator="l")
    values.update(changes)
    return ManualPdfEvidenceMapping(**values)


class PdfEvidenceBindingTests(unittest.TestCase):
    def rejected(self, code, m, sources=None):
        result = bind_pdf_evidence_packet(sources or (source(),), (m,))
        self.assertIsNone(result.packet)
        self.assertEqual(result.rejections[0].code, code)

    def test_multi_source_stable_exact_seven_key_review_packet(self):
        a, b = batch(), batch(HB, "source-b", "rev-b")
        ss = (source(a), source(b, PdfEvidenceSourceRole.SUPPORTING))
        mm = (mapping(a), mapping(b, source_role=PdfEvidenceSourceRole.SUPPORTING))
        first = bind_pdf_evidence_packet(ss, reversed(mm))
        self.assertEqual(first, bind_pdf_evidence_packet(reversed(ss), mm))
        self.assertEqual(first.rejections, ())
        self.assertEqual(first.packet.authority, "REFERENCE_ONLY")
        self.assertEqual(first.packet.verification_status, "NEEDS_REVIEW")
        location = first.candidates[0].evidence_locations[0].as_dict()
        self.assertEqual(set(location), {"source_artifact_id", "technical_source_revision_id",
            "document_ref", "view_or_zone_ref", "coordinate_system_ref", "content_fragment_hash", "locator"})
        self.assertEqual(location["locator"]["page_number"], 1)
        with self.assertRaises(FrozenInstanceError):
            first.packet.authority = "GEOMETRY"

    def test_packet_is_atomic(self):
        a, b = batch(), batch(HB, "source-b", "rev-b")
        result = bind_pdf_evidence_packet((source(a), source(b)),
            (mapping(a), mapping(b, content_sha256=HA)))
        self.assertIsNone(result.packet)
        self.assertEqual(result.candidates, ())
        self.assertEqual(result.rejections[0].code, PdfEvidenceRejectionCode.STALE_CONTENT_HASH)

    def test_revision_ambiguities_are_independent(self):
        self.rejected(PdfEvidenceRejectionCode.AMBIGUOUS_REVISION, mapping(artifact_revision_id=None))
        self.rejected(PdfEvidenceRejectionCode.AMBIGUOUS_REVISION, mapping(artifact_revision_id="old"))
        self.rejected(PdfEvidenceRejectionCode.DUPLICATE_REVISION, mapping(),
            (source(), source(batch(HA, "source-b", "rev-a"))))
        self.rejected(PdfEvidenceRejectionCode.AMBIGUOUS_REVISION, mapping(),
            (source(), source(batch(HB, "source-a", "rev-other"))))

    def test_sha_page_role_operator_ambiguities_are_independent(self):
        self.rejected(PdfEvidenceRejectionCode.STALE_CONTENT_HASH, mapping(content_sha256=HB))
        self.rejected(PdfEvidenceRejectionCode.INVALID_MAPPING, mapping(content_sha256="A" * 64))
        self.rejected(PdfEvidenceRejectionCode.PAGE_MISMATCH, mapping(page_number=2))
        self.rejected(PdfEvidenceRejectionCode.OPERATOR_MISMATCH, mapping(parser_operator="c"))
        self.rejected(PdfEvidenceRejectionCode.SOURCE_ROLE_MISMATCH,
                      mapping(source_role=PdfEvidenceSourceRole.REFERENCE))

    def test_transform_requires_geometry_approval(self):
        self.rejected(PdfEvidenceRejectionCode.MISSING_COORDINATE_TRANSFORM, mapping(coordinate_transform=None))
        self.rejected(PdfEvidenceRejectionCode.UNAPPROVED_COORDINATE_TRANSFORM,
                      mapping(coordinate_transform=replace(TRANSFORM, approved_for_geometry=False)))
        self.rejected(PdfEvidenceRejectionCode.UNAPPROVED_COORDINATE_TRANSFORM,
                      mapping(coordinate_transform=replace(TRANSFORM, approval_ref=None)))
        self.rejected(PdfEvidenceRejectionCode.UNSUPPORTED_COORDINATE_TRANSFORM,
                      mapping(coordinate_transform=replace(TRANSFORM, a=0, d=0)))

    def test_no_raster_omitted_ambiguous_or_count_inference(self):
        b = batch(raster=True)
        self.rejected(PdfEvidenceRejectionCode.RASTER_PROMOTION_FORBIDDEN,
                      mapping(b, parser_operator=None), (source(b),))
        b = batch(omitted=True)
        self.rejected(PdfEvidenceRejectionCode.UNSUPPORTED_GEOMETRY,
                      mapping(b, parser_operator="future"), (source(b),))
        b = batch(duplicate=True)
        self.rejected(PdfEvidenceRejectionCode.AMBIGUOUS_OBSERVATION, mapping(b), (source(b),))
        self.rejected(PdfEvidenceRejectionCode.TECHNICAL_COUNT_INFERENCE_FORBIDDEN,
                      mapping(claim_kind=PdfEvidenceClaimKind.TECHNICAL_COUNT))

    def test_duplicates_and_bounds_fail_closed(self):
        result = bind_pdf_evidence_packet((source(),), (mapping(), mapping()))
        self.assertIsNone(result.packet)
        self.assertEqual(result.rejections[0].code, PdfEvidenceRejectionCode.DUPLICATE_BINDING)
        result = bind_pdf_evidence_packet((source(),), (mapping(),), limits=PdfEvidenceLimits(max_sources=0))
        self.assertEqual(result.rejections[0].code, PdfEvidenceRejectionCode.PACKET_LIMIT_EXCEEDED)
        empty = bind_pdf_evidence_packet((), ())
        self.assertEqual(empty.rejections[0].code, PdfEvidenceRejectionCode.INVALID_MAPPING)


if __name__ == "__main__":
    unittest.main()
