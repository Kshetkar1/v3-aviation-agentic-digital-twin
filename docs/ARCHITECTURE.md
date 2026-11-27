# Architecture guide

V3 makes the route from a reported observation to an answer inspectable. It separates the agent execution graph, a proposed explanation graph, and a numerical Bayesian graph. These graphs answer different questions.

## Contents

- [Execution contract](#execution-contract)
- [Three graphs](#three-graphs)
- [Numerical and case updates](#numerical-and-case-updates)
- [Learning and comparison](#learning-and-comparison)
- [Final explanation and review](#final-explanation-and-review)
- [Concurrency and stopping](#concurrency-and-stopping)
- [Persistence and boundaries](#persistence-and-boundaries)
- [Current evidence and limits](#current-evidence-and-limits)

## Execution contract

| Stage | Input | Output and rule |
| --- | --- | --- |
| Case memory | Original case state and evidence released so far | Previous specialist states and original prior; no future evidence |
| Fable + Astra coordinators | Current narrative and available roles | Preserve both routing decisions; take their union |
| Relevant specialists + General | Current evidence and permitted history | Exact observation quotes, hypotheses and missing information; General always participates |
| Astra synthesis | Specialist assessments | Distinct candidate statements bound to supporting evidence |
| Jev | Every candidate | Retain every estimate; sort descending, then by candidate ID for ties |
| Candidate handoff | All ranked candidates | Forward every candidate, including low and zero estimates; no top-two cutoff |
| Astra encoding | Observations plus ranked candidates as context | Only admitted observations become numerical evidence; hypotheses and scores do not |
| Numerical engine | Explicit model, original prior and unique evidence | Calculated posterior and supported outputs, or an explicit unavailable result |
| Astra final writer | Evidence, candidates, estimates and unchanged numerical result | Structured diagnosis/prognosis prose without replacement numbers |
| Fable final review | Written explanation and the same source material | Check evidence, contradictions, uncertainty and forecast support |
| Save and display | Accepted explanation or incomplete trace | English before/after inference, actual numerical outputs, review status and usage |

The roster is nine domain specialists plus General. Roles describe perspectives, not separate claims that their opinions are independent evidence. See the [role table](../README.md#the-specialist-perspectives).

```mermaid
flowchart TD
    INPUT[Submitted narrative] --> MEMORY[Optional linked-case memory]
    MEMORY --> F[Fable routing]
    MEMORY --> A[Astra routing]
    F --> UNION[Union of selected roles]
    A --> UNION
    UNION --> DOMAIN[Selected domain specialists]
    UNION --> GENERAL[General: always included]
    DOMAIN --> SYN[Astra synthesis]
    GENERAL --> SYN
    SYN --> JEV[Jev scores every candidate]
    JEV --> ALL[All ranked candidates retained and forwarded]
    ALL --> BEFORE[Saved pre-Bayesian English]
    BEFORE --> ENCODE[Astra evidence encoding]
    ENCODE --> MODEL[Explicit admitted numerical model or unavailable status]
    MODEL --> WRITE[Astra final explanation]
    WRITE --> REVIEW[Fable review]
    REVIEW -->|Accept| SAVE[Save final result]
    REVIEW -->|Revise| REV[Astra: one bounded revision]
    REV --> RECHECK[Fable recheck]
    RECHECK -->|Accept| SAVE
    REVIEW -->|Reject or fail| PARTIAL[Save incomplete trace]
    RECHECK -->|Reject or fail| PARTIAL
```

The `selected` field is retained for compatibility with older saved records. On new runs it contains every ranked candidate; `candidate_handoff` records the mode, counts and forwarded IDs. Historical results are not migrated to make their old behavior look different.

## Three graphs

| Graph | What its arrows mean | What it may claim |
| --- | --- | --- |
| Main agent flow | Execution and data handoff | Which actor actually ran, with what input and status |
| Expandable explanation tree | Proposed cause-to-effect relationships | Possible mechanisms with evidence/rationale; unsupported probabilities stay unknown |
| Numerical model | Dependencies defined by the admitted model | Calculated node distributions and a joint scenario under stated assumptions |

Drawing an explanation branch does not add a variable or probability table to the numerical model. A matching quote establishes that text was supplied, not that a proposed physical mechanism is correct.

The highlighted numerical scenario maximizes the joint modeled assignment conditional on evidence. It is not assembled from separate node-wise winners, does not prove a chronological accident sequence, and does not select the safest action. A decision requires its own explicit loss model.

## Numerical and case updates

The standalone discrete engine validates the graph and complete conditional probability tables. It rejects invalid probabilities, cycles and unsupported evidence states. Live inputs cannot silently use the invented fixture model.

The synthetic research model adds a physical forward/inverse example:

```text
Connected supply:  V_bus = V_source × R_load / (R_source + R_load)
Disconnected supply:  V_bus(t) = V_initial × exp(-t / (R_load × C))
Indicated voltage:  V_indicated = V_bus + indicator_bias
Observation model:  y = predicted_voltage(state, t) + measurement_error
Inverse update:  P(state | y) ∝ P_original(state) × product of unique likelihoods
```

Source voltage, resistance, capacitance, bias, noise and loss values in the teaching model are invented. The inverse estimates a discrete condition distribution; it does not fit every physical parameter.

```mermaid
flowchart LR
    PRIOR[Original case prior] --> UPDATE[Condition on unique available evidence]
    EVIDENCE[Evidence released through current stage] --> UPDATE
    UPDATE --> POST[Updated condition distribution]
    POST --> FORECAST[Declared future event and horizon]
    POST --> DECISION[Expected losses under explicit loss table]
    OLD[Previous saved stage] -.-> VIEW[Before and after comparison]
    POST --> VIEW
```

The previous stage is used for comparison, not multiplied into the same evidence again. Shared numerical receipts prevent identical observations from being counted separately at the specialist and downstream views. Repeating an observation or having more agents discuss it does not produce independent support.

Diagnosis and prognosis remain separate:

- A diagnosis is a current modeled explanation or a tentative candidate assessment.
- A prognosis requires an explicit future target and time horizon. The physical bench has these. The basic three-variable demonstration does not.
- A generic `outcome` node or a Jev score is insufficient to label a result as a future prediction.

## Learning and comparison

There are three distinct updates:

1. **Historical knowledge:** source-backed report memory and documented parameter/knowledge changes before test queries.
2. **Current case state:** new evidence changes that case's assessment.
3. **Foundation-model weights:** not trained by the implemented workflow.

The synthetic experiment demonstrates the first two. It processes complete annotated invented reports into role-specific notes and a Dirichlet-smoothed categorical prior. Historical knowledge stays frozen while each held-out case is processed.

The real preparation path preserves complete available historical narrative fields, field hashes, recipients and a lexical retrieval index. This makes the source library reusable after restart. It does not establish that every live specialist has read the entire library or learned correct causal rules.

```mermaid
flowchart TD
    COHORT[Frozen eligible real-event cohort] --> TRAIN[796 historical-learning events]
    COHORT --> TEST[341 shared-test events]
    TRAIN --> KNOW[Preserved report memory and retrieval]
    TEST --> REVIEW[Review current evidence for timing and leakage]
    REVIEW --> OBS[Approved observations shared by both arms]
    REF[Same engineering references and execution settings] --> NO[Without-history arm]
    REF --> YES[With-history arm]
    OBS --> NO
    OBS --> YES
    KNOW --> YES
    NO --> LEFT[Saved prediction]
    YES --> RIGHT[Saved prediction]
    LEFT --> LOCK[Lock both predictions]
    RIGHT --> LOCK
    LOCK --> EVAL[Separate evaluation]
    ANSWERS[Evaluator-only reference answers] --> EVAL
```

This diagram describes the prepared real-study design; the full real held-out study is not complete. The synthetic demonstration uses seven training reports and three test cases instead. The completed live walkthrough pair used an already exposed observation and is not a held-out evaluation result.

A valid comparison must define the same diagnosis target, observation timing and scoring meaning in both arms. An observation about one event aspect cannot fairly be scored against a reference answer about a different aspect. Results may improve, remain unchanged or worsen; failed execution is recorded separately from an incorrect scientific prediction.

## Final explanation and review

Astra's final output contains an overall summary, a diagnosis explanation, supporting observations/candidate reasoning, limitations and a prognosis section. It is actual model-written interpretation in live mode, not just the numerical display reformatted as prose.

The application binds evidence quotations and candidate IDs, retains authoritative availability, and appends numerical values directly from the calculation. Regression-tested language checks distinguish tested forms of negation and referential “one” from unsupported certainty and numerical claims. They are bounded checks, not a general proof of semantic correctness.

Fable reviews the explanation against current evidence, contradictions, missing information, numerical fidelity and forecast support. Acceptance requires all review checks to pass with no unresolved issues. A fixable issue allows one Astra revision and one Fable recheck. Rejection or provider failure saves an incomplete trace and stops; there is no unlimited loop or demo substitution.

A review accepted by another language model is still not an independent empirical validation. The original numerical result, writer draft, review and any revision remain distinguishable.

## Concurrency and stopping

The normal standalone/linked run reserves shared run capacity. A batch instead reserves that capacity for two or three independent worker jobs, each running its own sequential actor pipeline. Connection and pricing changes wait until the group settles.

A job never receives another job's output as evidence. One failure does not cancel the other jobs. Each job is saved once to normal History with its batch/job labels and its own result reference.

Stop requests are cooperative:

- Check before and after provider calls and before final processing.
- Preserve returned usage before honoring a stop requested during an in-flight call.
- Start no later stages after cancellation is observed.
- Make no provider call for a cancelled queued job.
- Preserve failed/cancelled records and distinguish them from completed answers.

The UI shows unknown total work before routing, then completed stages against the known plan. Additional review work extends that plan. Active progress is not a promise about time remaining. After a process restart, unfinished batch jobs become interrupted and are not automatically rerun.

## Persistence and boundaries

`server.py` is the local API and file-serving entry point. `v3/engine.py` runs the standalone/linked actor flow; `v3/cases.py` preserves linked stages; `v3/batches.py` schedules independent jobs. `v3/research.py` saves synthetic learning/evaluation, and `v3/real_research.py` manages private source preparation and explicit review/evaluation interfaces.

Private state belongs under ignored `runtime/`. API credentials remain in Keychain or the process environment; model identifiers and public provider-list metadata can be saved separately. Metadata-only settings reads do not retrieve keys. Explicit show/copy actions are separate from ordinary page loading.

Immutable run records and prediction locks support provenance. File layout and hashes do not alone stop a process running as the same user from opening a reference file. A real unseen-study claim still requires enforced predictor/evaluator isolation and exposure review.

## Current evidence and limits

Implemented checks and saved demonstrations establish the software path, arithmetic under declared assumptions, record retention and UI behavior. The real report cohort and library are prepared. The completed live with/without-history pair demonstrated execution and surfaced an observation/reference-target mismatch; it did not establish a correct real diagnosis or historical-learning benefit.

Still required for those claims: applicable real probability parameters, defined observation/forecast targets, reviewed held-out inputs, a completed frozen evaluation, and justified uncertainty/calibration. P1–P4 reports are drafts; the detailed P4 rubric and instructor interpretation still require confirmation. See [the README's remaining work](../README.md#verification-and-remaining-work).
