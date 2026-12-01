# PDF evidence bindings

`bind_pdf_evidence_packet` is a deterministic, fail-closed boundary between PDF
observations and manual review. It accepts a bounded collection of immutable
`PdfEvidenceSource` values plus explicit mappings. A successful call emits one
frozen, atomic packet; if any mapping fails, it emits rejection receipts and no
candidate. Packet and candidates are always `REFERENCE_ONLY` / `NEEDS_REVIEW`.

Every accepted mapping must name the exact source artifact, unambiguous revision,
SHA-256, source role, observation source ID, one-based page, reviewing operator,
and an explicit invertible affine coordinate transform. The transform must carry
an `approved_for_geometry=true` decision and a nonempty approval reference.
Approval permits the coordinate conversion only; it does not grant geometry
authority. Vector mappings must also reproduce the parser operator.

Each candidate exposes `evidence_locations` using exactly the seven PR81 keys:
`source_artifact_id`, `technical_source_revision_id`, `document_ref`,
`view_or_zone_ref`, `coordinate_system_ref`, `content_fragment_hash`, and
`locator`. The locator is a one-based `PAGE_BOX`. Candidate and packet IDs hash
the canonical binding and are stable across source and mapping input order.

The layer rejects stale hashes, absent or mismatched revisions, page/operator
mismatches, missing/unapproved/invalid transforms, duplicate revisions or
observations, role mismatches, raster promotion, omitted unsupported geometry,
duplicate bindings, and every `TECHNICAL_COUNT` request. Limits default to 16
sources and 256 mappings. Raster presence remains a page warning only; raster,
vector path-item, and observation counts never become technical instances.

The synthetic fixture documents the wire-shaped inputs and expected disposition.
It is illustrative rather than a new persisted schema: existing frozen DIOS schemas
are unchanged. Runtime synchronization, native application calls, and production
promotion are outside this module.
