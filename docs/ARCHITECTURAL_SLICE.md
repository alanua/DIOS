# Architectural evidence slice v0.1

Status: `SYNTHETIC / REVIEW-ONLY / REFERENCE-ONLY`

This bounded implementation exercises the first post-freeze DIOS vertical slice:
architectural room, wall, and opening measurement with a structural geometry
cross-check. It consumes immutable record values representing already-registered
technical source revisions and explicit drawing-space geometry. It does not ingest
drawings, call CAD/BIM applications,
persist records, grant authority, or mutate project state.

## Evaluation contract

`evaluate_architectural_slice(packet)` checks, in one deterministic pass:

1. every pinned revision hash still matches the registered current hash, source
   revision IDs are unique, and each evidence locator names one immutable source
   revision ID whose document and revision metadata match that member;
2. every measurement names the one exact revision set;
3. a verified, positive control dimension has same-unit drawing and real values and
   registered evidence;
4. each representation, measurement, scale control, and structural cross-check
   resolves to registered evidence locations;
5. installed representations are deduplicated by `technical_entity_id`, while legend
   samples are excluded and unresolved physical identity blocks use;
6. architectural and structural offsets agree within an explicit tolerance, and
   their evidence identifies independent architectural and structural documents;
7. room polygon rings are explicitly closed, simple (non-self-intersecting), and
   have positive shoelace area; wall axes have only positive-length segments; and
   wall/opening dimensions are positive;
8. every opening has an installed parent wall, each wall deduction covers exactly
   its uniquely linked openings once, and gross/net dependencies remain on that wall.

After all gates pass, the evaluator applies the verified control-dimension factor to
the drawing geometry using `Decimal` arithmetic. Polygon square millimetres are
scaled and converted to square metres, polyline millimetres are scaled and converted
to metres, and opening dimensions are scaled before derivation. The wall height is
the explicitly evidenced 2800 mm physical section dimension, independent of drawing
scale. Wall gross area is length times that evidence-backed section height; deduction
is the sum of exactly the parent-linked opening areas; net area is gross less
deduction. Installed opening count uses unique installed identities, not the number
of plan, section, elevation, or legend representations.
No caller-supplied measurement value is accepted or passed through.

Failures return a `BLOCKED` result with stable `SliceFailureReason` values and no
quantities. Malformed packets fail closed as `INVALID_INPUT` rather than partially
evaluating.

## Output and authority

A successful result is `REVIEW_READY`, never approved. Its calculated quantities use
the frozen `DataClass.CALCULATED` and `VerificationStatus.NEEDS_REVIEW` values. Both
the result and every quantity are frozen values, and `to_reference_dict()` returns a
recursively immutable reference view. All output authority is permanently
`REFERENCE_ONLY`; this module exposes no authority-promotion operation.

The SHA-256 deterministic receipt covers a canonical hash of the complete packet,
the ordered validation outcome, deduplicated entity identities, quantity values, and
output authority. Replaying the same packet produces the same receipt.

## Synthetic fixture

`fixtures/synthetic/architectural_slice_v01.json` is the single positive fixture for
this slice. It is public-safe and fully synthetic. It contains two pinned source
revisions, exact revision-ID-bound evidence locators, a control dimension, an
explicitly closed polygon, polyline and opening geometry, a 2800 mm physical wall
height, duplicate plan/section or elevation representations, a
non-instance legend sample, eight measurements, and one within-tolerance
architectural/structural comparison.

Negative tests derive independent in-memory variants from that positive fixture.
They cover unverified, conflicting, and incomplete scale control; missing evidence;
revision mixing, duplicate or mismatched immutable revision IDs, and stale revisions;
ambiguous physical identity; structural conflict and non-independent source identity;
broken parent/dependency topology; self-intersecting or ambiguously closed polygons;
and malformed, degenerate, or non-positive geometry.
No negative fixture files or non-public data are used.
