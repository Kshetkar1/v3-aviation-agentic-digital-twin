# Reusing historical learning across studies

A diagnosis study and a prognosis study may explicitly reference the same
compatible historical-learning plan. This does not clone its notebooks, replay
its completed reports, or approve its probability tables for a different task.
The without-history arm still receives no historical notes.

## API and UI

Open a saved target study and expand **Reuse an existing historical-learning
notebook**. The list shows compatible source plans and how many reports they
have actually completed. Choose a mode and **Save learning link**, then **Use
this learning link** and save the execution configuration. Saving or selecting
a link makes no model calls.

- `GET /api/studies/{target}/learning-lineages` returns compatible plan and saved
  link metadata, without report text or notebook contents.
- `POST /api/studies/{target}/learning-lineages` accepts exactly
  `source_plan_id`, `mode`, and `starting_version_id`.
- `GET /api/studies/{target}/learning-lineages?lineage_id={sha256}` revalidates
  a selected immutable link.
- Set `learning_lineage_id` in the target execution settings. Preparation uses
  its original `source_plan_id`; it must not create a new target learning plan.

Modes:

- `continuation`: reuse the original completed prefix, then learn only its
  remaining reports in the original order. The source plan remains the owner
  of all new receipts and versions. A competing or changed checkpoint stops
  execution rather than silently shifting the experiment.
- `frozen_snapshot`: use exactly the selected existing notebook. Do not learn
  more reports, even if the original source plan later advances. A 50-report
  snapshot remains 50 reports; it does not count as the full 1,410-report study.

## Checks

The binding fixes target/source study configurations, original plan identity,
dataset and cohort, role roster, learning model identity, learning method,
report order and exclusions, plus the starting notebook and exact processed
prefix. Original notebook ancestry and source receipts remain intact. Every
held-out target event must be excluded from the history. The live learning
provider must match the bound provider and model, not just its display name.

Creating/resolving links respects the source learning lock. An active or
uncertain continuation cannot be silently adopted. Frozen progress in the UI
shows the actual pinned notebook; separately labeled source progress is not
presented as knowledge used in that execution.

The target's model applicability, evidence coding, probability tables, source
clearance, budget and final-test readiness remain independent requirements.
A history link alone does not make a target study ready or prove learning helps.
