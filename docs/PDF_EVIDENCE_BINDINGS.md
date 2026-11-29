# PDF evidence bindings

`dios.pdf_evidence_bindings.bind_pdf_evidence` is a deterministic, fail-closed
boundary between PDF observations and manual review. It accepts an immutable
`PdfObservationBatch` plus explicit `ManualPdfEvidenceMapping` values. It emits
only frozen `PdfEvidenceCandidate` values with status `REVIEW_ONLY`, or frozen
rejection receipts. A candidate is not a technical fact, quantity, measurement,
or approval.

Every accepted mapping must name the exact source artifact, unambiguous revision,
SHA-256, observation source ID, one-based page, reviewing operator, and an explicit
invertible affine coordinate transform. Vector mappings must also reproduce the
parser operator. Candidate IDs are SHA-256 hashes of a canonical JSON binding and
are stable across input order and process runs.

The layer rejects stale hashes, absent or mismatched revisions, page/operator
mismatches, missing or invalid transforms, raster promotion, parser geometry that
the observation adapter omitted as unsupported, duplicate bindings, and every
request whose claim kind is `TECHNICAL_COUNT`. The order of checks is stable, so a
mapping has one deterministic primary rejection reason. Raster presence remains a
page-level warning only; vector path-item or observation counts must never be used
as technical instance counts.

The synthetic fixture documents the wire-shaped inputs and expected disposition.
It is illustrative rather than a new persisted schema: existing frozen DIOS schemas
are unchanged. Runtime synchronization, native application calls, and production
promotion are outside this module.
