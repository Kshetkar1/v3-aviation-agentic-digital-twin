# Forecast wording and probability quality

The opt-in `paired_prognosis_semantic_v1` protocol evaluates a saved forecast
against the separately reviewed later event and follow-through. It is distinct
from the diagnosis rubric. Its immutable rules, context and target horizon are
saved before predictions; the reference opens only after both predictions lock.

In the UI, **Use forecast-specific wording checks** selects the currently
configured Fable review model and the new protocol in the settings form. This
makes no model call and grants no source/model approval. Save configuration
before preparing a run. Existing saved protocols are not silently migrated.

The blinded reviewer gets opaque answer IDs, the exact early observations,
target, cutoff, horizon, later outcome and follow-through. Its evidence quotes
must match their sources. The saved request, response, protocol and normalized
judgments are revalidated when results are reopened.

Two different questions are kept separate:

- **Did the written forecast make the right event claim?** Explicit categorical
  claims can be correct, partly correct or incorrect. Missing answers are
  unanswered. Missing or ambiguous reference material stays unscorable or
  pending. Wrong aircraft, event, order or horizon cannot silently count as right.
- **Was its probability useful?** A probabilistic-only answer remains pending
  for categorical correctness. “45% chance” does not assert that an event must
  happen or must not happen. Its saved numerical probability is assessed
  separately with proper probability metrics. No 50% threshold is invented.

Probabilistic-only, unclear and abstaining answers cannot be promoted to
categorical success through the ordinary per-arm adjudication control. A separate independent review may correct a mistaken automatic interpretation.
Applying such a change requires a whole-pair decision with a cited review that
supports the new classification, exact answer quotations and an explicit reason.
It cannot be done just by changing a score label.

This evaluator is a model-based assessment, not independent ground truth or
proof of calibration. The independent-QC workflow supports this forecast
protocol through a separately blinded packet. Submitted and normalized reviews
are preserved; importing a review does not change scores until an explicit
whole-pair decision is saved. No forecast is labeled independently reviewed by
default, and a declared reviewer name is not proof of independence.
