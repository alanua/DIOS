from __future__ import annotations

import hashlib
import importlib.util
import unittest

from dios.pdf_observations import PdfObservationError, PdfObservationFailureCode, PdfObservationLimits, observe_pdf


HAS_FITZ = importlib.util.find_spec("fitz") is not None


@unittest.skipUnless(HAS_FITZ, "install the 'pdf' optional dependency (real-parser test gate)")
class PdfParserObservationTests(unittest.TestCase):
    @staticmethod
    def synthetic_pdf(
        *,
        pages: int = 1,
        curve: bool = False,
        rectangle: bool = False,
        raster: bool = False,
        include_text_and_vector: bool = True,
        rotation: int = 0,
    ) -> bytes:
        import fitz

        document = fitz.open()
        for index in range(pages):
            page = document.new_page(width=300, height=200)
            page.set_rotation(rotation)
            if include_text_and_vector:
                page.insert_text((40, 60), f"Synthetic page {index + 1}")
                shape = page.new_shape()
                shape.draw_line((20, 100), (180, 125))
                if curve:
                    shape.draw_bezier((20, 150), (60, 120), (100, 180), (160, 150))
                if rectangle:
                    shape.draw_rect((200, 100, 250, 150))
                shape.finish(color=(0, 0, 0))
                shape.commit()
            if raster:
                pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 2, 2), False)
                pixmap.clear_with(0x5A)
                page.insert_image((210, 20, 250, 60), pixmap=pixmap)
        result = document.tobytes(garbage=4, deflate=True)
        document.close()
        return result

    def test_real_parser_preserves_path_items_without_operator_count_claim(self) -> None:
        content = self.synthetic_pdf(curve=True, rectangle=True, rotation=90)
        first = observe_pdf(content, source_artifact_id="synthetic-pdf", artifact_revision_id="rev-a")
        second = observe_pdf(content, source_artifact_id="synthetic-pdf", artifact_revision_id="rev-a")

        self.assertEqual(first.content_sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(first, second)
        self.assertEqual(first.omission_receipts, ())
        self.assertEqual(first.pages[0].rotation_degrees, 90)
        self.assertEqual(first.pages[0].media_box.x1, 300.0)
        self.assertEqual(first.pages[0].crop_box.y1, 200.0)
        text = [item for item in first.observations if item.observation_type == "PDF_POSITIONED_TEXT"]
        vectors = [item for item in first.observations if item.observation_type == "PDF_VECTOR_PATH_ITEM"]
        self.assertEqual([item.value for item in text], ["Synthetic page 1"])
        # Parser actions are preserved, but their number is deliberately not
        # asserted as a PDF content-stream or technical-object count.
        self.assertTrue(vectors)
        self.assertIn("l", {item.value["parser_operator"] for item in vectors})
        self.assertTrue(all(item.source_id for item in first.observations))
        self.assertEqual(len({item.source_id for item in first.observations}), len(first.observations))
        self.assertTrue(all(item.data_class == "UNKNOWN" for item in first.observations))
        self.assertTrue(all(item.verification_status == "NEEDS_REVIEW" for item in first.observations))

    def test_mixed_page_preserves_text_and_vectors_and_adds_page_raster_presence(self) -> None:
        content = self.synthetic_pdf(raster=True)
        batch = observe_pdf(content, source_artifact_id="mixed-pdf", artifact_revision_id="rev-raster")

        types = [item.observation_type for item in batch.observations]
        self.assertIn("PDF_POSITIONED_TEXT", types)
        self.assertIn("PDF_VECTOR_PATH_ITEM", types)
        raster = [item for item in batch.observations if item.observation_type == "PDF_RASTER_CONTENT_PRESENCE"]
        self.assertEqual(len(raster), 1)
        self.assertEqual(raster[0].bounding_box, batch.pages[0].crop_box)
        self.assertEqual(raster[0].source_id, f"{hashlib.sha256(content).hexdigest()}:p1:raster:presence")
        self.assertEqual(raster[0].data_class, "UNKNOWN")
        self.assertEqual(raster[0].verification_status, "NEEDS_REVIEW")
        self.assertEqual(raster[0].value, {
            "presence": "PARSER_REPORTED",
            "scope": "PAGE",
            "parser_api": "PyMuPDF.Page.get_image_info",
            "parser_arguments": {"hashes": False, "xrefs": True},
        })

    def test_raster_only_page_returns_presence_without_inferred_raster_details(self) -> None:
        content = self.synthetic_pdf(raster=True, include_text_and_vector=False)
        batch = observe_pdf(content, source_artifact_id="raster-only", artifact_revision_id="rev-a")

        self.assertEqual(batch.content_sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(batch.source_artifact_id, "raster-only")
        self.assertEqual(batch.artifact_revision_id, "rev-a")
        self.assertEqual(len(batch.observations), 1)
        raster = batch.observations[0]
        self.assertEqual(raster.observation_type, "PDF_RASTER_CONTENT_PRESENCE")
        self.assertEqual(set(raster.value), {"presence", "scope", "parser_api", "parser_arguments"})
        serialized_value = repr(raster.value).lower()
        # "xrefs" occurs only as the documented parser argument above; no
        # parser-returned xref or other raster detail is retained.
        for forbidden_detail in ("width", "height", "bbox", "transform", "digest", "count", "quantity"):
            with self.subTest(forbidden_detail=forbidden_detail):
                self.assertNotIn(forbidden_detail, serialized_value)

    def test_bad_document_fails_closed(self) -> None:
        with self.assertRaises(PdfObservationError) as caught:
            observe_pdf(b"not a pdf", source_artifact_id="bad", artifact_revision_id="rev-a")
        self.assertEqual(caught.exception.code, PdfObservationFailureCode.INVALID_DOCUMENT)

    def test_limits_fail_closed(self) -> None:
        content = self.synthetic_pdf(pages=2)
        cases = (
            (PdfObservationLimits(max_input_bytes=1), PdfObservationFailureCode.INPUT_LIMIT_EXCEEDED),
            (PdfObservationLimits(max_pages=1), PdfObservationFailureCode.PAGE_LIMIT_EXCEEDED),
            (PdfObservationLimits(max_records=1), PdfObservationFailureCode.RECORD_LIMIT_EXCEEDED),
        )
        for limits, code in cases:
            with self.subTest(code=code), self.assertRaises(PdfObservationError) as caught:
                observe_pdf(content, source_artifact_id="synthetic", artifact_revision_id="rev-a", limits=limits)
            self.assertEqual(caught.exception.code, code)


class PdfAdapterDependencyTests(unittest.TestCase):
    def test_invalid_limits_are_typed_before_parser_load(self) -> None:
        with self.assertRaises(PdfObservationError) as caught:
            observe_pdf(b"", source_artifact_id="synthetic", artifact_revision_id="rev-a", limits=PdfObservationLimits(max_pages=0))
        self.assertEqual(caught.exception.code, PdfObservationFailureCode.INVALID_CONFIGURATION)

    def test_empty_source_ids_fail_before_parser_load(self) -> None:
        for artifact, revision in (("", "rev-a"), ("synthetic", "  ")):
            with self.subTest(artifact=artifact, revision=revision), self.assertRaises(PdfObservationError) as caught:
                observe_pdf(b"", source_artifact_id=artifact, artifact_revision_id=revision)
            self.assertEqual(caught.exception.code, PdfObservationFailureCode.INVALID_SOURCE_ID)

    @unittest.skipIf(HAS_FITZ, "parser is installed")
    def test_missing_optional_parser_is_typed(self) -> None:
        with self.assertRaises(PdfObservationError) as caught:
            observe_pdf(b"%PDF-1.4", source_artifact_id="synthetic", artifact_revision_id="rev-a")
        self.assertEqual(caught.exception.code, PdfObservationFailureCode.PARSER_UNAVAILABLE)


if __name__ == "__main__":
    unittest.main()
