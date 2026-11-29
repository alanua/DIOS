from __future__ import annotations

import hashlib
import importlib.util
import unittest

from dios.pdf_observations import (
    PdfObservationError,
    PdfObservationFailureCode,
    PdfObservationLimits,
    observe_pdf,
)


HAS_FITZ = importlib.util.find_spec("fitz") is not None


@unittest.skipUnless(HAS_FITZ, "install the 'pdf' optional dependency")
class PdfParserObservationTests(unittest.TestCase):
    @staticmethod
    def synthetic_pdf(*, pages: int = 1, curve: bool = False) -> bytes:
        import fitz

        document = fitz.open()
        for index in range(pages):
            page = document.new_page(width=300, height=200)
            page.insert_text((40, 60), f"Synthetic page {index + 1}")
            shape = page.new_shape()
            shape.draw_line((20, 100), (180, 125))
            if curve:
                shape.draw_bezier((20, 150), (60, 120), (100, 180), (160, 150))
            shape.finish(color=(0, 0, 0))
            shape.commit()
        result = document.tobytes(garbage=4, deflate=True)
        document.close()
        return result

    def test_extracts_real_vector_line_and_positioned_text_stably(self) -> None:
        content = self.synthetic_pdf()
        first = observe_pdf(content, source_artifact_id="synthetic-pdf", artifact_revision_id="rev-a")
        second = observe_pdf(content, source_artifact_id="synthetic-pdf", artifact_revision_id="rev-a")

        self.assertEqual(first.content_sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(first, second)
        text = [item for item in first.observations if item.observation_type == "PDF_POSITIONED_TEXT"]
        lines = [item for item in first.observations if item.observation_type == "PDF_VECTOR_LINE"]
        self.assertEqual([item.value for item in text], ["Synthetic page 1"])
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].value, {"start": (20.0, 100.0), "end": (180.0, 125.0)})
        self.assertEqual(lines[0].bounding_box.x0, 20.0)
        self.assertTrue(all(item.data_class == "UNKNOWN" for item in first.observations))
        self.assertTrue(all(item.verification_status == "NEEDS_REVIEW" for item in first.observations))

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

    def test_unsupported_curve_fails_closed(self) -> None:
        with self.assertRaises(PdfObservationError) as caught:
            observe_pdf(self.synthetic_pdf(curve=True), source_artifact_id="synthetic", artifact_revision_id="rev-a")
        self.assertEqual(caught.exception.code, PdfObservationFailureCode.UNSUPPORTED_GEOMETRY)


class PdfAdapterDependencyTests(unittest.TestCase):
    def test_invalid_limits_are_typed_before_parser_load(self) -> None:
        with self.assertRaises(PdfObservationError) as caught:
            observe_pdf(
                b"",
                source_artifact_id="synthetic",
                artifact_revision_id="rev-a",
                limits=PdfObservationLimits(max_pages=0),
            )
        self.assertEqual(caught.exception.code, PdfObservationFailureCode.INVALID_CONFIGURATION)

    @unittest.skipIf(HAS_FITZ, "parser is installed")
    def test_missing_optional_parser_is_typed(self) -> None:
        with self.assertRaises(PdfObservationError) as caught:
            observe_pdf(b"%PDF-1.4", source_artifact_id="synthetic", artifact_revision_id="rev-a")
        self.assertEqual(caught.exception.code, PdfObservationFailureCode.PARSER_UNAVAILABLE)


if __name__ == "__main__":
    unittest.main()
