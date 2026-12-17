# Draft forecast selection records

`v3.forecast_selection.ForecastSelectionStore` records a proposed forecast rule,
an exact early source window, the selector's allowed input and its committed
question. This is offline preparation only. It calls no provider or outcome
loader and changes no study configuration, approved source or model.

Every stored record has `approved=False`, `execution_eligible=False` and
`exposure_assessment="not_attested"`. A hash or timestamp records identity and
sequence; neither proves that a human or model has never seen an outcome.
A read-only `GET /api/studies/{study_id}/prognosis-candidate` endpoint now returns an unapproved candidate. The existing explicit review path can bind its packet/commitment identity in a schema-2 prognosis review. Loading that approved review revalidates the commitment, source, question, cutoff and horizon; draft records themselves still cannot start a run. Legacy unbound schema-1 reviews retain their original meaning.

## Sequence

1. `save_protocol_draft` records explicit question, event, horizon, population,
   entry/cutoff/unknown rules and provenance. It never approves those rules.
2. `save_early_release_draft` validates the existing trusted two-field source
   and exact contiguous window. Private curator notes stay outside the selector
   packet. Source metadata must be bounded primitive values.
3. `selector_packet` returns only the draft rule, exact early text and safe
   identity fields. It does not return full narrative fields or curator prose.
4. `commit_draft` binds the exact question, horizon and declared decision to
   that packet. Any quoted support must occur in the supplied early text.
   A content-addressed commitment and immutable packet binding prevent silent
   replacement. `get_commitment` revalidates its saved dependencies.

An eligible *draft decision* is still ineligible for execution. Real adoption
requires the scientific question/cutoff review, outcome-blind access controls,
source approval and a separately reviewed integration with existing prognosis
records. Do not convert a draft to approval by editing JSON.

## Checks

Invented fixtures cover source-window/task/horizon mismatch, changed sources,
private metadata, altered commitments, symlink paths, idempotent reads and
recommits, and the absence of provider/outcome calls. The component has been
independently reviewed; software checks do not validate a forecast method.
