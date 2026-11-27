# Specialist updates and expanded Bayesian view

**Current checkpoint:** the sections below preserve successive implementation history. The newer [research implementation checklist](docs/RESEARCH_IMPLEMENTATION.md) describes the completed synthetic experiment and the remaining scientific/course gates; older test counts and missing-feature statements below describe their respective increments.

## Accepted scope

One narrative submission is new evidence relative to declared, case-free specialist starting states. Preserve both those states and the updated assessments. Show the actual Bayesian graph and all its modeled alternatives, and keep the English before/after Bayesian comparison.

Fable and Astra remain the coordinators; the general agent always participates. Astra remains responsible for synthesis, encoding and decoding. Jev evaluates all synthesis candidates. No new live calls, credential changes or import of prior project case data are part of this implementation.

## Implementation tasks

1. **Backend: specialist records and numerical evidence.** Save the starting states before coordinator input; record each selected specialist's observations, hypotheses, changes and limitations. Provide an explicit invented statistical inverse example for electrical and avionics. Keep qualitative updates distinct from numerical inference. Share one inference receipt where the same model and evidence are used; never treat repeated agent statements as independent measurements.
2. **Backend: faithful graph projection.** Expose all actual nodes, states, parent relationships, conditional tables, observed states and prior/posterior marginals. Preserve unselected alternatives. An unreviewed live model must remain unavailable, and a diagnosis-only model must not acquire invented future-outcome branches.
3. **Interface: two expanded views.** Add selectable specialist before/after evidence records, plus a full-width expandable Bayesian graph with clickable nodes and probability-table details. Keep the existing English comparison distinct. Render source/model text safely and support narrow screens.
4. **Independent review and integration.** Verify case-free initial states, exact numerical inference, shared evidence use, complete graph coverage, unavailable-live behavior, saved-run replay and browser interactions. Use offline fixtures; no paid provider calls.

## Acceptance criteria

- A single demo submission shows all ten initial states and the selected specialists' update records.
- Electrical and avionics estimates match the explicit invented inverse model. Other agents do not claim a numerical update they did not perform.
- The expanded graph uses the same recorded model/evidence as the numerical result. Every modeled state remains inspectable.
- Source evidence, probability provenance, limitations and actual execution events are visible without requiring users to read raw prompts.
- The app preserves both specialist before/after evidence and English before/after Bayesian comparisons.
- Offline tests and browser verification pass, and no prototype result is labeled calibrated real-aircraft performance or P3 course completion.

## Status

Implemented locally. All 34 offline tests pass. Independent review found no blocking backend or semantic issues. Browser verification confirmed the electrical and avionics before/after records, graph expansion, all alternative states, and evidence links. A discovered narrow-pane overflow was corrected; the graph now fits its 530-pixel test container without horizontal overflow. Exact numerical values remain in the saved data while visible labels are formatted for readability.

The local workbench is running at <http://127.0.0.1:8763/>. Files remain uncommitted and nothing has been pushed. No live model calls or credential changes were made for this increment.

## Remaining research boundary

The invented inverse example estimates a cause state; it does not establish an aircraft-specific calibration model. A real numerical P3 result requires applicable data, a defensible measurement/model relationship and justified parameters. Live provider access was subsequently verified with invented data, while reviewed live Bayesian parameters remain unresolved.

## Main-diagram visibility follow-up

The user clarified that opening a separate expanded section is insufficient: the architecture overview itself must show the specialist updates and branching Bayesian probabilities.

- Place compact specialist before/after records directly after the routed-agent layer.
- Show Jev's highest estimates with their own label.
- Replace the single Bayesian overview box with a visible diagnostic tree from observed evidence to every modeled cause alternative. Display prior and posterior values and highlight the highest posterior within the modeled alternatives.
- Show applicable conditional evidence likelihoods using the actual saved conditional tables; do not present them as future outcomes or joint path probabilities.
- Preserve the full graph and detailed specialist panels for deeper inspection. Before execution, display unknown values rather than invented results.

This visibility adjustment is implemented. Browser verification confirmed four inline specialist update cards, all three modeled explanation branches and one highest-posterior highlight in the main architecture flow. Jev estimates remain separately labeled, and a visible note identifies the shared specialist/Bayesian calculation. JavaScript checks passed. This changes presentation of existing saved calculations, not the underlying probability model.

## Image-style connected network and supported scenario

The user supplied two visual references and requested connected oval event nodes rather than the explanation-card view. They also approved highlighting the most likely supported scenario.

1. Extend exact enumeration to retain the most probable complete assignment conditional on the admitted evidence, its unnormalized joint weight, normalized posterior probability, and tie count. Never construct the result by choosing individual marginal maxima.
2. Expose that computed scenario in the saved graph. Keep every existing state, dependency and probability table unchanged. Live inference without an admitted model stays unavailable.
3. Render the actual model in the main architecture as connected oval nodes, with prior/posterior state values adjacent to each node. Highlight the jointly selected states and preserve alternatives. Label the result as a modeled scenario, not a safest action or automatically a chronological path.
4. Test a network where marginal maxima disagree with the joint maximum, tied maxima, evidence conditioning, and the actual browser display. Keep the specialist updates and original English comparison intact.

Implemented and verified. The main architecture now renders connected oval variables with all state probabilities and a highlighted joint scenario. Browser checks confirmed all three model variables, two real dependency arrows, all alternative states, and a 350-pixel canvas that fits its container. The joint scenario is computed from complete assignments and handles ties; it does not use separate marginal maxima. The current demo's limited topology remains explicit; reference-image accident events and probabilities are not implementation fixtures.

## Authorized live connection follow-up

The user explicitly requested reuse of the reference project's existing API connections. V3 now uses that project's Python runtime for bounded Keychain retrieval when it is present; keys remain in Keychain and are never copied to project files. A fresh invented-input live run completed through Fable, Astra, Jev, encoding and decoding after a wording-validator false positive was fixed. Its numerical Bayesian result correctly remains unavailable. The unsuccessful original attempt is preserved separately from the later successful run. All 46 offline tests pass after the runtime and uncertainty-language fixes.

## Deeper, expandable explanation tree

The user approved the illustrated multi-level charging-warning example and requested it inside the product. Implement a separate proposed explanation map, with reported observations, possible mechanisms and possible underlying causes. Preserve evidence quotations, explanations and the proposed status of each relationship. New branches have unknown probabilities and do not become numerical Bayesian nodes, observations or parameter values automatically.

- Backend: retain the approved invented illustration as a demo fixture; ask Astra for a bounded, validated proposed explanation map during live runs. Reject invented observed facts, unsupported probability values, broken references and cycles.
- Interface: provide a default “Why could this happen?” view with node expansion, “Expand all,” collapse controls, and node evidence/details. Keep the existing calculated-model view and its supported joint scenario separate.
- Verification: test multi-level branches, shared causes, source bindings, unknown probabilities, graph bounds, unchanged numerical results and actual browser interactions. Do not call a proposal a solved inverse problem or a validated aircraft diagnosis.

Implemented and reviewed. The demo has 12 proposed nodes with branching and rejoining relationships. Browser checks confirmed node-by-node expansion, all 12 nodes in “Expand all,” collapse to the two reported observations, and switching back to the calculated model. Shared causes appear once; every proposal probability remains unknown. All 60 offline tests pass.

The new Astra proposal stage also returned a valid seven-node graph in a live invented-input test. The original full-run attempt stopped on an overly strict final wording check. After fixing that check, the saved live responses revalidated successfully with zero further provider calls; the failed original and the labeled revalidation record are preserved separately. This revalidation is not a second fresh live execution.

## Case memory, staged comparison, and decisions

The user approved adding case memory before coordination, previous/current specialist and probability comparisons, and a previous/updated decision at the end. This increment preserves the existing standalone flow and the separate explanation/calculation views.

1. Store cases with immutable linked evidence-stage records, fixed model/version and historical condition, conflict detection and duplicate-evidence handling.
2. Reuse the agent pipeline with only stage-available evidence, prior-stage specialist states, and numerical inference from the original prior plus unique accumulated observations.
3. Add an auditable expected-loss decision comparison using explicitly invented research costs in the staged demo. Unsupported live numerical decisions stay unavailable.
4. Add case selection, saved-stage navigation, a case-memory node, previous/current values, decision comparison, and whole-case export to the interface.
5. Verify restart/replay, isolation between cases, no future leakage, deduplication, stale update rejection, unchanged prior records, failure handling and the browser workflow.

Implemented and independently reviewed. All 78 offline tests pass, including linked-case HTTP integration, immutable stage reloads, duplicate and stale-head checks, failed-stage preservation, original-prior recomputation, and expected-loss arithmetic. Browser verification confirmed the warning-only first stage, the second evidence stage, previous-stage navigation, earlier/current specialist and oval-node probabilities, the changed demo decision, and expansion of all 12 proposed nodes. The local workbench runs on port 8763. This increment used no new live provider calls and does not declare P1–P4 reports complete or import an older research dataset.

## Saved live-run history

The user requested a way to explore past live work. The interface now has a Saved run history panel with a default Live filter and optional All filter. Summary records include the saved status, historical-report condition, narrative preview, and an explicitly sourced timestamp. Opening a record shows its full saved inputs and outputs without calling models or changing the working draft. Failed attempts and saved response revalidations keep distinct labels; older files use a labeled file timestamp rather than an invented execution time.

Implemented with 81 passing offline tests and browser verification of the existing live history, saved revalidation, incomplete attempt, and draft restoration. Tests cover provider-free/read-only listing, legacy metadata, corrupt-file handling, and reopening every supported record ID format. No new live provider calls or credential changes were required.

## Full-page History and DM Sans

The user requested a History button opening a whole page, simple navigation, all saved work in one place, and DM Sans. The History page now lists linked cases and standalone runs with an All/Live filter. It supports workspace navigation and browser Back/Forward; opening a case restores its saved stage, while case failures remain separate inspectable records. New and existing runs remain stored locally, with unexpected execution failures saved as incomplete records when no stage trace is returned.

DM Sans is bundled locally with its SIL Open Font License. The application does not request fonts from a third-party server. Browser inspection confirmed the actual custom DM Sans font was used. All 84 offline tests and JavaScript syntax checks pass; browser checks verified full-page visibility, filtering, Back/Forward, reopening a linked case, and the font. No paid provider calls were made for this change.

## Research and course verification

The current source and research status is in [the research implementation checkpoint](docs/RESEARCH_IMPLEMENTATION.md). The requested architecture and synthetic mathematical demonstration are implemented; a controlled real-data history/no-history experiment, validated aircraft prognosis, scientific evaluation and final P1–P4 submission evidence remain incomplete. The earlier private source-pointer audit is retained locally and excluded from publication. Earlier reference-project experiments are not represented as V3 results.
