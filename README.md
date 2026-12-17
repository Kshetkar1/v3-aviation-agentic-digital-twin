# V3 Aviation Agentic Digital Twin

A local research workbench for following an aviation narrative through specialist analysis, candidate ranking, explicit Bayesian inference, and a reviewed plain-English answer. The interface shows what each stage received, what changed, and where a conclusion came from.

**A working pipeline is not proof of a correct aircraft diagnosis.** V3 distinguishes reported observations, possible explanations, model estimates, calculated probabilities, and unavailable results. Its numerical teaching examples are invented; real aircraft probabilities require an applicable, reviewed model and validation.

## Contents

- [Current state](#current-state)
- [Run locally](#run-locally)
- [Architecture at a glance](#architecture-at-a-glance)
- [The specialist perspectives](#the-specialist-perspectives)
- [Choose a workflow](#choose-a-workflow)
- [What the numerical models do](#what-the-numerical-models-do)
- [Compare learning with no history](#compare-learning-with-no-history)
- [Navigate the product](#navigate-the-product)
- [Progress, stopping and recovery](#progress-stopping-and-recovery)
- [Settings and provider connections](#settings-and-provider-connections)
- [History and cost estimates](#history-and-cost-estimates)
- [Data and repository boundaries](#data-and-repository-boundaries)
- [Verification and remaining work](#verification-and-remaining-work)
- [Code and documentation map](#code-and-documentation-map)
- [Device access](#device-access)

## Current state

| Area | What exists | What it establishes |
| --- | --- | --- |
| Live agent workflow | Fable/Astra routing, specialists, Astra synthesis and encoding/decoding, Jev ranking, Fable final review | The connected workflow can execute and preserve its trace; this does not establish diagnostic accuracy. |
| Numerical demonstration | Explicit discrete Bayesian example and a physical electrical-bench inverse/forecast model | Reproducible calculations under invented assumptions. |
| Historical learning demonstration | Seven complete synthetic reports, three held-out synthetic cases, two evidence stages, matched conditions | Source-backed knowledge updates and a measurable comparison inside the synthetic experiment. |
| Real-data preparation | Current P2 package: 1,364 learning events / 1,410 reports; 584 test events / 623 aircraft tasks. Primary analysis is 571 events / 610 tasks; 13 flagged events are separate. Older packages remain preserved. | Fixed membership and provenance. The full held-out comparison has not run. |
| Real study execution | Saved setup, cumulative learning, explicit forecast cutoffs, per-task model bindings, paired prediction locks and evaluation | Source and execution checks before live calls. Saving/preparing remains separate from running. |
| Reviewed development pilots | Staged diagnosis work plus a completed two-arm, event-bounded prognosis pilot with saved input, parameter, calculation and outcome receipts | Process checks on already exposed cases, not blind accuracy or calibration. |
| Live history comparison | A completed with/without-history walkthrough on an already exposed observation, with predictions saved before reference review | Both workflows executed. Neither identified the reference cause; the observation and reference targeted different event aspects, so this pair is not scored as diagnostic accuracy or evidence of a learning benefit. |
| Reporting | Saved-result P1–P4 and combined HTML/PDF drafts | Inspectable method/results drafts. Instructor acceptance and the detailed P4 rubric remain unresolved. |

Earlier unmodeled live pairs retain their unavailable numerical results; they are not rewritten. The later prognosis development pilot calculated a 45% event probability in both arms using the same experimental table. That is not evidence of calibration or a historical-learning advantage. See the [current completion record](docs/REAL_DATA_COMPLETION_PLAN.md) for dated counts and unresolved study work.

The [architecture guide](docs/ARCHITECTURE.md) explains the contracts behind these distinctions. The [documentation index](docs/INDEX.md) identifies current guides and dated checkpoints.

### Set up a real study

Open **Research → Real data**. Enter a study name, choose diagnosis or prognosis,
select the prepared dataset, and describe the question. Prognosis also requires
a forecast horizon. **Save study setup** preserves the question, fixed split,
and two comparison conditions. Reopen the saved setup without running models.

The catalog checks package metadata; it does not open current-case observations,
test answers, or detailed review records. Missing or changed datasets are shown
as unavailable. **Start study** checks the saved input, source, model, evaluation
and budget requirements. Unmet requirements stop execution with a reason; they
are not bypassed merely because the software is installed.

### Forecasts and shared learning

A forecast needs a separately reviewed earlier input and a protected later
outcome. Diagnosis reviews do not automatically qualify. Existing compatible
historical notebooks can be explicitly reused across studies without paying to
learn their completed reports again. A partial frozen notebook is labeled partial.

- [Forecast source reviews and execution](docs/STUDY_PROGNOSIS_API.md)
- [Shared historical-learning lineage](docs/LEARNING_REUSE_API.md)
- [Forecast wording versus probability scoring](docs/FORECAST_TEXT_SCORING.md)

### Try the prepared real case

In **Workspace → Load a reviewed real case**, choose the development case and
evidence stage. Choose either no historical learning or the saved historical
notes, then **Load observations**. This replaces the draft with exact admitted
source text; it does not start a model call. **Physical model calculation**
shows the source-backed conditional deceleration/stopping calculation locally.
**Trace this narrative** starts the live agent pipeline using the selected
history condition and saved provider connections. The numerical packet is
saved alongside that run, independently of the agent's outcome.

The built-in **Load staged invented demo** remains a synthetic demonstration.
The real-case picker is separate so those inputs cannot be mistaken for real
records. Source data and prepared learning versions remain private under
ignored `runtime/`; a code checkout alone does not contain them. See the
[sequential completion record](docs/REAL_DATA_COMPLETION_PLAN.md) for passed
gates and the unfinished scientific work.

## Run locally

The core application uses Python 3.9+ and the standard library. From the repository root:

```sh
python3 server.py --port 8763
```

Open <http://127.0.0.1:8763>. If that port is occupied, choose another with `--port`. The server binds to this computer's loopback interface.

For a first look, use the fixed **Demo**, or open **Research → Synthetic demonstration → Run synthetic experiment**. These paths use invented inputs and scripted actor responses, with no paid model calls. An edited arbitrary narrative requires **Live** mode; V3 does not silently substitute the demo.

For live work, open **Settings**, check the connection status and model IDs, then submit the intended narrative. Live calls send the narrative and supplied historical reports to the configured providers and may incur charges.

Optional dependencies:

- macOS Keychain editing requires the `keyring` macOS backend in the selected Python runtime. Existing connection reads can reuse the compatible reference runtime when present; its private files are not required repository fixtures.
- PDF export requires a compatible WeasyPrint/native-library setup. The tested isolated package versions are `weasyprint==70.0` and `pypdf==7.2.0`. See the setup notes in [the PDF renderer](v3/research_pdf.py). Its dependencies belong in ignored `runtime/report_dependencies/`, not in Git. HTML reports remain separate from PDF rendering failures.

## Architecture at a glance

```mermaid
flowchart TD
    N[Current narrative or staged observations] --> M[Case memory when using a linked case]
    M --> F[Fable coordinator]
    M --> A[Astra coordinator]
    F --> R[Union of both routing decisions]
    A --> R
    R --> S[Relevant specialists plus General every time]
    S --> Y[Astra synthesis with evidence-bound candidates]
    Y --> J[Jev evaluates every candidate]
    J --> ALL[Forward ALL candidates in ranked order]
    ALL --> PRE[Save the English answer before Bayesian inference]
    PRE --> E[Astra encodes observed evidence only]
    E --> B{Applicable numerical model available?}
    B -->|Yes| BN[Validated Bayesian calculation]
    B -->|No| U[Explicitly unavailable numerical result]
    BN --> D[Astra writes the structured diagnosis and prognosis]
    U --> D
    D --> V[Fable reviews evidence, contradictions and uncertainty]
    V -->|Accepted| O[Save reviewed English answer and actual numerical results]
    V -->|Fixable issues| REV[Astra revision: at most once]
    REV --> CHECK[Fable recheck]
    CHECK -->|Accepted| O
    V -->|Rejected or failed| STOP[Save incomplete result and stop]
    CHECK -->|Still not accepted| STOP
```

Both original coordinator decisions are retained. Jev estimates every synthesized proposition on a zero-to-one scale, including low- and zero-scored candidates. New runs forward **all** candidates, sorted by descending score and then candidate ID for exact ties. Ranking and forwarding do not confirm a statement. Older saved runs retain their original forwarding records.

Astra's encoder receives all ranked candidates as context, but only supported observations can become Bayesian evidence. Jev scores are never reused as priors or probability-table entries. The final writer/reviewer can improve an explanation; neither can alter the saved Bayesian calculation.

See [the detailed architecture](docs/ARCHITECTURE.md) for the execution, numerical and persistence layers.

## The specialist perspectives

There are nine specialist roles plus a general agent. The coordinators select relevant specialists; General always participates.

| Role | Perspective |
| --- | --- |
| Mechanical | Engines, fuel, lubrication and mechanical mechanisms |
| Electrical | Electrical generation and distribution |
| Avionics | Instruments, sensors, navigation and control interfaces |
| Weather | Weather and atmospheric conditions |
| Aerodynamics & Flight Dynamics | Lift, drag, motion and stability |
| Structures & Materials | Loads, damage and materials |
| Flight Operations & Human Factors | Operations and human factors |
| Airports & ATC | Airports, runways, airspace and air-traffic control |
| Maintenance & Airworthiness | Maintenance, inspection and airworthiness |
| General | The whole narrative without a specialist disciplinary lens |

Physics tools are a shared capability, not an additional roster slot. Common evidence rules keep observations, hypotheses and missing information separate. Several agents agreeing on the same observation does not create several independent observations.

## Choose a workflow

| Workflow | Use it for | Saved result |
| --- | --- | --- |
| Standalone narrative | One submitted narrative, with or without supplied complete historical reports | Stage trace, candidates, available inference, final explanation and cost receipt |
| Linked case | Additional evidence for the same case over time | Original state, successive stages, retained specialist state and decision comparisons |
| Research | The complete synthetic learning/update/evaluation demonstration | Frozen experiment, learning receipts, paired predictions, evaluation and reports |
| Multiple runs | Two or three independent standalone jobs, including a matched-history preset | Separate progress, outcomes and History entries for every job |

One submission is enough to compare a specialist's starting state with its assessment after the evidence. A second submission is needed only when there is genuinely new evidence to add. Independent cases do not inherit one another's posterior as verified knowledge.

In a linked case, every numerical update starts from the original declared prior and the unique evidence accumulated so far. It does **not** start from the previous posterior and apply the same observations again.

## What the numerical models do

V3 separates an agent's statement estimate from a numerical model's probability.

- The standalone invented example uses an explicit directed graph, priors and conditional probability tables to estimate a present explanatory category.
- The research bench models a voltage divider, capacitor discharge and indicator bias. Gaussian observation likelihoods update the distribution over healthy, supply-fault and indication-fault states.
- The bench forecast uses that updated distribution, a defined voltage threshold and a defined future horizon. Its decision calculation compares an explicit loss table.
- An admitted live discrete model must supply a valid graph, complete tables, provenance and a review declaration. A review declaration is not independent proof of calibration or physical validity.

The central inverse update is:

```text
posterior(state) ∝ original_prior(state) × likelihood(unique observations | state)
```

The product shows the actual model graph, node probabilities, evidence and arithmetic. Its highlighted scenario is a joint maximum under that model—not a path made by selecting the largest marginal at each node, and not a recommended or safest action.

**Diagnosis** concerns the current explanation. **Prognosis** requires an explicitly modeled future event and time horizon. A generic outcome node, high Jev score or current fault hypothesis does not supply a prognosis. Missing support is displayed as unavailable.

The expandable **Why could this happen?** tree is a separate set of proposed mechanisms. Its branches do not become numerical evidence or acquire invented probabilities just because they are drawn.

## Compare learning with no history

The intended real-data comparison uses a fixed 70/30 event-level split. Both arms see the same approved test observations and shared engineering references; only the history arm receives historical report knowledge.

```mermaid
flowchart LR
    DATA[Eligible events] --> TRAIN[70 percent historical-learning partition]
    DATA --> TEST[30 percent shared-test partition]
    TRAIN --> MEM[Source-backed specialist report memory]
    REF[Same engineering references and settings] --> A[Arm A: without history]
    REF --> B[Arm B: with history]
    MEM --> B
    TEST --> OBS[Approved current observations only]
    OBS --> A
    OBS --> B
    A --> PA[Save predictions]
    B --> PB[Save predictions]
    PA --> LOCK[Lock both predictions]
    PB --> LOCK
    LOCK --> EVAL[Evaluate against separate reference answers]
    ANSWER[Evaluator-only reference store] --> EVAL
```

**What is demonstrated:** the synthetic experiment learns source-backed notes and a Dirichlet-smoothed prior from seven complete invented reports, then evaluates three separate invented cases. It retains helpful, unchanged and worse results.

**What is prepared for real data:** the 796-event learning partition and 341-event shared-test partition, complete available historical narrative fields, source hashes, role recipients, retrieval, review tasks and a prediction-lock/evaluation interface. A reviewer must approve each test input for timing and answer leakage. Preparation does not mean that live specialists have learned every report or that the held-out comparison has been completed.

Historical report memory, updating a case with new evidence, and training foundation-model weights are different operations. This project does not claim model-weight training. See [real-source preparation](docs/REAL_RESEARCH.md).

## Navigate the product

Use the **three-dot menu beside History** to switch between Workspace and Multiple runs. Research, Settings and History stay directly accessible in the header.

- **Workspace:** submit a narrative or use a linked case; follow the main agent diagram and expand the explanation or numerical graph.
- **Multiple runs / Run side by side:** review two or three job inputs. The matched-history preset keeps the first two observations and modes aligned and supplies history only to the second arm.
- **Research:** open saved study setup, inspect readiness, follow five cumulative learning stages, and inspect the same-case comparison with both predictions locked before evaluation.
- **History:** reopen saved work without rerunning providers. Failed, stopped and interrupted work keeps its status.
- **Settings:** manage local connections, model choices and price assumptions.

DM Sans is bundled locally. Contextual help supports focus, hover and touch; the main workflow does not depend on hidden implementation details.

### Approved research workflow

Workspace is the single-narrative walkthrough. Research is the resumable multi-case study. Both preserve Fable and Astra routing, selected specialists plus General, all Jev candidate estimates, explicit Bayesian encoding, calculation, decoding, and final review.

The step inspector shows recorded inputs, findings, source receipts and a concise rationale. It does not claim to expose a model's private internal reasoning. The Bayesian Tree tab uses the saved model, with separate diagnosis/prognosis views, dark-green outlines for the highest-probability complete modeled assignment, zoom controls, Fit tree, panning and a full-screen view. It shows configured alternatives, not every physically possible aviation outcome; dependency arrows are not an accident timeline.

The study has two conditions with the same model configuration, research rules, tools and test observations. Only the history condition receives the assigned historical reports and their saved learning. Each test case starts fresh. Specialist notebooks and probability-table updates are separate records; a notebook update never silently becomes a numerical table update.

Source retrieval is mediated by a configured screening gateway. Missing policy, incomplete screening coverage, unreviewed observations or unadmitted numerical models stay blocked or explicitly unavailable. Merely saving configuration does not complete a scientific review. See [study service contracts](docs/STUDY_SERVICE_API.md), [replay contracts](docs/STUDY_RUNNER_API.md) and [model parameter contracts](docs/MODEL_PARAMETER_API.md).

Research includes collapsed model, execution-configuration and review panels. Saving definitions or preparing questions does not call providers. Requesting Jev estimates is a separate explicit paid action, checked against the shared budget and server-side source receipts. Imported source configurations and reviewed coding records retain immutable versions; readiness declarations remain bound to the saved study. These controls store a review that has actually happened, rather than perform or certify scientific review themselves.

Source configurations can optionally reference a private SQLite fingerprint store under `runtime/source_screening/full_corpus/`. It indexes all supplied normalized eight-token windows (and complete three-to-seven-token short fields), with field hashes and inventory counts; it does not store narrative text. This avoids the older per-record sampling cap and oversized JSON inventories. The store, source inventory and review are independently bound. Empty and shorter fields, paraphrases, translations, OCR differences and prior model knowledge remain explicit limitations. Building this store does not activate a policy or approve a study.

The provider budget is one shared local cap. The reservation is a conservative upper bound, separate from the token-cost estimate and provider invoice. An uncertain request is not retried automatically. Do not run independent copies with copied budget ledgers concurrently: they do not share a cross-machine spending lock.

## Progress, stopping and recovery

Before routing, the amount of work is unknown. After routing, the progress percentage uses completed stages against the actual plan, including General and final review. A required revision adds its stages. It is a step count, not a time estimate; only successful completion reaches 100%.

**Stop run** prevents later stages from starting. A provider request already in flight may return and be charged; its returned response and usage remain in the saved partial record. Confirmed failure or cancellation stops the animation. If the connection is interrupted, the UI checks server progress before allowing a duplicate submission.

Batches have separate job progress and stop buttons plus **Stop all**. At most three jobs execute concurrently. One job's failure does not replace another job's answer. A batch reserves shared run capacity, blocking other run groups and connection/pricing changes until it settles. Queued cancellation makes no provider call. A restarted process marks unfinished batch jobs interrupted and does not resubmit them.

**Retry same input** restores a draft for review; it does not start a paid request automatically.

## Settings and provider connections

The default roles map Astra to OpenAI, Fable to Anthropic, and Jev to its pinned model version. Inspect [model configuration](config/models.json) for the configured identifiers.

Credential precedence is: environment override, then a V3-specific macOS Keychain entry, then the existing shared Keychain connection. Existing secrets are not copied into the repository. Empty key fields preserve the current connection. Environment-controlled fields are read-only in Settings; Jev's model version is pinned.

Saved keys are masked by default. **Show saved key** and **Copy saved key** retrieve a key only after the user's explicit click. Revealed values expire and clear when leaving Settings. Replacement keys are written to Keychain; only model IDs are stored in `runtime/settings.json`.

Model dropdowns keep the configured choice visible. **Refresh provider model lists** explicitly fetches provider metadata; opening Settings uses cached/default choices. A provider-listed model is not necessarily compatible with every request parameter in this application. Saving a setting is not an inference test.

## History and cost estimates

Executed standalone attempts, linked-case stages and batch jobs have saved records. Malformed requests rejected before execution can return a validation error without a run record. Research experiments and advanced calculations also have their own saved histories. Opening them makes no provider call and does not overwrite the current draft.

Cost estimates use recorded token usage, exact decimal arithmetic and a dated local price catalog, including applicable cache categories. Missing usage, model rates or billing dimensions produce partial/unavailable estimates rather than a false zero. Failed calls with returned usage can still have a cost. Replaying a saved result creates no new provider charge.

These are token-charge estimates, not invoices or account balances. The **Calculate only** view uses saved receipts. See [pricing methods and sources](docs/PRICING.md).

## Data and repository boundaries

| Location | Purpose | Git boundary |
| --- | --- | --- |
| `v3/`, `web/`, `server.py` | Application source | Source code |
| `config/`, `fixtures/` | Explicit invented examples and model configuration | Synthetic fixtures only; no secrets |
| `tests/` | Offline regression and integration checks | Invented inputs and mocks |
| `runtime/runs/`, `runtime/cases/`, `runtime/batches/` | User submissions and execution history | Ignored private local data |
| `runtime/research/` | Saved experiments, calculations and reports | Ignored local output |
| `runtime/real_data/`, `runtime/real_research/` | Private source preparation, report memory and evaluation references | Ignored; never an implementation fixture |
| macOS Keychain | Provider credentials | Outside Git |

Real source archives, private narratives, answer keys, credentials and provider responses do not belong in the source repository. The real-data tools require separately supplied private source locations. They do not ship the dataset with the app. A local directory split alone does not enforce process-level isolation between predictors and evaluators.

## Verification and remaining work

Run the offline checks:

```sh
python3 -m unittest discover -s tests -v
```

The full suite includes PDF rendering, so the optional PDF dependencies must be installed for those tests. Focused core checks can run without a live connection:

```sh
python3 -m unittest tests.test_engine tests.test_batches tests.test_settings -v
```

Checks cover evidence binding, all-candidate forwarding, exact Bayesian arithmetic, original-prior updates, bounded final review, false-confidence wording, persistence, cost accounting, cancellation, batch isolation and API boundaries. The language checks have regression-tested scope; they do not eliminate hallucinations or replace evidence review.

Remaining research gates:

- Define and review the real diagnosis target, observation process and forecast horizon before choosing inputs or scoring answers.
- Admit an applicable real numerical model and justify its parameters, uncertainty and calibration.
- Complete input reviews and run the frozen shared-test comparison without reference leakage.
- Report helpful, unchanged, worse and failed results with appropriate metrics and limitations.
- Confirm the instructor's intended learning/update interpretation and the detailed P4 rubric; review drafts before submission.

See the [implementation checkpoint](docs/RESEARCH_IMPLEMENTATION.md) for dated test/browser observations. Older checkpoint sections describe earlier states; this README and [architecture guide](docs/ARCHITECTURE.md) describe the current design.

## Code and documentation map

| Start here | What it contains |
| --- | --- |
| [Documentation index](docs/INDEX.md) | Reading paths and dated records |
| [Architecture guide](docs/ARCHITECTURE.md) | Stage contracts, graphs, updates and failure behavior |
| [Real-source preparation](docs/REAL_RESEARCH.md) | Event split, historical memory and review/evaluation gates |
| [Sequential completion record](docs/REAL_DATA_COMPLETION_PLAN.md) | Real development pilot, verified gates and unresolved scientific dependencies |
| [Research implementation](docs/RESEARCH_IMPLEMENTATION.md) | Implemented method and dated verification checkpoints |
| [Pricing](docs/PRICING.md) | Rates, receipt arithmetic and limitations |
| [Engine](v3/engine.py) / [final review](v3/final_review.py) | Live/scripted actor pipeline and bounded review |
| [Bayesian engine](v3/bayes.py) / [physical model](v3/research_model.py) | Numerical calculations |
| [Real stage loader](v3/real_pilot.py) / [rollout adapter](v3/pilot_rollout.py) | Source-exact real observations and bounded kinematic calculations |
| [Historical learning](v3/real_learning.py) / [pilot context](v3/pilot_context.py) | Versioned source-backed specialist notes and verified reuse |
| [Research store](v3/research.py) / [real-source store](v3/real_research.py) | Saved learning, paired evaluation and source preparation |
| [Cases](v3/cases.py) / [batches](v3/batches.py) / [progress](v3/progress.py) | State, concurrency and stopping |
| [Providers](v3/providers.py) / [settings](v3/settings.py) / [costs](v3/costs.py) | Connections, configuration and receipt estimates |
| [Web interface](web/index.html) / [server](server.py) | Product entry points and local API |
| [Working conventions](AGENTS.md) | Rules for future implementation |

## Device access

Responsive browser checks at 375 px and 390 px verified that Workspace, Multiple runs, Research, Settings and History fit the page width. Phone layouts use stacked cards, 44 px navigation targets and 16 px form text; expandable details keep progress and stop controls reachable.

This application is currently a local loopback workbench. A private GitHub repository provides source access; it does not host the running application, synchronize private runtime data, or establish phone access. Hosted authentication, deployment and physical-phone validation are not claimed here.
