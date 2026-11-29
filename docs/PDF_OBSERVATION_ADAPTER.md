# Bounded PDF observation adapter

`dios.pdf_observations.observe_pdf` converts exact PDF bytes into evidence-only
observations. Install it with `pip install -e '.[pdf]'`. PyMuPDF is the sole parser
dependency and is constrained to `>=1.24.0,<1.27.0`; importing `dios` does not import
or require it.

Every result retains the SHA-256 of the exact byte string, caller-supplied source
artifact and revision identifiers, a one-based page number, and a page-space bounding
box. Every interpretation is explicitly `data_class=UNKNOWN` and
`verification_status=NEEDS_REVIEW`.

## Geometry support matrix

| PDF content | Behavior | Provenance |
| --- | --- | --- |
| Positioned text spans | Supported | Page and span bounding box |
| Straight stroked line segments | Supported | Page, endpoints, and bounding box |
| Bézier curves | Unsupported; typed failure by default | Page and operator in error |
| Rectangle/quad operators | Unsupported; typed failure by default | Page and operator in error |
| Filled paths | Unsupported; typed failure by default | Page in error |
| Raster images, clipping paths, shadings, patterns, annotations | Not extracted | None |
| Encrypted/password-protected documents | Unsupported; typed failure | None |

Unsupported path operators fail the entire read by default so partial geometry is not
mistaken for complete geometry. Setting `reject_unsupported_geometry=False` permits a
lossy text/line-only read, but does not produce records for omitted operations.

## Coordinate and semantic limitations

Coordinates are PyMuPDF-normalized PDF page-space points: origin at the top-left,
positive x to the right, and positive y downwards. Page rotation/crop normalization
is parser-defined. Stroke width, joins, caps, clipping, layers, rendering order, font
semantics, and transformations are not reconstructed as engineering geometry.

The adapter does not infer drawing scale, physical units, source authority, revision
authority, quantities, object identity, completeness, or engineering interpretation.
Budgets bound input bytes, pages, and emitted records. A budget breach, malformed PDF,
encrypted PDF, missing parser, or unsupported geometry produces a typed
`PdfObservationError`; no partial batch is returned.

Tests generate PDFs entirely in memory with PyMuPDF. They contain only synthetic text
and geometry and assert real parser extraction, repeatable hashes/boxes, and fail-closed
bad-document, budget, and unsupported-geometry behavior.
