# Bounded PDF observation adapter

`dios.pdf_observations.observe_pdf` converts exact PDF bytes into evidence-only
observations. Install it with `pip install -e '.[pdf]'`. PyMuPDF is the sole parser
dependency and is constrained to `>=1.24.0,<1.27.0`; importing `dios` does not import
or require it.

Every batch retains the SHA-256 of the exact bytes and nonempty caller-supplied
artifact and revision IDs. Each observation has a deterministic, nonempty source ID.
Bounded per-page metadata records the one-based page number, normalized rotation
(0/90/180/270), media box, and crop box. Coordinates are finite, ordered page-space
points. Every interpretation remains `data_class=UNKNOWN` and
`verification_status=NEEDS_REVIEW`.

## Geometry support and provenance

Positioned text spans retain their page and span box. Every vector path item reported
by PyMuPDF is retained as `PDF_VECTOR_PATH_ITEM`, including its parser operator label,
immutable operands, page/path/item indexes, path box, close-path flag, stroke/fill
colors, and stroke width. Curves, rectangles/quads, fills, and straight segments are
therefore observations rather than promoted technical objects.

A PyMuPDF drawing item is a parser-normalized path action. It is **not** guaranteed to
map one-to-one to a raw PDF content-stream operator, drawing object, component, or
quantity. Neither tests nor consumers may use action counts as technical instance
counts or as evidence of source authority.

If a future/parser-specific operand cannot be represented, the default behavior fails
the whole read with `PDF_UNSUPPORTED_GEOMETRY`. When
`reject_unsupported_geometry=False` explicitly requests a lossy read, the item is not
silently dropped: a deterministic omission receipt retains its source ID, page,
path/item indexes, parser operator, and reason. No partial batch is returned on any
other failure.

For a page where `PyMuPDF.Page.get_image_info(hashes=False, xrefs=True)` reports any
raster content, the adapter adds exactly one `PDF_RASTER_CONTENT_PRESENCE` observation.
It remains `UNKNOWN` / `NEEDS_REVIEW`; its deterministic source ID is bound to the
exact content hash and page. Its box is the page crop box and means only “this page,”
not raster geometry. The value retains the exact parser API and arguments that
reported presence. Text and vector observations on the same page are preserved.

The presence record deliberately omits image boxes, transforms, pixel or physical
dimensions, hashes, xrefs, occurrence counts, object identity, and quantities. It is
not OCR and does not identify what the raster depicts. Clipping paths, shadings,
patterns, and annotations remain outside this adapter's observation contract; their
absence is not a statement that the PDF lacks them. Encrypted/password-protected
documents fail closed.

## Coordinate and semantic limitations

Coordinates are PyMuPDF-normalized PDF page-space points: origin at the top-left,
positive x rightwards and positive y downwards. Media/crop metadata makes parser
rotation and crop normalization explicit. Stroke joins, caps, layers, rendering order,
font semantics, and transformations are not reconstructed as engineering geometry.

The adapter does not infer drawing scale, physical units, source authority, revision
authority, quantities, object identity, completeness, or engineering interpretation.
Budgets bound input bytes, pages, and emitted observations. A malformed PDF, budget
breach, empty source identifier, missing parser, encrypted document, or unsupported
operand produces a typed `PdfObservationError`.

The real-parser test gate is explicit: parser regressions run only when the `pdf`
optional dependency is installed, and otherwise skip with an installation message.
Fixtures are generated entirely in memory and contain public-safe synthetic text and
geometry or raster pixels only. Tests verify stable hashes, provenance, page metadata,
mixed-page preservation, raster-only page presence, and fail-closed behavior without
asserting a one-to-one PDF-operator or technical-instance count.
