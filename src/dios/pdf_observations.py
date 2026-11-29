"""Bounded, evidence-only extraction of PDF text and vector line observations.

PyMuPDF is deliberately imported only when :func:`observe_pdf` is called.  The
adapter preserves PDF page-space coordinates and makes no claims about scale,
units, authority, quantities, or engineering meaning.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
import math
from typing import Any


class PdfObservationFailureCode(StrEnum):
    PARSER_UNAVAILABLE = "PDF_PARSER_UNAVAILABLE"
    INVALID_DOCUMENT = "PDF_INVALID_DOCUMENT"
    ENCRYPTED_DOCUMENT = "PDF_ENCRYPTED_DOCUMENT"
    INPUT_LIMIT_EXCEEDED = "PDF_INPUT_LIMIT_EXCEEDED"
    PAGE_LIMIT_EXCEEDED = "PDF_PAGE_LIMIT_EXCEEDED"
    RECORD_LIMIT_EXCEEDED = "PDF_RECORD_LIMIT_EXCEEDED"
    UNSUPPORTED_GEOMETRY = "PDF_UNSUPPORTED_GEOMETRY"
    INVALID_CONFIGURATION = "PDF_INVALID_CONFIGURATION"


class PdfObservationError(RuntimeError):
    """Fail-closed adapter error with a stable, machine-readable code."""

    def __init__(self, code: PdfObservationFailureCode, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PdfObservationLimits:
    max_input_bytes: int = 20_000_000
    max_pages: int = 100
    max_records: int = 20_000


@dataclass(frozen=True)
class PageBox:
    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        values = (self.x0, self.y0, self.x1, self.y1)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("page box coordinates must be finite")
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("page box coordinates must be ordered")


@dataclass(frozen=True)
class PdfObservation:
    observation_type: str
    value: str | dict[str, tuple[float, float]]
    page_number: int
    bounding_box: PageBox
    coordinate_system: str = "PDF_PAGE_SPACE_POINTS_TOP_LEFT"
    data_class: str = "UNKNOWN"
    verification_status: str = "NEEDS_REVIEW"


@dataclass(frozen=True)
class PdfObservationBatch:
    content_sha256: str
    source_artifact_id: str
    artifact_revision_id: str
    page_count: int
    observations: tuple[PdfObservation, ...]


def _checked_limits(limits: PdfObservationLimits) -> None:
    if min(limits.max_input_bytes, limits.max_pages, limits.max_records) < 1:
        raise PdfObservationError(
            PdfObservationFailureCode.INVALID_CONFIGURATION,
            "all PDF observation limits must be positive",
        )


def _box(raw: Any) -> PageBox:
    return PageBox(*(float(value) for value in raw))


def observe_pdf(
    content: bytes,
    *,
    source_artifact_id: str,
    artifact_revision_id: str,
    limits: PdfObservationLimits = PdfObservationLimits(),
    reject_unsupported_geometry: bool = True,
) -> PdfObservationBatch:
    """Extract positioned text spans and straight vector segments from PDF bytes.

    The content digest is over the exact input bytes.  Bounding boxes use PyMuPDF's
    normalized page space: points, origin at the top-left, x rightwards and y
    downwards.  No coordinate-to-real-world transformation is attempted.
    """

    _checked_limits(limits)
    if not isinstance(content, bytes):
        raise TypeError("content must be bytes")
    digest = hashlib.sha256(content).hexdigest()
    if len(content) > limits.max_input_bytes:
        raise PdfObservationError(
            PdfObservationFailureCode.INPUT_LIMIT_EXCEEDED,
            f"PDF has {len(content)} bytes; limit is {limits.max_input_bytes}",
        )

    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError as exc:
        raise PdfObservationError(
            PdfObservationFailureCode.PARSER_UNAVAILABLE,
            "PDF support requires the 'pdf' optional dependency",
        ) from exc

    try:
        document = fitz.open(stream=content, filetype="pdf")
    except Exception as exc:
        raise PdfObservationError(
            PdfObservationFailureCode.INVALID_DOCUMENT, "PDF parser rejected the document"
        ) from exc

    try:
        if document.needs_pass:
            raise PdfObservationError(
                PdfObservationFailureCode.ENCRYPTED_DOCUMENT,
                "password-protected PDFs are unsupported",
            )
        page_count = int(document.page_count)
        if page_count > limits.max_pages:
            raise PdfObservationError(
                PdfObservationFailureCode.PAGE_LIMIT_EXCEEDED,
                f"PDF has {page_count} pages; limit is {limits.max_pages}",
            )

        records: list[PdfObservation] = []

        def append(record: PdfObservation) -> None:
            if len(records) >= limits.max_records:
                raise PdfObservationError(
                    PdfObservationFailureCode.RECORD_LIMIT_EXCEEDED,
                    f"PDF observation limit is {limits.max_records}",
                )
            records.append(record)

        for page_index in range(page_count):
            page = document.load_page(page_index)
            page_number = page_index + 1
            text = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
            for block in text.get("blocks", ()):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", ()):
                    for span in line.get("spans", ()):
                        value = span.get("text", "")
                        if value:
                            append(PdfObservation("PDF_POSITIONED_TEXT", value, page_number, _box(span["bbox"])))

            for path in page.get_drawings(extended=False):
                if path.get("fill") is not None and reject_unsupported_geometry:
                    raise PdfObservationError(
                        PdfObservationFailureCode.UNSUPPORTED_GEOMETRY,
                        f"filled vector path on page {page_number} is unsupported",
                    )
                for item in path.get("items", ()):
                    operator = item[0]
                    if operator == "l":
                        start, end = item[1], item[2]
                        append(
                            PdfObservation(
                                "PDF_VECTOR_LINE",
                                {
                                    "start": (float(start.x), float(start.y)),
                                    "end": (float(end.x), float(end.y)),
                                },
                                page_number,
                                PageBox(
                                    min(float(start.x), float(end.x)),
                                    min(float(start.y), float(end.y)),
                                    max(float(start.x), float(end.x)),
                                    max(float(start.y), float(end.y)),
                                ),
                            )
                        )
                    elif reject_unsupported_geometry:
                        raise PdfObservationError(
                            PdfObservationFailureCode.UNSUPPORTED_GEOMETRY,
                            f"vector operator {operator!r} on page {page_number} is unsupported",
                        )

        return PdfObservationBatch(
            content_sha256=digest,
            source_artifact_id=source_artifact_id,
            artifact_revision_id=artifact_revision_id,
            page_count=page_count,
            observations=tuple(records),
        )
    finally:
        document.close()
