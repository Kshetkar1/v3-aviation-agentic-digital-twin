/* Complete training reports and cumulative specialist notes; no test inputs are read. */
"use strict";
(() => {
  const $ = id => document.getElementById(id);
  if (!$("study-learning")) return;
  const S = {study: null, record: null, planId: null, plans: [], busy: false, active: false,
    uncertain: false, stopping: false, serial: 0, timer: null, noteVersion: null, shownReports: 10, datasets: [], replayPackage: null, pair:null};
  const node = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = String(text); if (cls) n.className = cls; return n; };
  const count = value => Number.isInteger(value) && value >= 0 ? value.toLocaleString() : "Not recorded";
  const human = value => String(value || "Not recorded").replaceAll("_", " ");
  const root = () => `/api/studies/${encodeURIComponent(S.study.study_id)}/learning`;
  const planPath = () => `${root()}/${encodeURIComponent(S.planId)}`;
  const message = text => { $("study-learning-status").textContent = text; };
  function fail(text = "") { $("study-learning-error").textContent = text; $("study-learning-error").hidden = !text; }
  function notify() { window.StudySetupUI?.refreshControls?.(); }
  function controls() {
    const executionLocked = window.StudyExecutionUI?.isActive?.() === true;
    const locked = S.busy || S.active || S.uncertain || executionLocked;
    $("study-learning-prepare").disabled = !S.study || locked || !!S.planId;
    $("study-learning-refresh").disabled = S.busy;
    $("study-learning-select").disabled = locked;
    $("study-learning-open").disabled = locked || !$("study-learning-select").value;
    $("study-learning-count").disabled = locked;
    $("study-learning-consent").disabled = locked;
    const unconfirmed = Number.isInteger(S.record?.progress?.unconfirmed_calls) && S.record.progress.unconfirmed_calls > 0;
    $("study-learning-retry-warning").hidden = !unconfirmed;
    $("study-learning-retry").disabled = locked || !unconfirmed;
    const status = S.record?.progress?.status;
    const batch = Number($("study-learning-count").value);
    const validBatch = Number.isInteger(batch) && batch >= 1 && batch <= 20;
    const resumable = ["failed", "cancelled", "interrupted"].includes(status);
    $("study-replay-package").disabled = locked;
    $("study-replay-refresh").disabled = S.busy;
    $("study-replay-refresh").textContent = S.planId ? "Refresh status" : "Refresh dataset";
    $("study-replay-start").disabled = locked || !S.replayPackage || status === "learning_complete" || unconfirmed && !$("study-learning-retry").checked;
    $("study-replay-start").textContent = status === "learning_complete" ? "Historical learning complete" : resumable ? "Resume historical learning" : "Start historical learning";
    $("study-learning-run").textContent = resumable ? "Resume learning next batch" : "Learn next batch";
    $("study-learning-run").disabled = locked || !S.record || !validBatch || !$("study-learning-consent").checked || unconfirmed && !$("study-learning-retry").checked
      || !["ready", "completed_batch", "failed", "cancelled", "interrupted"].includes(status);
    $("study-learning-stop").hidden = !S.active;
    $("study-learning-stop").disabled = S.stopping;
    $("study-learning-stop").textContent = S.stopping ? "Stopping…" : "Stop learning";
    notify();
  }
  async function request(path, options = {}) {
    const response = await fetch(path, {...options, headers: {"Content-Type": "application/json"}});
    let result;
    try { result = await response.json(); } catch (_) { throw Error("The learning response could not be read. Refresh its status before trying again."); }
    if (!response.ok || result.error) { const error = Error(result.error || "The learning request failed."); error.confirmed = result.save_status !== "unconfirmed" && result.execution_status !== "unconfirmed"; throw error; }
    return result;
  }
  async function relatedViews() {
    if(!S.study)return;
    const id=S.study.study_id,serial=S.serial;
    const results=await Promise.allSettled([request(`/api/studies/${encodeURIComponent(id)}/readiness`),request(`/api/studies/${encodeURIComponent(id)}/runs`)]);
    if(serial!==S.serial)return;
    const ready=results[0];$("study-readiness-details").replaceChildren();
    if(ready.status==="fulfilled"){
      $("study-readiness-summary").textContent=ready.value.final_test_ready===true?"Recorded readiness gates passed. Starting the final paid study remains a separate action.":"Historical learning can be inspected here. The final paired test is not ready yet.";
      for(const gate of ready.value.gates||[])$("study-readiness-details").append(node("p",`${gate.ready===true?"Ready":"Not ready"}: ${gate.id} — ${gate.reason||"No reason recorded"}`,"field-help"));
      for(const limit of ready.value.limitations||[])$("study-readiness-details").append(node("p",limit,"field-help"));
    }else $("study-readiness-summary").textContent="Study readiness could not be read. No final test has been started.";
    const picker=$("study-pair-select");picker.replaceChildren();const blank=node("option","Choose a saved comparison");blank.value="";picker.append(blank);
    if(results[1].status==="fulfilled")for(const item of results[1].value.runs||[]){const option=node("option",`${item.case_id||"Saved case"} · ${item.task_type||"task unrecorded"} · ${item.locked?"Predictions locked":"Incomplete"}`);option.value=item.pair_id;picker.append(option);}
    $("study-pair-open").disabled=true;
    if(S.planId){try{const result=await request(`${planPath()}/versions`);if(serial!==S.serial)return;const versions=$("study-version-select");versions.replaceChildren();const empty=node("option","Choose a checkpoint");empty.value="";versions.append(empty);for(const item of result.versions||[]){const option=node("option",`${count(item.completed_reports)} reports processed`);option.value=item.version_id;versions.append(option);}$("study-version-open").disabled=true;}catch(_){$("study-version-details").textContent="Saved checkpoint list is unavailable.";}}
  }
  function showPair() {
    if(!S.pair)return;
    $("study-return-learning").hidden=false;
    const record=S.pair,arm=$("study-pair-condition").value,prediction=record.predictions?.[arm]?.prediction,run=prediction?.raw_output;
    window.TraceInspector?.updateStudy({run:run&&typeof run==="object"?run:null,progress:{},evaluation:record.predictions_locked===true?record.evaluation:null,predictions_locked:record.predictions_locked});
    $("study-pair-status").textContent=`${arm==="with_history"?"With":"Without"} assigned history · ${record.predictions_locked===true?"Both predictions verified and locked":"Predictions are not locked"}. ${run?"Original saved engine trace shown.":"No original engine trace was saved for this record."}`;
    const scores=$("study-pair-scores");scores.replaceChildren();
    if(prediction?.text)scores.append(node("p",prediction.text,"study-saved-answer"));
    if(record.predictions_locked===true&&record.evaluation){const details=node("details","Saved score and reference","research-details");details.replaceChildren(node("summary","Saved score and reference"));details.append(node("pre",JSON.stringify(record.evaluation,null,2),"trace-receipt"));scores.append(details);}
    else scores.append(node("p","No evaluated reference is displayed. Predictions must be locked before reference comparison.","field-help"));
  }
  async function openPair() {
    const id=$("study-pair-select").value;if(!id||!S.study)return;const serial=S.serial;$("study-pair-open").disabled=true;
    try{const result=await request(`/api/studies/${encodeURIComponent(S.study.study_id)}/runs/${encodeURIComponent(id)}`);if(serial!==S.serial)return;S.pair=result;showPair();}
    catch(error){if(serial===S.serial){S.pair=null;$("study-return-learning").hidden=true;window.TraceInspector?.updateStudy(S.record||{});$("study-pair-status").textContent=error.message;}}
    finally{$("study-pair-open").disabled=!$("study-pair-select").value;}
  }
  function appendStageReceipts(host, versionId) {
    const receipts = (S.record?.stage_checkpoints || []).filter(receipt => receipt.plan_id === S.planId
      && receipt.knowledge_version_id === versionId && Number.isInteger(receipt.stage?.stage)
      && receipt.stage.stage > 0 && Number.isInteger(receipt.stage?.cumulative_reports)
      && receipt.stage.cumulative_reports > 0);
    if (!receipts.length) {
      host.append(node("p", "No stage-completion receipt is saved for this notebook. A report checkpoint alone does not mark a whole stage finished.", "field-help"));
      return;
    }
    for (const receipt of receipts) {
      const box = node("div", null, "research-details");
      box.append(node("h4", `Saved stage ${receipt.stage.stage} checkpoint · ${count(receipt.stage.cumulative_reports)} reports processed`));
      box.append(node("p", receipt.execution_plan_id ? `Execution-specific receipt: ${receipt.execution_plan_id}` : "Standalone notebook receipt; no study execution is attached."));
      const parameter = receipt.parameter_version;
      if (receipt.parameter_status === "saved_version_referenced" && typeof parameter?.snapshot_sha256 === "string" && /^[a-f0-9]{64}$/.test(parameter.snapshot_sha256)) {
        box.append(node("p", `Saved numerical table: ${parameter.snapshot_sha256}`));
        if (parameter.model_contract_sha256) box.append(node("p", `Model definition: ${parameter.model_contract_sha256}`));
        box.append(node("p", "This is a saved table reference, not a new approval or calibration result.", "field-help"));
      } else box.append(node("p", "No numerical table available for this stage receipt.", "field-help"));
      host.append(box);
    }
  }
  async function openVersion() {
    const id=$("study-version-select").value;if(!id||!S.planId)return;const serial=S.serial;$("study-version-open").disabled=true;
    try{const result=await request(`${planPath()}/versions/${encodeURIComponent(id)}`);if(serial!==S.serial)return;const host=$("study-version-details");host.replaceChildren(node("p","Saved checkpoint opened read-only. This does not replace the current learning position.","field-help"));const details=node("details",null,"research-details");details.append(node("summary","Source-backed notebook snapshot"),node("pre",JSON.stringify(result,null,2),"trace-receipt"));host.append(details);appendStageReceipts(host,result.version_id);}
    catch(error){if(serial===S.serial)$("study-version-details").textContent=error.message;}
    finally{$("study-version-open").disabled=!$("study-version-select").value;}
  }
  function listPlans(plans) {
    S.plans = Array.isArray(plans) ? plans : [];
    const picker = $("study-learning-select"); picker.replaceChildren(); const empty = node("option", "Choose a saved learning plan"); empty.value = ""; picker.append(empty);
    for (const p of S.plans) {
      if (typeof p.plan_id !== "string") continue;
      const done=p.progress?.completed_reports,total=p.progress?.total_reports??p.report_count;
      const valid=Number.isInteger(done)&&Number.isInteger(total)&&done>=0&&total>=done;
      const status=p.progress?.status||p.status;
      const progress=valid?`${count(done)} of ${count(total)} reports completed`:`${count(p.report_count)} reports planned · completed count not recorded`;
      const option = node("option", `${progress} · ${status==="completed_batch"?"Batch finished":human(status)}`); option.value = p.plan_id; picker.append(option);
    }
    picker.value = S.plans.some(p => p.plan_id === S.planId) ? S.planId : "";
  }
  function renderReports() {
    const target = $("study-learning-reports"); target.replaceChildren(); const reports = S.record?.plan?.reports || [];
    const table = node("table", null, "research-table"), head = node("thead"), row = node("tr"), body = node("tbody");
    for (const label of ["Report date", "Source event", "Specialists"]) row.append(node("th", label)); head.append(row);
    for (const report of reports.slice(0, S.shownReports)) {
      const tr = node("tr"); tr.append(node("td", report.event_date || "Not recorded"), node("td", report.source?.ev_id || report.report_id), node("td", (report.recipients || []).map(human).join(", "))); body.append(tr);
    }
    table.append(head, body); const scroll = node("div", null, "research-table-scroll"); scroll.append(table); target.append(scroll);
    if (reports.length > S.shownReports) {
      const more = node("button", `Show ${Math.min(20, reports.length - S.shownReports)} more reports`, "text-button"); more.type = "button";
      more.addEventListener("click", () => { S.shownReports += 20; renderReports(); }); target.append(more);
    }
  }
  function renderKnowledge() {
    const target = $("study-learning-notes"), knowledge = S.record?.knowledge;
    if (knowledge?.version_id && knowledge.version_id === S.noteVersion) return;
    S.noteVersion = knowledge?.version_id || null; target.replaceChildren();
    if(knowledge?.version_id)relatedViews();
    if (!knowledge) { target.append(node("p", "No specialist learning checkpoint has been saved for this plan yet.", "field-help")); return; }
    for (const [role, state] of Object.entries(knowledge.role_states || {})) {
      const details = node("details", null, "research-learning-role");
      details.append(node("summary", `${human(role)} · ${count(state.before?.note_count)} → ${count(state.after?.note_count)} saved lessons`));
      details.append(node("p", human(state.status), "field-help"));
      for (const note of state.after?.notes || []) {
        const article = node("article", null, "study-learning-note"); article.append(node("p", note.text));
        article.append(node("p", `Historical source: ${note.report_id || "Not recorded"}`, "study-identity"));
        const source = node("details", null, "research-details"); source.append(node("summary", "Supporting historical quote"), node("blockquote", note.quote)); article.append(source); details.append(article);
      }
      if (!(state.after?.notes || []).length) details.append(node("p", "No supported lessons recorded for this specialist.", "field-help"));
      for (const limit of state.limitations || []) details.append(node("p", limit, "field-help")); target.append(details);
    }
  }
  function applyRecord(record) {
    if (!record?.plan || record.plan.study_id !== S.study?.study_id || typeof record.plan.plan_id !== "string" || !record.progress) throw Error("The learning status does not match this study.");
    if (S.planId && record.plan.plan_id !== S.planId) throw Error("The learning status belongs to another plan.");
    const changed = !S.record || S.planId !== record.plan.plan_id; S.planId = record.plan.plan_id; S.record = record;
    const progress = record.progress, status = progress.status;
    if(!S.pair)window.TraceInspector?.updateStudy(record);
    S.active = record.execution?.active === true || ["running", "stopping"].includes(status); S.uncertain = false; if (!S.active) S.stopping = false;
    $("study-learning-plan").hidden = false;
    $("study-learning-plan-summary").textContent = `${count(record.plan.report_count)} complete training reports. Planned order and source identities are saved.`;
    const identity = record.plan.model_identity || {};
    $("study-learning-model").textContent = `Learning model: ${identity.model_id || "Not recorded"}. Only the history team receives these reports and lessons.`;
    const transport=record.request_transport;
    if($("study-learning-transport"))$("study-learning-transport").textContent=transport?.selected===true
      ? `Compact experimental requests selected after ${count(transport.start_completed_reports)} completed reports. Earlier results are unchanged. ${transport.latest_attempt_admission_sha256===transport.admission_sha256?"The latest attempt was configured for this setting. This does not confirm that a request was sent or accepted.":"The latest attempt was not configured for this setting."} This is not an accuracy validation.`
      : "Original learning request format. No compact experimental setting is selected.";
    const done = progress.completed_reports, total = progress.total_reports;
    const valid = Number.isInteger(done) && Number.isInteger(total) && total > 0 && done >= 0 && done <= total;
    const percent = valid ? `${(done / total * 100).toFixed(1).replace(/\.0$/, "")}%` : "Percentage unavailable";
    $("study-learning-progress-label").textContent = `${count(done)} of ${count(total)} reports processed · ${percent} · ${human(status)}`;
    $("study-learning-calls").textContent = `Provider calls in this batch: ${count(progress.provider_calls)}. Across this plan: ${count(progress.total_provider_calls)}. Charges depend on recorded provider usage.`;
    $("study-learning-meter").hidden = !valid;
    if (valid) { $("study-learning-meter").max = total; $("study-learning-meter").value = done; }
    $("study-learning-current").textContent = S.active
      ? `Current report: ${progress.current_report_id || "Preparing"}${progress.current_role ? ` · ${human(progress.current_role)}` : ""}`
      : progress.reason || (status === "learning_complete" ? "All planned reports were processed. Predictive accuracy has not been tested." : "Learning starts only when you choose the next batch.");
    if (changed) { S.shownReports = 10; renderReports(); relatedViews(); } renderKnowledge(); controls();
    const limits = $("study-learning-limits"); limits.replaceChildren();
    for (const item of record.plan.limitations || []) limits.append(node("p", item, "field-help"));
  }
  function schedule() {
    clearTimeout(S.timer); if (!S.active) return;
    const serial = S.serial; S.timer = setTimeout(() => { if (serial === S.serial) refreshStatus(true); }, 1500);
  }
  async function refreshStatus(poll = false) {
    if (!S.study || !S.planId || S.busy) return;
    const serial = S.serial; if (!poll) { S.busy = true; controls(); fail(); }
    try {
      const record = await request(planPath()); if (serial !== S.serial) return;
      if (S.uncertain && S.stopping) S.stopping = false;
      applyRecord(record); message(S.active ? "Learning is running. Completed reports are saved as checkpoints." : "Saved learning status loaded. No additional learning call was started.");
    } catch (error) { if (serial !== S.serial) return; S.uncertain = true; fail(error.message); message("Status is uncertain. Refresh before starting any more work."); }
    finally { if (serial === S.serial) { S.busy = false; controls(); schedule(); } }
  }
  async function refreshPlans() {
    if (!S.study || S.busy) return;
    if (S.planId) return refreshStatus();
    const serial = S.serial; S.busy = true; controls(); fail();
    try { const result = await request(`${root()}/plans`); if (serial !== S.serial) return; listPlans(result.plans); S.uncertain = false; message("Saved plans loaded. Preparing a plan does not call a model."); }
    catch (error) { if (serial === S.serial) { fail(error.message); message("Saved learning plans could not be read. Refresh to try again."); } }
    finally { if (serial === S.serial) { S.busy = false; controls(); } }
  }
  async function prepare() {
    if (!S.study || S.busy || S.active || S.uncertain || S.planId) return;
    S.busy = true; controls(); fail(); message("Preparing source identities from the historical learning partition…"); const serial = S.serial;
    try { const result = await request(`${root()}/plans`, {method: "POST", body: "{}"}); if (serial !== S.serial) return; applyRecord(result); message("Learning plan prepared. No model calls have been made. Review the real reports before starting a batch."); }
    catch (error) { if (serial === S.serial) { S.uncertain = !error.confirmed; fail(error.message); message(S.uncertain ? "Plan creation could not be confirmed. Refresh the saved plans before trying again." : "The plan could not be prepared."); } }
    finally { if (serial === S.serial) { S.busy = false; controls(); } }
  }
  async function openPlan() {
    const id = $("study-learning-select").value; if (!id || S.active || S.busy || S.uncertain) return;
    S.planId = id; S.record = null; S.noteVersion = null; await refreshStatus();
  }
  async function start() {
    controls(); if ($("study-learning-run").disabled) return;
    const resume = ["failed", "cancelled", "interrupted"].includes(S.record.progress.status);
    const body = {max_reports: Number($("study-learning-count").value), resume,
      retry_unconfirmed: $("study-learning-retry").checked && Number(S.record.progress.unconfirmed_calls) > 0};
    S.busy = true; controls(); fail(); message("Starting the selected learning batch…"); const serial = S.serial;
    try { const record = await request(`${planPath()}/start`, {method: "POST", body: JSON.stringify(body)}); if (serial !== S.serial) return; applyRecord(record); $("study-learning-consent").checked = false; $("study-learning-retry").checked = false; message("Learning batch submitted. Progress comes from the saved server status."); }
    catch (error) { if (serial !== S.serial) return; S.uncertain = !error.confirmed; S.active = S.uncertain; fail(error.message); message(S.uncertain ? "The start could not be confirmed. Checking this plan; no automatic retry was sent." : "The batch did not start. Review the message before trying again."); }
    finally { if (serial === S.serial) { S.busy = false; controls(); schedule(); } }
  }
  function updateCatalog(datasets, selectedId) {
    S.datasets = Array.isArray(datasets) ? datasets.filter(d => d.available === true) : [];
    const chosen = S.datasets.find(d => d.package_id === selectedId) || (S.datasets.length === 1 ? S.datasets[0] : null);
    S.replayPackage = chosen?.package_id || null;
    const picker = $("study-replay-package"); picker.replaceChildren();
    const blank = node("option", "Choose a real dataset"); blank.value = ""; picker.append(blank);
    for (const d of S.datasets) { const option = node("option", d.label || "Prepared real dataset"); option.value = d.package_id; picker.append(option); }
    picker.value = S.replayPackage || "";
    $("study-replay-package-field").hidden = S.datasets.length <= 1;
    $("study-replay-dataset").textContent = chosen
      ? `${chosen.label || "Prepared Part 121 dataset"} · ${count(chosen.counts?.learning_reports)} complete historical reports · ${count(chosen.counts?.training_events)} learning events. The ${count(chosen.counts?.test_events)} test events remain separate.`
      : "No single real dataset is selected. Choose an available dataset before starting.";
    controls();
  }
  async function replay() {
    controls(); if ($("study-replay-start").disabled) return;
    const packageId = S.replayPackage, previousStudy = S.study?.study_id, previousPlan = S.planId;
    S.busy = true; fail(); controls(); message("Preparing the real historical-report replay…");
    let sentStart = false;
    try {
      const study = await request("/api/studies", {method:"POST", body:JSON.stringify({title:"Part 121 historical learning",package_id:packageId,
        task_type:"diagnosis",question:"What possible causes explain the approved current observations?",forecast_horizon:null})});
      if (study.status !== "setup_saved" || typeof study.study_id !== "string") throw Error("The replay setup could not be confirmed.");
      if (S.study?.study_id !== study.study_id) { S.serial += 1; S.study = study; S.planId = null; S.record = null; S.noteVersion = null; window.StudyExecutionUI?.setStudy?.(study); }
      window.StudySetupUI?.adoptReplaySetup(study);
      const result = await selectedPlanOrPrepare(true);
      $("study-learning-title-copy").textContent = "Real training reports are read in their saved order. Each completed report updates the relevant specialists and saves a checkpoint.";
      if (S.active || result.progress.status === "learning_complete") { message(S.active ? "The historical replay is already running." : "All reports in this learning plan have been processed. Testing is a separate next step."); return; }
      const resume = ["failed","cancelled","interrupted"].includes(result.progress.status);
      if (resume && (previousStudy !== study.study_id || previousPlan !== result.plan.plan_id)) { message("A stopped learning plan was found. Review its status, then choose Resume historical learning when ready."); return; }
      const unconfirmed = Number(result.progress.unconfirmed_calls) > 0;
      if (unconfirmed && !$("study-learning-retry").checked) { message("An earlier request has an unknown outcome. Review the separate retry warning before continuing."); return; }
      sentStart = true;
      const running = await request(`${planPath()}/start`, {method:"POST",body:JSON.stringify({max_reports:1,resume,
        continuous:true,retry_unconfirmed:unconfirmed && $("study-learning-retry").checked})});
      applyRecord(running); $("study-learning-retry").checked = false;
      message("Historical learning started. The program moves to the next report automatically, saving checkpoints. Stop pauses further calls.");
    } catch (error) {
      S.uncertain = sentStart && !error.confirmed; if (S.uncertain) S.active = true;
      fail(error.message); message(S.uncertain ? "The request could not be confirmed. Refresh its status before trying again; no automatic retry was sent." : "Historical learning did not start. Review the message and try again when ready.");
    } finally { S.busy = false; controls(); schedule(); }
  }
  async function selectedPlanOrPrepare(refreshSelected = false) {
    if (S.planId) {
      if (refreshSelected) applyRecord(await request(planPath()));
      return S.record;
    }
    // Recheck the server, not a possibly stale picker. An existing plan may
    // contain completed learning under a different frozen ordering/model.
    const saved = await request(`${root()}/plans`);
    if (!Array.isArray(saved.plans)) throw Error("Saved learning plans could not be verified. Refresh before preparing a new plan.");
    listPlans(saved.plans);
    if (saved.plans.length) {
      const text = "Choose and open a saved learning plan before continuing. Existing progress was not replaced. Use Prepare learning plan only if you intentionally want the current setup as a separate plan.";
      message(text);
      throw Error(text);
    }
    const record = await request(`${root()}/plans`, {method:"POST",body:"{}"});
    applyRecord(record);
    listPlans([{...record.plan, progress:record.progress}]);
    return record;
  }
  async function ensurePlan() {
    if(S.busy||S.active||S.uncertain)throw Error("Stop or resolve the current historical learning run before starting the full study.");
    if(!S.study&&!S.replayPackage)throw Error("Choose an available real dataset first.");
    S.busy=true;controls();
    try{
      if(!S.study){
        const study=await request("/api/studies",{method:"POST",body:JSON.stringify({title:"Part 121 historical learning",package_id:S.replayPackage,task_type:"diagnosis",question:"What possible causes explain the approved current observations?",forecast_horizon:null})});
        if(study.status!=="setup_saved"||typeof study.study_id!=="string")throw Error("The real study setup could not be confirmed.");
        S.serial+=1;S.study=study;S.planId=null;S.record=null;S.noteVersion=null;window.StudySetupUI?.adoptReplaySetup(study);
      }
      await selectedPlanOrPrepare();
      return {study:S.study,learning_plan_id:S.planId};
    }finally{S.busy=false;controls();}
  }
  async function stop() {
    if (!S.active || S.stopping) return;
    S.stopping = true; controls(); fail(); const serial = S.serial;
    try { const record = await request(`${planPath()}/stop`, {method: "POST", body: "{}"}); if (serial !== S.serial) return; applyRecord(record); message("Stop requested. A request already sent may finish and incur charges; later calls will stop."); }
    catch (error) { if (serial === S.serial) { S.uncertain = true; fail(error.message); message("The stop could not be confirmed. Refresh the plan to check its status."); } }
    finally { if (serial === S.serial) { controls(); schedule(); } }
  }
  function openStudy(study) {
    if (!study || typeof study.study_id !== "string") return;
    if (S.study?.study_id === study.study_id) { $("study-learning").hidden = false; return; }
    if (S.active || S.uncertain || S.busy || window.StudyExecutionUI?.isActive?.()) throw Error("Finish or stop the current learning batch and refresh its status before changing studies.");
    clearTimeout(S.timer); S.serial += 1; S.study = study; S.record = null; S.planId = null; S.plans = []; S.noteVersion = null; S.stopping = false; S.uncertain = false;S.pair=null;$("study-return-learning").hidden=true;
    window.TraceInspector?.updateStudy({});window.StudyExecutionUI?.setStudy?.(study);
    $("study-pair-scores").replaceChildren();$("study-pair-status").textContent="No comparison loaded.";$("study-version-details").replaceChildren();
    $("study-learning").hidden = false; $("study-learning-plan").hidden = true; $("study-learning-title-copy").textContent = `Study: ${study.title}. Only the saved historical learning partition is used here.`;
    $("study-learning-consent").checked = false; $("study-learning-retry").checked = false; fail(); controls(); refreshPlans();relatedViews();
  }
  $("study-learning-prepare").addEventListener("click", prepare);
  $("study-learning-refresh").addEventListener("click", refreshPlans);
  $("study-learning-select").addEventListener("change", controls);
  $("study-learning-open").addEventListener("click", openPlan);
  $("study-learning-count").addEventListener("input", controls);
  $("study-learning-consent").addEventListener("change", controls);
  $("study-learning-retry").addEventListener("change", controls);
  $("study-learning-run").addEventListener("click", start);
  $("study-learning-stop").addEventListener("click", stop);
  $("study-replay-start").addEventListener("click", replay);
  $("study-replay-refresh").addEventListener("click", () => S.planId ? refreshStatus() : window.StudySetupUI?.refresh());
  $("study-replay-package").addEventListener("change", () => { S.replayPackage = $("study-replay-package").value || null; window.StudySetupUI?.selectReplayDataset(S.replayPackage || ""); controls(); });
  $("study-pair-select").addEventListener("change",()=>{$("study-pair-open").disabled=!$("study-pair-select").value;});
  $("study-pair-open").addEventListener("click",openPair);$("study-pair-condition").addEventListener("change",showPair);
  $("study-return-learning").addEventListener("click",()=>{S.pair=null;$("study-return-learning").hidden=true;$("study-pair-status").textContent="Showing historical learning again. Saved comparison results remain available.";window.TraceInspector?.updateStudy(S.record||{});});
  $("study-version-select").addEventListener("change",()=>{$("study-version-open").disabled=!$("study-version-select").value;});$("study-version-open").addEventListener("click",openVersion);
  window.StudyLearningUI = {openStudy, updateCatalog, ensurePlan,refreshControls:controls,context:()=>({study:S.study,learning_plan_id:S.planId}), refreshReadiness:relatedViews, isActive: () => S.busy || S.active || S.uncertain};
  const catalog = window.StudySetupUI?.replayCatalog?.(); if (catalog) updateCatalog(catalog.datasets, catalog.selectedId);
  controls();
  window.TraceInspector?.updateStudy({});
})();
