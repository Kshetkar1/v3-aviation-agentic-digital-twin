/* Explicit full-study control. Only server checkpoints determine progress. */
"use strict";
(() => {
  const $=id=>document.getElementById(id);if(!$("study-execution"))return;
  const S={study:null,id:null,record:null,busy:false,active:false,uncertain:false,controlBusy:false,timer:null,serial:0,settings:null,settingsUncertain:false,settingsBusy:false,adminBusy:false,sourceFile:null,sourceFileLoading:false,sourceFileError:false,sourceFileSerial:0,cohorts:[],cohortBusy:false};
  const node=(tag,text)=>{const el=document.createElement(tag);if(text!=null)el.textContent=String(text);return el;};
  const human=value=>String(value||"Not recorded").replaceAll("_"," ");
  const state=()=>S.record?.progress||S.record?.state||{};
  function error(text=""){$("study-execution-error").hidden=!text;$("study-execution-error").textContent=text;}
  function controls(){
    const p=state(),unconfirmed=Number(p.unconfirmed_calls)>0;
    $("study-execution-retry-warning").hidden=!unconfirmed;
    $("study-execution-retry").disabled=S.active||S.busy;
    const ended=["completed","study_complete","finished"].includes(p.status);
    if($("study-execution-prepare"))$("study-execution-prepare").disabled=S.busy||S.active||S.uncertain||S.settingsUncertain||S.settingsBusy||S.adminBusy||S.cohortBusy;
    $("study-execution-start").disabled=S.busy||S.active||S.uncertain||(!S.id&&S.settingsUncertain)||S.settingsBusy||S.adminBusy||S.cohortBusy||ended||unconfirmed&&!$("study-execution-retry").checked;
    $("study-execution-start").textContent=ended?(S.record?.unavailable_accounting?"Input availability recorded":"Study finished"):["paused","cancelled","stopped","failed","interrupted"].includes(p.status)?"Resume study":"Start study";
    $("study-execution-pause").hidden=!S.active;$("study-execution-stop").hidden=!S.active;
    $("study-execution-pause").disabled=S.controlBusy;$("study-execution-stop").disabled=S.controlBusy;
    $("study-execution-refresh").disabled=S.busy;
    $("study-execution-select").disabled=S.active||S.busy||S.uncertain;
    $("study-execution-open").disabled=S.active||S.busy||S.uncertain||!$("study-execution-select").value;
    $("study-report-export").disabled=!S.study;
    if($("execution-settings-save")){const locked=S.busy||S.active||S.uncertain||S.settingsBusy||S.adminBusy;for(const id of ["execution-settings-save","execution-settings-load","execution-use-model","execution-use-current"])$(id).disabled=locked||!S.study;for(const id of ["execution-mode","execution-scope","execution-policy-id","execution-model-id","execution-references","execution-options","execution-task-models","execution-no-static-references"])$(id).disabled=locked;}
    if($("research-admin")){const locked=S.busy||S.active||S.uncertain||S.adminBusy;for(const id of ["source-admin-save","source-admin-read","coding-admin-save","coding-admin-read"])$(id).disabled=locked;for(const id of ["readiness-admin-save","readiness-admin-read"])$(id).disabled=locked||!S.study;}
    if($("source-admin-file")){const locked=S.busy||S.active||S.uncertain||S.adminBusy;$("source-admin-file").disabled=locked;$("source-admin-paste").disabled=locked;$("source-admin-save").disabled=locked||S.sourceFileLoading||S.sourceFileError;$("source-admin-json").disabled=locked||S.sourceFileLoading||!!S.sourceFile;}
    if($("execution-cohort-select")){const locked=S.active||S.busy||S.uncertain||S.cohortBusy;$("execution-cohort-select").disabled=locked||!S.cohorts.length;$("execution-analysis-group").disabled=locked||!selectedCohort();$("execution-cohort-refresh").disabled=locked||!S.study;}
    if($("execution-use-forecast-rubric")){const forecast=S.study?.task_type==="prognosis";$("execution-use-forecast-rubric").hidden=!forecast;$("execution-forecast-rubric-help").hidden=!forecast;$("execution-use-forecast-rubric").disabled=S.busy||S.active||S.uncertain||S.settingsBusy||S.adminBusy;}
    window.StudyLearningUI?.refreshControls?.();
  }
  const path=()=>`/api/studies/${encodeURIComponent(S.study.study_id)}/execution`;
  async function request(url,options={}){const response=await fetch(url,{...options,headers:{"Content-Type":"application/json"}});let data;try{data=await response.json();}catch(_){throw Error("The server response could not be read. Refresh before retrying.");}if(!response.ok||data.error){const e=Error(data.error||"The study request failed.");e.status=response.status;e.settingsStatus=data.settings_status;e.confirmed=data.execution_status!=="unconfirmed"&&data.save_status!=="unconfirmed";throw e;}return data;}
  function apply(record){
    const id=record.plan_id||record.plan?.plan_id;if(typeof id!=="string"||!/^[a-f0-9]{64}$/.test(id)||S.id&&id!==S.id)throw Error("This execution response does not match the selected study plan.");
    const p=record.progress||record.state;if(!p||typeof p.status!=="string")throw Error("The execution status is missing from this record.");
    S.id=id;S.record=record;S.uncertain=false;S.active=record.execution?.active===true||["running","starting","pausing","stopping"].includes(p.status);
    $("study-execution-status").textContent=`${human(p.status)}${p.phase||p.current_stage?` · ${human(p.phase||p.current_stage)}`:""}${p.reason?` — ${p.reason}`:""}`;
    if(record.unavailable_accounting)$("study-execution-status").textContent="Input availability recorded — no forecasts run";
    const numerical=record.numerical_coverage||record.status?.numerical_coverage;
    if($("execution-numerical-coverage"))$("execution-numerical-coverage").textContent=numerical
      ? `Prepared numerical coverage: ${numerical.reviewed_numerical_bindings} reviewed bindings; ${numerical.numerical_unavailable_tasks} numerical-unavailable; ${numerical.input_unavailable_tasks} input-unavailable. This is not a successful-run or calibration claim.`
      : "Numerical coverage was not recorded for this execution.";
    if(record.binding){const selection=record.binding.cohort_selection;$("study-execution-status").textContent+=` · Execution group: ${selection?.analysis_group==="primary"?"primary":selection?.analysis_group==="flagged_sensitivity"?"flagged sensitivity only":"original inventory (no cohort overlay)"}`;if(selection&&S.cohorts.some(item=>item.sha256===selection.cohort_disposition_id)){$("execution-cohort-select").value=selection.cohort_disposition_id;$("execution-analysis-group").value=selection.analysis_group;renderCohort();}}
    const counts=[];if(Number.isInteger(p.completed_reports)&&Number.isInteger(p.total_reports))counts.push(`${p.completed_reports} of ${p.total_reports} learning reports`);else if(Number.isInteger(p.learning_index))counts.push(`${p.learning_index} learning reports completed`);
    const unavailable=Array.isArray(p.input_dispositions)?p.input_dispositions:[];
    if(Number.isInteger(p.task_index))counts.push(`${p.task_index} test tasks processed`);
    else if(Number.isInteger(p.completed_cases)&&Number.isInteger(p.total_cases))counts.push(`${p.completed_cases} of ${p.total_cases} test tasks processed`);
    if(Number.isInteger(p.completed_pairs))counts.push(`${p.completed_pairs} completed prediction pairs`);
    if(Array.isArray(p.input_dispositions))counts.push(`${unavailable.length} not run: input unavailable`);
    if(p.in_flight?.phase)counts.push(`Current stage: ${human(p.in_flight.phase)}`);
    $("study-execution-progress").textContent=counts.join(" · ")||"Progress is shown only when the server has recorded it.";
    const details=$("study-execution-details");details.replaceChildren();
    if(record.unavailable_accounting){const a=record.unavailable_accounting;details.append(node("p",`This execution only records unavailable forecast inputs. It ran no predictions and no new learning. Original learning: ${a.source_learning_completed_reports} of ${a.source_learning_total_reports} reports, ${a.source_learning_complete?"complete":"not complete"}. This is not a completed full study.`));}
    if(typeof record.binding?.learning_plan_id === "string") {
      details.append(node("p",`Bound learning plan: ${record.binding.learning_plan_id}. Resuming this execution keeps that saved plan, even if another plan is shown in the learning panel.`));
      const learning=record.learning?.progress,offset=record.binding.learning_offset;
      if(Number.isInteger(offset))details.append(node("p",`${offset} reports were already completed when this execution was prepared.`));
      if(Number.isInteger(learning?.completed_reports)&&Number.isInteger(learning?.total_reports))details.append(node("p",`Bound plan now has ${learning.completed_reports} of ${learning.total_reports} reports completed.`));
    }
    if(record.learning_reuse){const reuse=record.learning_reuse;details.append(node("p",`Learning source: ${human(reuse.mode)}. This execution reuses ${reuse.reused_reports??reuse.starting_completed_reports??"recorded"} reports; full-history completion: ${reuse.full_history_completed===true?"complete":"not complete"}. A partial snapshot is not the full learning study.`));}
    if(unavailable.length){details.append(node("h3","Not run: input unavailable"));for(const item of unavailable)details.append(node("p",`${item.task_id||item.case_id||"Task identity not recorded"}: ${item.reason||"No reason recorded"}`));}const receipt=node("pre",JSON.stringify({plan_id:id,learning_plan_id:record.binding?.learning_plan_id,progress:p,readiness:record.readiness},null,2));receipt.className="trace-receipt";details.append(receipt);
    if(record.current_case_run||record.events||record.learning)window.TraceInspector?.updateStudy({...record,run:record.current_case_run});
    controls();schedule();
  }
  function schedule(){clearTimeout(S.timer);if(!S.id||!S.study||!(S.active||S.uncertain))return;const serial=S.serial;S.timer=setTimeout(()=>{if(serial===S.serial)refresh(true);},1500);}
  async function list(){if(!S.study)return;const serial=S.serial;const result=await request(`${path()}/plans`);if(serial!==S.serial)return;const select=$("study-execution-select");select.replaceChildren();const empty=node("option","Choose a saved execution");empty.value="";select.append(empty);for(const plan of result.plans||[]){const option=node("option",`${human(plan.status||plan.progress?.status)} · ${plan.plan_id}`);option.value=plan.plan_id;select.append(option);}select.value=S.id||"";controls();}
  async function refresh(poll=false){if(!S.study)return;if(S.busy&&!poll)return;const serial=S.serial;try{if(S.id){const record=await request(`${path()}/${encodeURIComponent(S.id)}`);if(serial===S.serial)apply(record);}else await list();error();}catch(e){if(serial!==S.serial)return;error(e.message);if(S.id){S.uncertain=true;$("study-execution-status").textContent="Study status is uncertain. No automatic retry was sent.";}}finally{if(serial===S.serial){controls();schedule();}}}
  async function executionContext(){
    if(S.settingsUncertain)throw Error("Saved execution settings could not be verified. Reload or explicitly save the configuration before preparing; no replacement learning plan will be created.");
    if(S.study&&S.settings?.learning_lineage_id){
      const data=await request(`/api/studies/${encodeURIComponent(S.study.study_id)}/learning-lineages?lineage_id=${encodeURIComponent(S.settings.learning_lineage_id)}`);
      if(data.study_id!==S.study.study_id||data.binding?.sha256!==S.settings.learning_lineage_id||typeof data.binding.source_plan_id!=="string")throw Error("The saved learning link no longer matches this study.");
      return {study:S.study,learning_plan_id:data.binding.source_plan_id};
    }
    return window.StudyLearningUI.ensurePlan();
  }
  async function prepareOnly(){
    controls();if($("study-execution-prepare").disabled)return;
    S.busy=true;error();controls();
    try {
      const context=await executionContext();
      if(S.study?.study_id!==context.study.study_id){S.study=context.study;S.id=null;S.record=null;S.settings=null;S.cohorts=[];S.serial++;if($("execution-cohort-select"))await loadCohorts();}
      const serial=S.serial;
      const record=await request(`${path()}/plans`,{method:"POST",body:JSON.stringify({learning_plan_id:context.learning_plan_id,execution_settings:cohortSettings(S.settings||{})})});
      if(serial!==S.serial)return;
      S.id=null;apply(record);
      $("study-execution-status").textContent="Execution prepared for review. No model calls or study start were requested. Inspect coverage and the saved configuration before any separate Start action.";
    }catch(e){error(e.message);$("study-execution-status").textContent="Preparation did not complete. No start was requested; review the recorded requirements.";}
    finally{S.busy=false;controls();}
  }
  async function start(){
    controls();if($("study-execution-start").disabled)return;
    const previousId=S.id;S.busy=true;error();controls();let sentStart=false;
    try{
      if(!S.id){
        const context=await executionContext();
        if(S.study?.study_id!==context.study.study_id){S.study=context.study;S.id=null;S.record=null;S.settings=null;S.cohorts=[];S.serial++;if($("execution-cohort-select"))await loadCohorts();}
        const record=await request(`${path()}/plans`,{method:"POST",body:JSON.stringify({learning_plan_id:context.learning_plan_id,execution_settings:cohortSettings(S.settings||{})})});apply(record);
      }
      const p=state();if(S.active)return;
      const resume=["paused","cancelled","stopped","failed","interrupted"].includes(p.status);
      if(resume&&previousId!==S.id){$("study-execution-status").textContent="A stopped execution was found. Review its status, then choose Resume study.";return;}
      if(["completed","study_complete","finished"].includes(p.status))return;
      const unconfirmed=Number(p.unconfirmed_calls)>0;if(unconfirmed&&!$("study-execution-retry").checked){$("study-execution-status").textContent="Review the possible repeat-charge warning before resuming.";return;}
      sentStart=true;S.active=true;controls();const record=await request(`${path()}/${encodeURIComponent(S.id)}/start`,{method:"POST",body:JSON.stringify({resume,retry_unconfirmed:unconfirmed&&$("study-execution-retry").checked,continuous:true})});apply(record);$("study-execution-retry").checked=false;
    }catch(e){error(e.message);S.uncertain=sentStart&&!e.confirmed;S.active=S.uncertain;$("study-execution-status").textContent=S.uncertain?"The start could not be confirmed. Checking its saved status; no automatic retry was sent.":"The full study did not start. Resolve the recorded requirement above; historical learning remains separate.";}
    finally{S.busy=false;controls();schedule();}
  }
  async function stop(kind){if(!S.id||!S.active||S.controlBusy)return;S.controlBusy=true;controls();error();try{apply(await request(`${path()}/${encodeURIComponent(S.id)}/${kind}`,{method:"POST",body:"{}"}));$("study-execution-status").textContent=`${kind==="pause"?"Pause":"Stop"} requested. A submitted call may still finish and be billed.`;}catch(e){S.uncertain=true;error(e.message);}finally{S.controlBusy=false;controls();schedule();}}
  function setStudy(study){if(!study||study.study_id===S.study?.study_id)return;if(S.active||S.busy||S.uncertain||S.settingsBusy||S.adminBusy)throw Error("Stop and refresh the current full study before changing studies.");clearTimeout(S.timer);S.serial++;S.study=study;window.StudyEvidenceUI?.setStudy(study);S.id=null;S.record=null;S.settings=null;S.settingsUncertain=false;S.settingsBusy=false;S.cohorts=[];S.cohortBusy=false;if($("execution-settings-save")){settingsForm({mode:"offline"});$("execution-references").value="";$("execution-no-static-references").checked=false;}$("study-execution-status").textContent="No full study selected for this setup.";$("study-execution-progress").textContent="";$("study-execution-details").replaceChildren();error();list().catch(e=>error(e.message));if($("execution-settings-save"))loadSettings();if($("execution-cohort-select"))loadCohorts();controls();}
  function stageEvidenceBinding(studyId,taskId,recordId){
    if(S.study?.study_id!==studyId||S.active||S.busy||S.uncertain||S.settingsBusy||S.adminBusy)throw Error("Open the same idle study before applying an evidence binding.");
    if(typeof taskId!=="string"||!taskId||!/^[a-f0-9]{64}$/.test(recordId))throw Error("A saved task and binding identity are required.");
    const raw=$("execution-options").value.trim(),extra=raw?JSON.parse(raw):{};
    if(!extra||typeof extra!=="object"||Array.isArray(extra)||extra.evidence_review_ids!=null&&(typeof extra.evidence_review_ids!=="object"||Array.isArray(extra.evidence_review_ids)))throw Error("The execution settings or evidence map is not an object.");
    if(extra.input_disposition_ids?.[taskId])throw Error("Remove this task's unavailable-input selection before applying an observation binding.");
    $("execution-options").value=JSON.stringify({...extra,evidence_review_ids:{...(extra.evidence_review_ids||{}),[taskId]:recordId}},null,2);
    $("execution-settings-status").textContent="Reviewed binding added to the form. Save execution configuration to persist this map. No study started.";
  }
  function stageLearningLineage(studyId,lineageId){
    if(S.study?.study_id!==studyId||S.active||S.busy||S.uncertain||S.settingsBusy||S.adminBusy)throw Error("Open the same idle study before selecting existing learning.");
    if(!/^[a-f0-9]{64}$/.test(lineageId))throw Error("A saved learning link is required.");
    const raw=$("execution-options").value.trim(),extra=raw?JSON.parse(raw):{};
    if(!extra||typeof extra!=="object"||Array.isArray(extra))throw Error("Execution settings must be an object.");
    $("execution-options").value=JSON.stringify({...extra,learning_lineage_id:lineageId},null,2);
    $("execution-settings-status").textContent="Existing learning linked in the form. Save execution configuration before preparing; no report was relearned.";
  }
  function stagePrognosisReview(studyId,taskId,recordId){
    if(S.study?.study_id!==studyId||S.active||S.busy||S.uncertain||S.settingsBusy||S.adminBusy)throw Error("Open the same idle study before applying a forecast review.");
    if(S.study.task_type!=="prognosis"||typeof taskId!=="string"||!taskId||!/^[a-f0-9]{64}$/.test(recordId))throw Error("A saved forecast review for a prognosis study is required.");
    const raw=$("execution-options").value.trim(),extra=raw?JSON.parse(raw):{};
    if(!extra||typeof extra!=="object"||Array.isArray(extra)||extra.prognosis_review_ids!=null&&(typeof extra.prognosis_review_ids!=="object"||Array.isArray(extra.prognosis_review_ids)))throw Error("The forecast review map must be an object.");
    if(extra.input_disposition_ids?.[taskId])throw Error("Remove this task's unavailable-input selection before applying a forecast review.");
    $("execution-options").value=JSON.stringify({...extra,prognosis_review_ids:{...(extra.prognosis_review_ids||{}),[taskId]:recordId}},null,2);
    $("execution-settings-status").textContent="Forecast review added to the form. Save execution configuration to use this exact cutoff and source version. No run started.";
  }
  function stageInputDisposition(studyId,taskId,recordId){
    if(S.study?.study_id!==studyId||S.active||S.busy||S.uncertain||S.settingsBusy||S.adminBusy)throw Error("Open the same idle study before applying an input decision.");
    if(typeof taskId!=="string"||!taskId||!/^[a-f0-9]{64}$/.test(recordId))throw Error("A saved task and input decision identity are required.");
    const raw=$("execution-options").value.trim(),extra=raw?JSON.parse(raw):{};
    if(!extra||typeof extra!=="object"||Array.isArray(extra)||extra.input_disposition_ids!=null&&(typeof extra.input_disposition_ids!=="object"||Array.isArray(extra.input_disposition_ids)))throw Error("The execution settings or input-decision map is not an object.");
    if(extra.evidence_review_ids?.[taskId])throw Error("Remove this task's observation binding before applying an unavailable-input decision.");
    if(extra.prognosis_review_ids?.[taskId])throw Error("Remove this task's forecast review before applying an unavailable-input decision.");
    $("execution-options").value=JSON.stringify({...extra,input_disposition_ids:{...(extra.input_disposition_ids||{}),[taskId]:recordId}},null,2);
    $("execution-settings-status").textContent="Input decision added to the form. Save execution configuration to use it. No study started.";
  }
  function semanticDefaults(extra){const evaluator=extra.semantic_evaluator;return evaluator&&typeof evaluator==="object"&&!Array.isArray(evaluator)&&!Object.prototype.hasOwnProperty.call(evaluator,"prompt_version")?{...extra,semantic_evaluator:{...evaluator,prompt_version:S.study?.task_type==="prognosis"?"paired_prognosis_semantic_v1":"paired_semantic_review_v4_possible_causes"}}:extra;}
  function settingsSummary(text){if($("execution-config-summary"))$("execution-config-summary").textContent=text;}
  function selectedCohort(){return S.cohorts.find(item=>item.sha256===$("execution-cohort-select")?.value);}
  function cohortSettings(base){const selected=selectedCohort();if(!selected){if(S.cohorts.length)throw Error("Choose an approved cohort plan before starting or saving this execution.");return base;}const group=$("execution-analysis-group").value;if(!["primary","flagged_sensitivity"].includes(group))throw Error("Choose a primary or separate flagged sensitivity analysis.");return {...base,cohort_disposition_id:selected.sha256,analysis_group:group};}
  function renderCohort(){const host=$("execution-cohort-summary");if(!host)return;host.replaceChildren();const selected=selectedCohort(),counts=selected?.counts||{},dataset=S.study?.dataset?.counts||{},number=value=>Number.isInteger(value)&&value>=0?value.toLocaleString():"not recorded";
    host.append(node("p",`Original test inventory: ${number(counts.original_test_events??dataset.test_events)} events / ${number(counts.original_test_tasks??dataset.test_aircraft_tasks)} tasks. Original records remain intact.`));
    if(dataset.training_events!=null||dataset.learning_reports!=null)host.append(node("p",`Training remains unchanged: ${number(dataset.training_events)} events / ${number(dataset.learning_reports)} complete learning reports.`));
    if(!selected){host.append(node("p","No approved cohort plan selected. This view has not classified or moved any events."));return;}
    for(const [key,label]of [["primary","Primary analysis"],["flagged_sensitivity","Separate flagged sensitivity"]]){const group=selected.groups?.[key]||{};host.append(node("p",`${label}: ${number(group.event_count)} events / ${number(group.task_count)} tasks.`));}
    host.append(node("p",`Selected for the next execution: ${$("execution-analysis-group").value==="flagged_sensitivity"?"flagged sensitivity only":"primary analysis only"}. The two groups are never pooled.`));host.append(node("p","Flags are reasons for separate analysis, not proof of answer leakage. The cohort plan does not approve observations or models."));
  }
  async function loadCohorts(){if(!S.study||S.cohortBusy)return;const packageId=S.study.package_id||S.study.dataset?.package_id;if(!packageId)return;S.cohortBusy=true;controls();const serial=S.serial,previous=$("execution-cohort-select").value;try{const data=await request(`/api/cohort-dispositions?package_id=${encodeURIComponent(packageId)}`);if(serial!==S.serial)return;if(!Array.isArray(data.dispositions))throw Error("Saved cohort metadata could not be read.");S.cohorts=data.dispositions.filter(item=>item.package_id===packageId&&item.review?.approved===true&&typeof item.sha256==="string");const select=$("execution-cohort-select");select.replaceChildren();const blank=node("option","Choose a saved approved cohort plan");blank.value="";select.append(blank);for(const item of S.cohorts){const option=node("option",`${item.groups?.primary?.event_count??"Unrecorded"} primary / ${item.groups?.flagged_sensitivity?.event_count??"unrecorded"} flagged events · ${item.review.reviewer}`);option.value=item.sha256;select.append(option);}const desired=S.settings?.cohort_disposition_id||previous;select.value=S.cohorts.some(item=>item.sha256===desired)?desired:S.cohorts.length===1?S.cohorts[0].sha256:"";$("execution-analysis-group").value=select.value===S.settings?.cohort_disposition_id?S.settings.analysis_group||"primary":"primary";renderCohort();}
    catch(e){if(serial===S.serial){S.cohorts=[];renderCohort();$("execution-cohort-summary").append(node("p",e.message));}}finally{if(serial===S.serial){S.cohortBusy=false;controls();}}
  }
  if($("execution-cohort-select")){const changed=()=>{S.id=null;S.record=null;renderCohort();$("study-execution-status").textContent="Cohort selection changed for the next execution. Previous runs remain saved. Save execution configuration to retain this choice.";controls();};$("execution-cohort-select").addEventListener("change",()=>{$("execution-analysis-group").value="primary";changed();});$("execution-analysis-group").addEventListener("change",changed);$("execution-cohort-refresh").addEventListener("click",loadCohorts);}
  function screeningSummary(host,data){if(!host)return;host.replaceChildren();const coverage=data.fingerprint_coverage,status=data.coverage_status||data.screening_coverage;const lines=[];
    if(data.source_status==="missing"||data.source_status==="invalid")lines.push(`Source configuration: ${data.source_status}. ${data.source_reason||"No usable source configuration is recorded."}`);
    const methods={sampled_exact_windows:"Legacy sampled exact-match fingerprints",full_corpus_exact_windows:"Private whole-field exact-match fingerprint index"};
    if(typeof data.pdf_profile==="string")lines.push(`PDF reader profile: ${data.pdf_profile==="isolated_native_v1"?"isolated PDF reader":data.pdf_profile==="legacy_text"?"legacy text-only PDF reader":human(data.pdf_profile)}. The profile alone does not establish successful extraction or safe model use.`);
    lines.push(`Screening method: ${methods[coverage?.mode]||"not reported"}.`);
    lines.push(`Screening review: ${status?human(status):"not reported"}. Index coverage and review approval are separate.`);
    if(coverage?.full_field_coverage===true)lines.push("The index records whole-field coverage. This is not proof that every possible leak will be detected.");
    else if(coverage?.full_field_coverage===false)lines.push("Whole-field coverage is not established by the legacy samples.");
    if(Number.isInteger(data.approved_source_count))lines.push(`Configured source allowlist: ${data.approved_source_count} sources.`);
    if(coverage?.partitions){for(const key of ["assigned_history","held_out"]){const partition=coverage.partitions[key];if(!partition)continue;const label=key==="held_out"?"Held-out protection":"Assigned-history protection",parts=[];if(Number.isInteger(partition.records)&&partition.records>=0)parts.push(`${partition.records.toLocaleString()} indexed records`);if(Number.isInteger(partition.events)&&partition.events>=0)parts.push(`${partition.events.toLocaleString()} events`);if(parts.length)lines.push(`${label}: ${parts.join(" across ")}.`);}}
    else if(coverage?.mode==="full_corpus_exact_windows")lines.push("Indexed record counts were not returned by the server.");
    if(coverage?.coverage_reviewed===false)lines.push("Building the index did not grant review approval; the screening review status above is a separate declaration.");
    if(coverage?.limitation)lines.push(`Limit: ${coverage.limitation}`);
    if(Array.isArray(coverage?.limitations))for(const item of coverage.limitations)lines.push(`Limit: ${item}`);
    if(data.limitation&&data.limitation!==coverage?.limitation)lines.push(`Limit: ${data.limitation}`);
    if(data.private_index_returned===false)lines.push("Private index contents remain on the server; this view contains status and counts only.");
    for(const line of lines)host.append(node("p",line));
  }
  function settingsForm(settings){$("execution-mode").value=settings.mode||"offline";$("execution-task-models").value=settings.task_model_bindings!==undefined?JSON.stringify(settings.task_model_bindings,null,2):"";if($("execution-cohort-select")&&settings.cohort_disposition_id){$("execution-cohort-select").value=settings.cohort_disposition_id;$("execution-analysis-group").value=settings.analysis_group||"primary";renderCohort();}$("execution-scope").value=settings.task_scope||"";$("execution-policy-id").value=settings.source_policy_sha256||"";$("execution-model-id").value=settings.shared_model_sha256||"";$("execution-references").value=JSON.stringify(settings.shared_references??[],null,2);$("execution-no-static-references").checked=Array.isArray(settings.shared_references)&&settings.shared_references.length===0;const extra={...settings};for(const key of ["mode","task_scope","source_policy_sha256","shared_model_sha256","shared_references","cohort_disposition_id","analysis_group","task_model_bindings"])delete extra[key];$("execution-options").value=Object.keys(extra).length?JSON.stringify(extra,null,2):"";settingsSummary(`Saved coverage: ${settings.task_scope==="full_study"?"full study":"reviewed cases only"}. Shared model: ${settings.shared_model_sha256?"saved identity present":"missing"}. Source policy: ${settings.source_policy_sha256?"saved identity present":"missing"}. ${settings.shared_references?.length??0} static references. Review declarations remain separate. ${settings.semantic_evaluator?.prompt_version==="paired_prognosis_semantic_v1"?"Evaluator: Forecast-specific wording review; probability metrics stay separate.":settings.semantic_evaluator?.prompt_version==="paired_semantic_review_v1"?"Saved evaluator: legacy v1 (unchanged).":settings.semantic_evaluator?.prompt_version==="paired_semantic_review_v4_possible_causes"?"Evaluator: Clarified possible-causes review (v4), for this saved configuration.":settings.semantic_evaluator?.prompt_version==="paired_semantic_review_v3_rubric_bound"?"Saved evaluator: Rubric-bound blinded diagnosis review (v3), unchanged.":settings.semantic_evaluator?.prompt_version==="paired_semantic_review_v2_blinded"?"Evaluator: Answer-only blinded review.":S.study?.task_type==="prognosis"?"New forecast text evaluators use the separate forecast rules.":"New diagnosis semantic evaluators default to the clarified possible-causes review (v4). Saved earlier versions remain unchanged."}`);}
  async function loadSettings(){if(!S.study||S.settingsBusy)return;S.settingsBusy=true;controls();const serial=S.serial;try{const record=await request(`/api/studies/${encodeURIComponent(S.study.study_id)}/execution-settings`);if(serial!==S.serial)return;S.settings=record.stored_settings||record.settings;if(!S.settings||typeof S.settings!=="object"||Array.isArray(S.settings))throw Error("Saved execution settings are malformed.");S.settingsUncertain=false;settingsForm(S.settings);$("execution-settings-status").textContent=`Saved execution configuration loaded (${record.settings_sha256||"identity not supplied"}). No study was started.`;}catch(e){if(serial===S.serial){S.settings=null;S.settingsUncertain=!(e.status===404&&e.settingsStatus==="absent");$("execution-settings-status").textContent=e.message+(S.settingsUncertain?" Preparation is blocked until configuration is verified; no replacement learning plan will be created.":"");}}finally{if(serial===S.serial){S.settingsBusy=false;controls();}}}
  $("execution-use-forecast-rubric")?.addEventListener("click",async()=>{
    if(S.study?.task_type!=="prognosis"||S.settingsBusy||S.busy||S.active||S.uncertain)return;
    S.settingsBusy=true;controls();const serial=S.serial;
    try{const data=await request("/api/runtime/identities");if(serial!==S.serial)return;const reviewer=data.models?.fable;
      if(!reviewer?.provider||!reviewer.model_id)throw Error("No configured Fable review model is available. Check Settings first.");
      const text=$("execution-options").value.trim(),extra=text?JSON.parse(text):{};
      if(!extra||typeof extra!=="object"||Array.isArray(extra))throw Error("Additional settings must be an object.");
      delete extra.evaluation_protocol;
      extra.semantic_evaluator={provider:reviewer.provider,model_id:reviewer.model_id,prompt_version:"paired_prognosis_semantic_v1"};
      $("execution-options").value=JSON.stringify(extra,null,2);
      $("execution-settings-status").textContent="Forecast wording rules selected for the configured Fable reviewer. Save configuration to freeze these rules. No review or model call has run.";
    }catch(e){if(serial===S.serial)$("execution-settings-status").textContent=e.message;}
    finally{if(serial===S.serial){S.settingsBusy=false;controls();}}
  });
  if($("execution-settings-save")){
    $("execution-use-current").addEventListener("click",async()=>{if(S.settingsBusy||S.active||S.busy)return;S.settingsBusy=true;controls();try{const data=await request("/api/runtime/identities");$("execution-model-id").value=data.shared_model_sha256||"";$("execution-policy-id").value=data.source_policy_sha256||"";const names=Object.entries(data.models||{}).map(([role,model])=>`${role}: ${model.model_id||"not recorded"}`).join("; ");settingsSummary(`Configured models: ${names||"not recorded"}. Source setup: ${data.source_status||"unknown"}. ${data.source_reason||""} No scientific review was added.`);screeningSummary($("runtime-screening-summary"),data);$("execution-settings-status").textContent="Current identities loaded into the form. Choose coverage and references, then save. Missing policy information stays missing.";}catch(e){$("execution-settings-status").textContent=e.message;}finally{S.settingsBusy=false;controls();}});
    $("execution-no-static-references").addEventListener("change",()=>{if($("execution-no-static-references").checked)$("execution-references").value="[]";else if($("execution-references").value.trim()==="[]")$("execution-references").value="";});
    $("execution-settings-load").addEventListener("click",loadSettings);
    $("execution-use-model").addEventListener("click",()=>{try{const text=$("execution-options").value.trim(),existing=text?JSON.parse(text):{},records=window.ModelWorkbench?.executionAttachments?.()||{};if(!existing||typeof existing!=="object"||Array.isArray(existing))throw Error("Additional settings must be a JSON object.");if(!Object.keys(records).length)throw Error("Open a saved model or table in Model definitions first.");$("execution-options").value=JSON.stringify({...existing,...records},null,2);$("execution-settings-status").textContent="Selected scientific model and table records inserted into the form. The configured provider-model identity is unchanged. Review and save before running.";}catch(e){$("execution-settings-status").textContent=e.message;}});
    $("execution-settings-form").addEventListener("submit",async event=>{event.preventDefault();if(!S.study||S.settingsBusy||S.active||S.busy||S.uncertain)return;S.settingsBusy=true;controls();const serial=S.serial;try{if(S.settings?.cohort_disposition_id&&!selectedCohort())throw Error("Reload and select the saved cohort plan before changing this configuration.");if(!$("execution-references").value.trim())throw Error("Choose no extra static references, or supply a saved reference list in Advanced settings.");const references=JSON.parse($("execution-references").value),extra=$("execution-options").value.trim()?JSON.parse($("execution-options").value):{};if(!Array.isArray(references)||!extra||typeof extra!=="object"||Array.isArray(extra))throw Error("Use a reference list and an object for additional settings.");if(["mode","task_scope","source_policy_sha256","shared_model_sha256","shared_references","cohort_disposition_id","analysis_group"].some(key=>key in extra))throw Error("Set the common fields above rather than overriding them in additional settings.");const perTask=$("execution-task-models").value.trim();if(perTask)extra.task_model_bindings=JSON.parse(perTask);const settings=cohortSettings({...semanticDefaults(extra),mode:$("execution-mode").value,task_scope:$("execution-scope").value,source_policy_sha256:$("execution-policy-id").value.trim(),shared_model_sha256:$("execution-model-id").value.trim(),shared_references:references});if(!["live","offline"].includes(settings.mode)||!["full_study","reviewed_tasks_only"].includes(settings.task_scope)||![settings.source_policy_sha256,settings.shared_model_sha256].every(id=>/^[a-f0-9]{64}$/.test(id)))throw Error("Choose coverage and supply the complete source-policy and shared-model identities.");const result=await request(`/api/studies/${encodeURIComponent(S.study.study_id)}/execution-settings`,{method:"POST",body:JSON.stringify({settings})});if(serial!==S.serial)return;S.settings=result.stored_settings||result.settings||settings;S.settingsUncertain=false;S.id=null;S.record=null;$("execution-settings-status").textContent="Execution configuration saved. A new execution will use this version; earlier executions remain saved. No provider call or study was started.";}catch(e){if(serial===S.serial)$("execution-settings-status").textContent=e.message;}finally{if(serial===S.serial){S.settingsBusy=false;controls();}}});
  }
  if($("research-admin")){
    const importRecord=id=>{if(id==="source-admin-json"&&S.sourceFile)return S.sourceFile;let value;try{value=JSON.parse($(id).value);}catch(_){throw Error("Enter a complete reviewed JSON record before saving.");}if(!value||typeof value!=="object"||Array.isArray(value))throw Error("The reviewed record must be a JSON object.");return value;};
    if($("source-admin-file")){
      $("source-admin-file").addEventListener("change",async()=>{const serial=++S.sourceFileSerial,file=$("source-admin-file").files?.[0];S.sourceFile=null;S.sourceFileError=false;S.sourceFileLoading=!!file;controls();if(!file){$("source-admin-file-status").textContent="No file selected. A pasted reviewed record may be used instead.";return;}
        const description=`${file.name} · ${(file.size/1024/1024).toFixed(2)} MiB`;
        try{if(!Number.isFinite(file.size)||file.size<1||file.size>64*1024*1024)throw Error("The configuration file must be nonempty and at most 64 MiB.");$("source-admin-file-status").textContent=`Reading ${description} locally…`;const text=await file.text();if(serial!==S.sourceFileSerial)return;const value=JSON.parse(text.replace(/^\uFEFF/,""));if(!value||typeof value!=="object"||Array.isArray(value)||!["policy","screening","assigned_event_bindings","review"].every(key=>Object.hasOwn(value,key))||Object.keys(value).length!==4)throw Error("Choose the complete configuration packet: policy, screening, assigned_event_bindings and review. A standalone screening index is not a complete configuration.");S.sourceFile=value;$("source-admin-file-status").textContent=`Loaded ${description}. Local draft only; nothing was activated or approved. Use Activate reviewed source configuration to submit this exact record.`;
        }catch(e){if(serial!==S.sourceFileSerial)return;S.sourceFileError=true;$("source-admin-file-status").textContent=`${description}: ${e.message} Choose another file or use the pasted record instead.`;}finally{if(serial===S.sourceFileSerial){S.sourceFileLoading=false;controls();}}});
      $("source-admin-paste").addEventListener("click",()=>{S.sourceFileSerial++;S.sourceFile=null;S.sourceFileLoading=false;S.sourceFileError=false;$("source-admin-file").value="";$("source-admin-file-status").textContent="Using the pasted record. No configuration was activated.";controls();$("source-admin-json").focus?.();});
    }
    async function admin(kind,write){if(S.adminBusy||S.active||S.busy||S.uncertain)return;S.adminBusy=true;controls();const serial=S.serial;try{let url;
      if(kind==="source")url="/api/research-access/configuration";
      else if(kind==="readiness"){if(!S.study)throw Error("Select a saved study first.");url=`/api/studies/${encodeURIComponent(S.study.study_id)}/readiness-record`;}
      else {const id=$("coding-admin-report").value.trim();if(!write&&!id)throw Error("Enter the learning report identity first.");url=write?"/api/learning-codings":`/api/learning-codings/${encodeURIComponent(id)}`;}
      const value=await request(url,write?{method:"POST",body:JSON.stringify(importRecord(`${kind}-admin-json`))}:{});if(serial!==S.serial&&kind==="readiness")return;
      $(kind+"-admin-status").textContent=write?"Reviewed record saved. Source and computed readiness checks still apply; no model was run.":"Saved receipt loaded. No model was run.";const host=$(kind+"-admin-result");host.replaceChildren();if(kind==="source"){const readable=node("div");screeningSummary(readable,value);host.append(readable);}const details=node("details"),summary=node("summary","Saved receipt"),receipt=node("pre",JSON.stringify(value,null,2));receipt.className="trace-receipt";details.append(summary,receipt);host.append(details);if(write)window.StudyLearningUI?.refreshReadiness?.();
    }catch(e){$(kind+"-admin-status").textContent=e.message;}finally{S.adminBusy=false;controls();}}
    for(const kind of ["source","readiness","coding"]){$(kind+"-admin-save").addEventListener("click",()=>admin(kind,true));$(kind+"-admin-read").addEventListener("click",()=>admin(kind,false));}
  }
  if($("execution-mode")&&!$("execution-mode").value)$("execution-mode").value="offline";
  $("study-execution-prepare")?.addEventListener("click",prepareOnly);
  $("study-execution-start").addEventListener("click",start);$("study-execution-refresh").addEventListener("click",()=>refresh());$("study-execution-pause").addEventListener("click",()=>stop("pause"));$("study-execution-stop").addEventListener("click",()=>stop("stop"));$("study-execution-retry").addEventListener("change",controls);$("study-execution-select").addEventListener("change",controls);
  $("study-execution-open").addEventListener("click",()=>{if(S.active||S.busy||S.uncertain)return;S.id=$("study-execution-select").value;S.record=null;refresh();});
  $("study-report-export").addEventListener("click",()=>{if(S.study)window.open(`/api/studies/${encodeURIComponent(S.study.study_id)}/reports/combined`,"_blank","noopener");});
  window.StudyExecutionUI={setStudy,stageEvidenceBinding,stageInputDisposition,stagePrognosisReview,stageLearningLineage,isActive:()=>S.active||S.busy||S.uncertain||S.settingsBusy||S.adminBusy};controls();
})();
