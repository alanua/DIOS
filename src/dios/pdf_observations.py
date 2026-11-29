"""Bounded, evidence-only extraction of PDF text, vector, and raster presence."""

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
    INVALID_SOURCE_ID = "PDF_INVALID_SOURCE_ID"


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
class PdfPageMetadata:
    page_number: int
    rotation_degrees: int
    media_box: PageBox
    crop_box: PageBox


@dataclass(frozen=True)
class PdfOmissionReceipt:
    """Evidence that a parser-reported item was intentionally omitted."""

    source_id: str
    page_number: int
    path_index: int
    item_index: int
    parser_operator: str
    reason: str = "UNSUPPORTED_PARSER_VECTOR_ITEM"


@dataclass(frozen=True)
class PdfObservation:
    observation_type: str
    value: str | dict[str, Any]
    page_number: int
    bounding_box: PageBox
    source_id: str
    coordinate_system: str = "PDF_PAGE_SPACE_POINTS_TOP_LEFT"
    data_class: str = "UNKNOWN"
    verification_status: str = "NEEDS_REVIEW"


@dataclass(frozen=True)
class PdfObservationBatch:
    content_sha256: str
    source_artifact_id: str
    artifact_revision_id: str
    page_count: int
    pages: tuple[PdfPageMetadata, ...]
    observations: tuple[PdfObservation, ...]
    omission_receipts: tuple[PdfOmissionReceipt, ...]


def _checked_limits(limits: PdfObservationLimits) -> None:
    if min(limits.max_input_bytes, limits.max_pages, limits.max_records) < 1:
        raise PdfObservationError(PdfObservationFailureCode.INVALID_CONFIGURATION, "all PDF observation limits must be positive")


def _box(raw: Any) -> PageBox:
    return PageBox(*(float(value) for value in raw))


def _point(raw: Any) -> tuple[float, float]:
    return (float(raw.x), float(raw.y))


def _operand(raw: Any) -> Any:
    """Convert PyMuPDF geometry into immutable, deterministic Python values."""

    if hasattr(raw, "ul") and hasattr(raw, "ur") and hasattr(raw, "ll") and hasattr(raw, "lr"):
        return tuple(_point(getattr(raw, corner)) for corner in ("ul", "ur", "ll", "lr"))
    if hasattr(raw, "x0") and hasattr(raw, "y0") and hasattr(raw, "x1") and hasattr(raw, "y1"):
        return (float(raw.x0), float(raw.y0), float(raw.x1), float(raw.y1))
    if hasattr(raw, "x") and hasattr(raw, "y"):
        return _point(raw)
    if isinstance(raw, (tuple, list)):
        return tuple(_operand(value) for value in raw)
    if isinstance(raw, (str, int, float, bool)) or raw is None:
        return raw
    raise TypeError(f"unsupported parser operand type: {type(raw).__name__}")


def observe_pdf(
    content: bytes,
    *,
    source_artifact_id: str,
    artifact_revision_id: str,
    limits: PdfObservationLimits = PdfObservationLimits(),
    reject_unsupported_geometry: bool = True,
) -> PdfObservationBatch:
    """Extract text and every parser-reported vector path item from PDF bytes.

    Vector items are parser path actions, not a count of technical objects and not
    necessarily a one-to-one representation of PDF content-stream operators.
    """

    _checked_limits(limits)
    if not isinstance(content, bytes):
        raise TypeError("content must be bytes")
    if not isinstance(source_artifact_id, str) or not source_artifact_id.strip():
        raise PdfObservationError(PdfObservationFailureCode.INVALID_SOURCE_ID, "source_artifact_id must be nonempty")
    if not isinstance(artifact_revision_id, str) or not artifact_revision_id.strip():
        raise PdfObservationError(PdfObservationFailureCode.INVALID_SOURCE_ID, "artifact_revision_id must be nonempty")
    digest = hashlib.sha256(content).hexdigest()
    if len(content) > limits.max_input_bytes:
        raise PdfObservationError(PdfObservationFailureCode.INPUT_LIMIT_EXCEEDED, f"PDF has {len(content)} bytes; limit is {limits.max_input_bytes}")

    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError as exc:
        raise PdfObservationError(PdfObservationFailureCode.PARSER_UNAVAILABLE, "PDF support requires the 'pdf' optional dependency") from exc

    try:
        document = fitz.open(stream=content, filetype="pdf")
    except Exception as exc:
        raise PdfObservationError(PdfObservationFailureCode.INVALID_DOCUMENT, "PDF parser rejected the document") from exc

    try:
        if document.needs_pass:
            raise PdfObservationError(PdfObservationFailureCode.ENCRYPTED_DOCUMENT, "password-protected PDFs are unsupported")
        page_count = int(document.page_count)
        if page_count > limits.max_pages:
            raise PdfObservationError(PdfObservationFailureCode.PAGE_LIMIT_EXCEEDED, f"PDF has {page_count} pages; limit is {limits.max_pages}")

        records: list[PdfObservation] = []
        page_metadata: list[PdfPageMetadata] = []
        omissions: list[PdfOmissionReceipt] = []

        def append(record: PdfObservation) -> None:
            if len(records) >= limits.max_records:
                raise PdfObservationError(PdfObservationFailureCode.RECORD_LIMIT_EXCEEDED, f"PDF observation limit is {limits.max_records}")
            records.append(record)

        for page_index in range(page_count):
            page = document.load_page(page_index)
            page_number = page_index + 1
            rotation = int(page.rotation)
            if rotation not in (0, 90, 180, 270):
                raise PdfObservationError(PdfObservationFailureCode.INVALID_DOCUMENT, f"invalid rotation on page {page_number}")
            page_crop_box = _box(page.cropbox)
            page_metadata.append(PdfPageMetadata(page_number, rotation, _box(page.mediabox), page_crop_box))

            text = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
            text_index = 0
            for block in text.get("blocks", ()):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", ()):
                    for span in line.get("spans", ()):
                        value = span.get("text", "")
                        if value:
                            source_id = f"{digest}:p{page_number}:text:{text_index}"
                            append(PdfObservation("PDF_POSITIONED_TEXT", value, page_number, _box(span["bbox"]), source_id))
                            text_index += 1

            for path_index, path in enumerate(page.get_drawings(extended=False)):
                path_box = _box(path["rect"])
                for item_index, item in enumerate(path.get("items", ())):
                    operator = str(item[0])
                    source_id = f"{digest}:p{page_number}:path:{path_index}:item:{item_index}"
                    try:
                        operands = tuple(_operand(value) for value in item[1:])
                    except (TypeError, ValueError) as exc:
                        if reject_unsupported_geometry:
                            raise PdfObservationError(PdfObservationFailureCode.UNSUPPORTED_GEOMETRY, f"vector item {operator!r} on page {page_number}, path {path_index}, item {item_index} is unsupported") from exc
                        omissions.append(PdfOmissionReceipt(source_id, page_number, path_index, item_index, operator))
                        continue
                    append(PdfObservation(
                        "PDF_VECTOR_PATH_ITEM",
                        {
                            "parser_operator": operator,
                            "operands": operands,
                            "path_index": path_index,
                            "item_index": item_index,
                            "close_path": bool(path.get("closePath", False)),
                            "stroke_color": _operand(path.get("color")),
                            "fill_color": _operand(path.get("fill")),
                            "stroke_width": float(path.get("width", 0.0)),
                        },
                        page_number,
                        path_box,
                        source_id,
                    ))

            # Emit only page-level presence. The parser also reports raster
            # dimensions, transforms, boxes, digests, and xrefs, but those are
            # deliberately not retained or promoted to image/object evidence.
            raster_items = page.get_image_info(hashes=False, xrefs=True)
            if raster_items:
                append(PdfObservation(
                    "PDF_RASTER_CONTENT_PRESENCE",
                    {
                        "presence": "PARSER_REPORTED",
                        "scope": "PAGE",
                        "parser_api": "PyMuPDF.Page.get_image_info",
                        "parser_arguments": {"hashes": False, "xrefs": True},
                    },
                    page_number,
                    page_crop_box,
                    f"{digest}:p{page_number}:raster:presence",
                ))

        return PdfObservationBatch(digest, source_artifact_id, artifact_revision_id, page_count, tuple(page_metadata), tuple(records), tuple(omissions))
    finally:
        document.close()
