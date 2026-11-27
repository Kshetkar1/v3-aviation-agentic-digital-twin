# Research implementation and review checklist

This checkpoint supersedes the implementation gaps in the earlier November 26 audit **for the synthetic electrical-bench demonstration only**. The earlier audit remains a record of the requirements and the state before this increment. It is not a claim of instructor acceptance or aircraft validation.

## What is implemented

- [x] Preserve the nine specialist perspectives plus general, two coordinator decisions, Astra synthesis/encoding/decoding, all Jev estimates, and the original narrative workflow.
- [x] Add a numbered Research workspace with model/evidence, specialist learning, matched comparison, new evidence, and evaluation/report steps.
- [x] Define a physical bench model: source/load voltage divider, capacitor discharge, indicator bias, explicit units and uncertainty, three possible conditions, and a declared forecast horizon.
- [x] Solve the inverse problem by enumerating the three conditions and normalizing Gaussian likelihood weights. Preserve the full calculation, original prior, evidence, posterior, and model identity.
- [x] Process seven complete synthetic annotated historical reports before any evaluation query. Preserve complete source text, hashes, recipients, knowledge versions, unchanged roles, and the notes/counts that changed.
- [x] Give both conditions the same engineering references. Only the history condition receives the seven historical reports and resulting learned prior/knowledge.
- [x] Run three held-out synthetic cases in both conditions at two evidence stages. Save predictions before the separate reference-based evaluator runs.
- [x] Keep historical learning separate from updates within one case. Recompute each stage from the original arm prior and unique accumulated observations.
- [x] Compare English answers, numerical diagnoses, forecasts, decisions, Brier/log scores, and helped/unchanged/worse results. Treat the three cases—not their repeated stages—as independent evaluation units.
- [x] Draw the actual numerical dependencies as connected ovals, retaining alternatives and highlighting the joint scenario. Keep the deeper proposed explanation tree separate from the calculated model.
- [x] Reuse saved learning for a new synthetic case and save its predictions separately. Without a reference answer, accuracy remains unavailable.
- [x] Save experiments, new-case predictions, advanced calculations, and failed attempts in ignored runtime storage. Read-only reopening never reruns providers.
- [x] Generate P1, P2, P3, P4 and combined HTML/PDF drafts from saved records, including model equations, figures, evidence sources, calculations, results and limitations.
- [x] Admit an explicitly supplied reviewed discrete Bayesian model for the standalone live workflow; validate the DAG, tables and declared provenance before execution. Never use invented fixture parameters as a fallback.

## What “learning” means here

The historical learner is deterministic and inspectable. It consumes complete annotated reports, retains source-backed notes for relevant specialists, and updates a categorical prevalence prior with a Dirichlet count calculation. It does not train foundation-model weights. Research actor responses and Jev scores are explicitly scripted; this experiment does not measure whether a live language model learns to reason better from reports. Live provider integration remains a separate existing workflow.

The inverse update estimates the condition selecting the physical forward model. Component values, indicator biases and noise assumptions are fixed inputs, not fitted continuous parameters. The later forecast and decision use the updated condition distribution.

## Remaining scientific and course gates

- [ ] Confirm with the instructors that this discrete inverse unknown and demonstrated learning mechanism fit the intended assignment. The software documents its interpretation rather than attributing an unspecified algorithm to either professor.
- [ ] Verify the detailed P4 handout. The current draft follows the known syllabus decision requirement; its exact rubric/page limit remains unverified.
- [ ] Replace synthetic assumptions with reviewed applicable data and model parameters before making aircraft claims. A supplied review declaration is not software proof of calibration or physical validity.
- [ ] Run and evaluate a suitably sized, frozen real-data comparison if the research claim is that historical reports improve aviation performance. Three authored test cases establish internal consistency only.
- [ ] If live specialist learning is the research target, connect and test source-backed learning with live actors separately, record prompts/model identities, and retain comparable controls. The scripted experiment is not evidence for that claim.
- [ ] Review the generated reports and identifying/course information before submission. No report is submitted automatically.

## Reproduce and inspect

Run `python3 server.py --port 8763`, open the local workbench, choose **Research**, then **Run synthetic experiment**. The experiment uses no provider calls. Follow steps 1–5; **History** reopens saved experiments. Existing **Standalone narrative** and **Linked case** workflows remain accessible through **Back to workspace**.

Run offline verification with `python3 -m unittest discover -s tests -v`. PDF export uses `v3/research_pdf.py` and its isolated dependencies; renderer failures are reported rather than replaced with a false PDF.

All private input and execution artifacts stay under ignored `runtime/`; credentials remain in the existing Keychain. No earlier project case narratives or private answers were imported as fixtures.

## Verified local checkpoint — November 26

- Full offline suite: **118 tests passed**. JavaScript syntax checks passed.
- Browser verification: created and reopened a complete experiment; inspected specialist learning and both evidence stages; checked the responsive oval network, near-zero/near-one probability labels and full arithmetic; reused saved learning for a new case; saved and reopened an advanced calculation through History; downloaded the P3 PDF. No browser errors were reported during the final check.
- Final saved demonstration: `runtime/research/bdbc1e71a3af4540aa3572952e35240b/`. This is an invented bench experiment, not a live provider run.
- Export bundle: `exports/` inside that record contains five HTML reports, five PDFs, nine standalone SVG figures, source/file hashes and PDF layout checks. P1 is 5 pages, P2 is 4, P3 is 5, P4 is 5, and the combined report is 12. P1–P3 meet the verified length ranges. P4's detailed rubric remains unverified.
- Independent integration review found no blocking evidence-leakage, silent-fixture or arithmetic issue. Its two follow-ups—saving advanced calculations and correcting live-specialist limitation wording—were completed.
- No paid provider calls, credential changes, commits, pushes or report submissions were made in this implementation increment.

## Later local UI and connection increment

The real-data walkthrough subsequently completed one live no-history run from a single factual observation, without supplying the cause or final summary. It is an exposed demonstration case, not held-out evidence. Metadata-only preparation separately saved the corrected 1,137-event cohort as 796 learning and 341 shared-test events; the walkthrough is assigned to learning. No real training or test-cohort evaluation is claimed.

The main architecture now shows explicit Diagnosis and Prognosis outputs after decoding. The saved landing walkthrough has tentative statement assessments and no computed prognosis. No extra final reviewer call has been added; Astra is still the decoder. A suggested Fable review would be a separate future change.

Settings now supports existing connection status, V3-specific Keychain replacements, explicit user-triggered show/copy, and persisted Astra/Fable model dropdowns. Provider list refresh was exercised in the browser; it is metadata access, not an inference compatibility test. Real credentials were not displayed, copied or changed during verification.

The cost calculator reads saved token receipts and dated model prices, including cache categories. It retains incomplete cost states, includes recorded failed requests, and treats replay as zero *new* provider calls. These estimates are not billing receipts. The browser displayed $0.262090504 for the real walkthrough under the recorded price assumptions. See `docs/PRICING.md` for the formulas and primary sources.

The expanded offline suite passed **161 tests**. Browser checks verified the final-result cards, model-list refresh, calculate-only behavior, and per-run/linked-case History costs. No browser errors were observed. The progress indicator and any added final Fable review remain outstanding; neither is claimed implemented here.

## Subsequent progress, final-review and recovery increment

This checkpoint supersedes the outstanding interface/review items above. Astra writes the structured final explanation; Fable reviews it against the saved evidence and unchanged numerical result. At most one Astra correction and one Fable recheck are allowed. Rejected or incomplete output is not substituted with a demo.

Run progress now highlights recorded architecture stages and shows the completed-step percentage after routing establishes the plan. Extra review steps extend that plan. A prominent Stop run control prevents later stages while preserving returned provider usage and saved partial records. Confirmed errors and stops end the animation automatically; uncertain network interruptions retain a pending state and block duplicate submissions until server acknowledgement. Retry restores inputs only.

Browser checks used an isolated synthetic provider harness: observed active architecture markers and 40% progress, successful 15-of-15 completion, user stop during an active stage, and automatic terminal display of a deliberately simulated failure. These checks made no paid requests and did not alter the real research cohort.

The latest real preflight walkthrough stopped at final decoding because the validator demanded an explicit unavailable sentence in the summary despite the structured status already being unavailable. The fix adds the authoritative unavailable statement after validating status and prohibiting invented numeric claims, before Fable review. Regression checks pass; that fix has not been retested with another paid request. Both failed live attempts remain saved. This does not supply a missing reviewed real-data probability model or complete the held-out evaluation.

Full offline verification at this checkpoint: **203 tests passed**, including the connection-interruption regression that keeps submissions blocked until a terminal server status is confirmed.

## All-candidate handoff and contextual help

The user subsequently replaced the top-two handoff with forwarding every generated candidate in Jev's ranked order. Both standalone and research workflows now record `candidate_handoff` counts and IDs. Low and zero estimates remain in the handoff; ties use candidate IDs. The legacy `selected` field contains all rankings on new runs. Previous saved records are read without migration. Only reported observations enter Bayesian evidence; adding candidate explanations does not add independent observations or turn Jev estimates into priors.

The main diagram displays every returned estimate and the ranked/forwarded counts. Compact contextual help covers the main controls, model stages, outcomes, costs and research workflow; it supports focus, hover, tap and Escape without replacing essential visible guidance.

Further decoder regressions cover negative confirmation wording and pronoun uses of “one”; tested affirmative certainty and numerical claims still fail validation. Saved failed drafts were checked read-only and their original files were unchanged. This validation does not constitute Fable acceptance or a successful rerun.

Verification: **220 offline tests passed**. A new browser-run invented demonstration saved all three candidates, displayed **3 ranked / 3 forwarded**, completed all stages, and retained the observed-evidence-only calculation. Saved demonstration: `runtime/runs/df910a44-f86c-4078-9cef-7b9975ebddfb.json`. No paid model calls were made for this increment. This demonstration's diagnosis uses invented parameters; prognosis remains unavailable because it has no future-event model and horizon.

## Live history comparison and parallel execution

Two additional authorized live walkthrough runs completed on the same previously exposed preflight-puddle observation. Without history forwarded 8 of 8 candidates; with one complete separate training report forwarded 6 of 6. Both final explanations were accepted by Fable, and both correctly retained unavailable numerical Bayesian results and prognosis. Prediction hashes were locked before the current case's cause field was opened. The review and source receipts are saved under `runtime/real_walkthrough/comparisons/3db796ba05be4a8c8d1c888d7b100f0d/`.

The final reference check found no recorded-accident-cause match in either candidate set. The current observation concerns an unexplained fluid puddle; the recorded accident cause concerns personnel clearance and procedure during a later ground engine run. The comparison is therefore not scored as diagnostic accuracy and does not establish a history benefit. Estimated charges from saved usage were $0.270441852 without history and $0.407427914 with history, not provider invoices. The full historical fields were retained with only browser newline normalization.

The new side-by-side workspace schedules two or three independent jobs with separate progress, cancellation, results and History records. Its matched-history preset shares only current observations/mode, never cross-feeds predictions or reference answers. Shared capacity locks connection and pricing changes during execution; queued cancellation, isolated failure, and process interruption are tested. Unfinished jobs never automatically resume. Browser verification exercised two invented jobs concurrently and checked separate completion/results; this made no additional paid calls. The two real walkthrough arms above were run sequentially before the new batch interface was loaded.

Full offline suite at this increment: **230 tests passed**. The frozen real held-out evaluation, reviewed aircraft probability models, and the remaining scientific/course gates above are still outstanding.

## Publication and mobile checkpoint

The header now includes Workspace and Multiple runs alongside Research, Settings and History. Side-by-side setup uses collapsible cards and an explicit Add run control; adding or removing a draft never starts a provider request. Browser geometry checks at 375 px and 390 px confirmed page-width fit, including the corrected Settings heading, 44 px navigation buttons and 16 px form text. These are responsive browser checks, not physical-device validation.

Before the initial private source publication, the full offline suite passed **236 tests**. Runtime data, credentials, generated media/model files and the local private-source audit are excluded from the source repository. The indexed README and architecture guide describe both implemented behavior and the remaining research gates.

The subsequent header simplification moves Workspace and Multiple runs into the three-dot menu beside History and removes the duplicate hero shortcut. Browser checks verified both destinations, keyboard activation and dismissal, and a 44 px menu trigger with the dropdown contained within a 375 px viewport. All **237 offline tests passed**. Vercel hosting was explicitly cancelled before any hosting files, secrets or deployment were changed.
