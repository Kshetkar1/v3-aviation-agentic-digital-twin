"use strict";

/* Shared contextual help. No form values or recorded payloads enter tooltips. */
(() => {
  const bubble=document.createElement("div");bubble.id="context-help-tooltip";bubble.className="context-help-tooltip";bubble.setAttribute("role","tooltip");bubble.hidden=true;document.body.append(bubble);
  let active=null,pinned=false;const originals=new WeakMap();
  function hide(){if(active){const previous=originals.get(active);if(previous)active.setAttribute("aria-describedby",previous);else active.removeAttribute("aria-describedby");}active=null;pinned=false;bubble.hidden=true;bubble.textContent="";}
  function position(){if(!active||bubble.hidden)return;const rect=active.getBoundingClientRect(),width=Math.min(window.innerWidth,document.documentElement?.clientWidth||window.innerWidth),height=Math.min(window.innerHeight,document.documentElement?.clientHeight||window.innerHeight);if(rect.bottom<0||rect.top>height||rect.right<0||rect.left>width){hide();return;}const size=bubble.getBoundingClientRect();const left=Math.max(8,Math.min(rect.left+rect.width/2-size.width/2,width-size.width-8));const below=rect.bottom+9;const top=below+size.height<=height-8?below:Math.max(8,rect.top-size.height-9);bubble.style.left=`${Math.round(left)}px`;bubble.style.top=`${Math.round(Math.min(top,Math.max(8,height-size.height-8)))}px`;}
  function show(target,keep=false){if(!target?.dataset.help)return;if(active!==target){hide();active=target;originals.set(target,target.getAttribute("aria-describedby")||"");}pinned=keep;bubble.textContent=target.dataset.help;bubble.hidden=false;const previous=originals.get(target);target.setAttribute("aria-describedby",[previous,bubble.id].filter(Boolean).join(" "));position();}
  function targetFor(event){return event.target instanceof Element?event.target.closest("[data-help]"):null;}
  document.addEventListener("pointerover",event=>{const target=targetFor(event);if(target&&(!pinned||active===target))show(target,pinned);});
  document.addEventListener("pointerout",event=>{const target=targetFor(event);if(active&&target===active&&!pinned&&document.activeElement!==active&&!bubble.contains(event.relatedTarget)&&!active.contains(event.relatedTarget))hide();});
  bubble.addEventListener("pointerleave",()=>{if(!pinned&&document.activeElement!==active)hide();});
  document.addEventListener("focusin",event=>{const target=targetFor(event);if(target)show(target);else if(active)hide();});
  document.addEventListener("focusout",event=>{if(targetFor(event)===active&&!pinned&&!active?.matches(":hover"))hide();});
  document.addEventListener("click",event=>{const target=targetFor(event);if(target?.classList.contains("help-tip-trigger")){event.preventDefault();if(active===target&&pinned)hide();else show(target,true);}else if(active&&!bubble.contains(event.target)&&!active.contains(event.target))hide();});
  document.addEventListener("keydown",event=>{if(event.key==="Escape"&&active){hide();event.preventDefault();}});
  window.addEventListener("resize",position);window.addEventListener("scroll",position,true);
  function describe(target,copy){if(!target)return;target.dataset.help=copy;target.removeAttribute("title");}
  function add(target,copy,label){if(!target||target.dataset.helpAttached)return;target.dataset.helpAttached="true";if(target.matches("button,input,select,textarea")){describe(target,copy);return;}const icon=document.createElement("button");icon.type="button";icon.className="help-tip-trigger";icon.textContent="?";icon.setAttribute("aria-label",`Help: ${label||target.textContent.trim()}`);describe(icon,copy);if(target.tagName==="LABEL"||/^H[1-6]$/.test(target.tagName)){const row=document.createElement("div");row.className=target.tagName==="LABEL"?"help-label-row":"help-heading-row";target.before(row);row.append(target,icon);}else target.append(icon);}
  function attach(selector,copy,label){document.querySelectorAll(selector).forEach(target=>add(target,copy,label));}
  window.HelpUI={add,describe,attach,hide};
  attach('label[for="workflow-mode"]',"A linked case keeps evidence stages together. A standalone narrative is one separate analysis.","Workflow");
  attach('#run-form > .field-group:not(.condition-field) > legend',"The demo uses invented data and scripted outputs. Live mode sends your submitted evidence to configured providers and may incur charges.","Run mode");
  attach('#run-form .condition-field > legend,label[for="case-condition"]',"Both conditions use the same current evidence. With-history additionally receives complete historical reports; without-history does not.","Historical context");
  attach('label[for="narrative"]',"Enter observations available at this stage. Keep later outcomes and reference answers out of the current-case input.","Current-case narrative");
  attach('#stop-active-run',"Requests a stop at the next safe boundary. A provider request already in flight may finish and incur a charge; wait for the server acknowledgement.","Stop run");
  attach('#settings-refresh-models',"Refreshes the provider's model-name catalog. A listed model has not necessarily been tested for this workflow.","Model lists");
  attach('label[for="settings-cost-run"]',"Choose an existing run. Calculate only reads its usage receipts and applies the saved prices; it does not rerun the agents.","Saved-run cost");
  attach('#run-progress-title',"The percentage counts finished steps in the current plan, not elapsed time or time remaining. Routing or revision can change the plan.","Run progress");
  attach('#diagnosis-card-title',"Diagnosis explains the present condition. Candidate explanations remain tentative unless supported by the stated evidence and model.","Diagnosis");
  attach('#prognosis-card-title',"Prognosis predicts a defined future event over a stated time horizon. A possible cause alone is not a forecast.","Prognosis");
  attach('#comparison-title',"The left answer is before Bayesian inference. The right translates the recorded calculation. A difference is not proof of greater accuracy.","Before and after");
  attach('#history-page-title',"Opening history does not call models. A replay or revalidation reuses stored material; it is distinct from a new live provider run.","History");
  attach('#settings-cost-title',"Costs are estimates from recorded token usage and dated prices. Missing usage or prices stay unknown; an invoice may differ.","Cost estimates");
  const researchHelp={"research-model-title":"Inspect what the model represents, its assumptions, and the origin of the evidence.","research-learning-title":"Historical reports change the saved specialist knowledge before the test case is presented. This is separate from updating a current case.","research-compare-title":"Both teams receive identical test observations. Only one receives the historical learning, so their outputs can be compared.","research-update-title":"New evidence updates the same case. Earlier results remain saved, and duplicate observations are not treated as new measurements.","research-evaluate-title":"Compare saved predictions against separate references, including unchanged and worse results. Synthetic results do not establish aircraft accuracy.","real-research-title":"Real source preparation is not a completed experiment. Test evidence requires explicit leakage and timing review before a paired run."};
  for(const [id,copy] of Object.entries(researchHelp))attach(`#${id}`,copy);
})();


const $ = (selector) => document.querySelector(selector);
const state = {ready:false,config: null, run: null, demo: null, busy: false, inspected: null, activeMode:"demo", drafts:{}, updateRole:null, networkNode:null,workflow:"standalone",caseRecord:null,caseStageId:null,caseBusy:false,caseList:[],caseDemo:null,standaloneRun:null,pendingCaseEvidence:null,runHistory:[],historyLoaded:false,historyBusy:false,historySkipped:0,historyView:null,historyReturnWorkflow:"standalone",page:"workspace",historyCases:[],caseEvidenceDrafts:{}};
const fallbackRoles = [
  {id:"mechanical",label:"Mechanical",perspective:"Mechanical systems and propulsion"},
  {id:"electrical",label:"Electrical",perspective:"Power, circuits and distribution"},
  {id:"avionics",label:"Avionics",perspective:"Instruments, sensors and electronic systems"},
  {id:"weather",label:"Weather",perspective:"Weather conditions and their effects"},
  {id:"aerodynamics",label:"Aerodynamics",perspective:"Lift, drag, motion and stability"},
  {id:"structures",label:"Structures",perspective:"Loads, damage and materials"},
  {id:"operations",label:"Operations & human factors",perspective:"Procedures, crew actions and human factors"},
  {id:"airports_atc",label:"Airports & ATC",perspective:"Airports, runways and air traffic control"},
  {id:"maintenance",label:"Maintenance",perspective:"Inspections, maintenance and airworthiness"}
];
const pipeline = [
  {id:"synthesis",title:"Synthesis",actor:"Astra",subtitle:"Reconcile evidence into plain-English candidates",icon:"S"},
  {id:"jev",title:"Rank the candidates",actor:"Jev",subtitle:"Estimate each statement from 0 to 1",icon:"J"},
  {id:"encoding",title:"Encode ranked candidates",actor:"Astra",subtitle:"Map text to defined network evidence",icon:"{ }"},
  {id:"bayesian",title:"Bayesian network",actor:"Inference",subtitle:"Compute from evidence and model parameters",icon:"B"},
  {id:"decoding",title:"Decode the result",actor:"Astra",subtitle:"Translate the network output into plain English",icon:"↳"}
];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}
function stringValue(value) {
  if (typeof value === "string") return value;
  if (value === undefined || value === null) return "Not supplied";
  return JSON.stringify(value, null, 2);
}
function humanize(value) {return String(value || "unknown").replaceAll("_", " ");}
function historyConditionLabel(condition) {return condition==="with_history"?"With historical reports":condition==="without_history"?"Without historical reports":"Historical condition not recorded";}
function runModeLabel(mode) {return mode==="live"?"Live":mode==="demo"?"Invented demo":"Mode not recorded";}
function scoreText(value) {return typeof value === "number" && Number.isFinite(value) ? value.toFixed(3) : "Unavailable";}
function listValue(value) {return Array.isArray(value) ? value : value === undefined || value === null ? [] : [value];}
function roleList() {return (state.config?.roles || fallbackRoles).filter(role => role.id !== "general");}
function roleName(id) {return id === "general" ? "General" : roleList().find(role => role.id === id)?.label || humanize(id);}
function actorName(actor, fallback) {return typeof actor === "string" ? actor : actor?.label || actor?.model || fallback;}
function setNotice(selector, message) {const node=$(selector); node.textContent=message || ""; node.hidden=!message;}
function announce(message) {$("#live-announcement").textContent=message;}
function caseContext() {
  if(state.workflow!=="linked"||!state.caseRecord)return null;
  const record=state.caseRecord,stages=listValue(record.stages),stage=stages.find(item=>item.stage_id===state.caseStageId)||null;
  const previous=stage?stages.find(item=>item.stage_id===stage.previous_stage_id)||null:null;
  return {record,stages,stage,previous,index:stage?stages.indexOf(stage):-1};
}
function earlierNodeProbabilities(node) {
  const context=caseContext();if(!context?.stage)return node.prior;
  if(!context.stage.previous_stage_id)return node.prior;
  return listValue(context.previous?.run?.bayesian?.graph?.nodes).find(item=>item.id===node.id)?.posterior;
}
const runProgress = {id:null,running:false,timer:null,controller:null,last:null,stopRequested:false,stopAcknowledged:false,responsePending:false,lastAttempt:null,cancelled:false,pending:false,uncertain:false,serverAcknowledged:false,partial:null};
function renderRunProgress(record) {
  globalThis.TraceInspector?.updateCase(runProgress.running ? (runProgress.partial || {}) : (state.run || {}), record, !runProgress.running && !!state.run);
  runProgress.last=record;$("#run-progress-panel").hidden=false;highlightLiveFlow(record);
  const terminal=["completed","failed","cancelled"].includes(record.status);if(terminal){runProgress.pending=false;runProgress.uncertain=false;if(runProgress.stopRequested)runProgress.stopAcknowledged=true;}
  $("#refresh-active-progress").hidden=!runProgress.uncertain;$("#retry-same-input").disabled=runProgress.pending||!runProgress.lastAttempt;$("#start-new-case").disabled=runProgress.pending;
  $("#stop-active-run").disabled=terminal||runProgress.stopRequested||!runProgress.running;$("#stop-active-run").textContent=record.status==="stopping"||runProgress.stopRequested&&!terminal?"Stopping…":"Stop run";
  const stage=record.current_stage?humanize(record.current_stage):"Waiting for server progress";
  $("#run-progress-stage").textContent=record.status==="stopping"?`Stopping · waiting for the active stage to return${record.current_actor?` · ${record.current_actor}`:""}`:`${stage}${record.current_actor?` · ${record.current_actor}`:""}`;
  const done=Number.isInteger(record.completed_steps)?record.completed_steps:null,total=Number.isInteger(record.total_steps)?record.total_steps:null;
  $("#run-progress-count").textContent=done===null?"Completed steps not reported yet. Total steps are not yet known.":total===null?`${done} completed steps · total not yet known`:`${done} completed / ${total} ${record.status==="completed"?"actual":"currently planned"} steps`;
  $("#run-progress-elapsed").textContent=typeof record.elapsed_seconds==="number"?`Elapsed: ${record.elapsed_seconds.toFixed(1)} s`:"Elapsed time not reported yet";
  const meter=$("#run-progress-meter"),fill=$("#run-progress-fill"),percent=typeof record.percent==="number"&&Number.isFinite(record.percent)?(record.status==="completed"?100:Math.min(99,Math.max(0,record.percent))):null;
  $("#run-progress-percent").textContent=percent===null?(terminal?"Stopped · step total unavailable":"Calculating steps"):`${percent}% of ${record.status==="completed"?"completed":"planned"} steps`;
  meter.classList.toggle("indeterminate",percent===null&&!terminal);meter.classList.toggle("run-stopped",["failed","cancelled"].includes(record.status));if(percent===null){meter.removeAttribute("aria-valuenow");fill.style.width=terminal?"0%":"";}else{meter.setAttribute("aria-valuenow",String(percent));meter.setAttribute("aria-valuemin","0");meter.setAttribute("aria-valuemax","100");fill.style.width=`${percent}%`;}
  $("#run-progress-note").textContent=record.status==="completed"?"Run completed. These counts and elapsed time were reported by the server.":record.status==="cancelled"?"Stopped by your request. Completed responses remain saved; no later stages are started.":record.status==="stopping"?"Stop requested. An in-flight provider request may finish and may incur a charge. Waiting for the server to acknowledge the stop.":record.status==="failed"?"The run stopped after an error. Completed steps remain recorded.":"Counts come from actual stage events. The plan may change after routing or review; this is not a time-remaining estimate.";
}
function highlightLiveFlow(record) {
  const all=[...document.querySelectorAll("#flow-tree [data-step]"),$("#main-specialist-updates"),$("#live-flow-review")];
  for(const node of all){node.classList.remove("live-step-running","live-step-complete","live-step-failed");node.removeAttribute("data-live-status");}
  const active=runProgress.running && record && !["completed","failed","cancelled"].includes(record.status), terminal=record && ["completed","failed","cancelled"].includes(record.status);$("#live-flow-status").hidden=!active&&!terminal;
  if(!active&&!terminal){$("#live-flow-review").hidden=true;$("#flow-caption").textContent=state.run?`${runModeLabel(state.run.mode)} · ${historyConditionLabel(state.run.condition)}`:"Architecture preview";return;}
  $("#flow-caption").textContent=active?"Live execution · stage progress":"Recorded execution · stopped animating";$("#live-flow-status").textContent=active?"Highlighted steps reflect actual execution. Outputs below remain the previous saved result until this run is saved.":record.status==="completed"?"Execution completed. Highlights come from the recorded stage statuses.":state.run?"Execution stopped. Finished and failed stage markers remain visible; no later stage is running. Earlier saved answers remain separate.":"Execution stopped. Finished markers refer to the incomplete trace. No completed diagnosis is produced by these partial outputs.";
  const nodesFor=(stage,actor)=>{
    if(stage==="specialist_baselines")return [$("#main-specialist-updates")];
    if(stage==="coordinate"){const candidates=all.filter(node=>String(node.dataset?.step||"").startsWith("coordinator-"));return candidates.filter(node=>node.dataset.actor===actor || (/astra/i.test(actor||"")&&/astra/i.test(node.dataset.actor||"")) || (/fable/i.test(actor||"")&&/fable/i.test(node.dataset.actor||"")));}
    if(String(stage).startsWith("final_review")){ $("#live-flow-review").hidden=false;$("#live-flow-review-status").textContent=`${humanize(stage)} · ${actor||"actor not recorded"}`;return [$("#live-flow-review")];}
    const id=String(stage).startsWith("specialist:")?"specialist-"+String(stage).slice(11):({synthesize:"synthesis",score:"jev",encode:"encoding",bayesian:"bayesian",decode:"decoding",decode_revision:"decoding"})[stage];
    return id?all.filter(node=>node.dataset?.step===id):[];
  };
  for(const stage of Array.isArray(record.stages)?record.stages:[]){const css=["failed","error","rejected"].includes(stage.status)?"live-step-failed":["completed","computed","unavailable","accepted","skipped","loaded"].includes(stage.status)?"live-step-complete":active?"live-step-running":null;if(!css)continue;for(const node of nodesFor(stage.stage,stage.actor)){node.classList.remove("live-step-running","live-step-complete","live-step-failed");node.classList.add(css);node.setAttribute("data-live-status",stage.status);}}
  const current=(record.stages||[]).find(stage=>stage.stage===record.current_stage&&stage.actor===record.current_actor);
  if(active&&(!current||["running","started","queued"].includes(current.status)))for(const node of nodesFor(record.current_stage,record.current_actor)){node.classList.remove("live-step-complete","live-step-failed");node.classList.add("live-step-running");node.setAttribute("data-live-status","running");}
}
function pauseRunProgress() {clearTimeout(runProgress.timer);runProgress.timer=null;runProgress.controller?.abort();runProgress.controller=null;}
async function pollRunProgress(id) {
  if(!runProgress.running||runProgress.id!==id||state.page!=="workspace")return;
  const controller=new AbortController();runProgress.controller=controller;
  try{const response=await fetch(`/api/progress/${encodeURIComponent(id)}`,{signal:controller.signal,cache:"no-store"});if(response.ok){const record=await response.json();if(runProgress.id===id&&runProgress.running){renderRunProgress(record);if(["completed","failed","cancelled"].includes(record.status)){runProgress.running=false;if(!runProgress.serverAcknowledged&&!runProgress.responsePending){$("#run-failure-title").textContent=record.status==="completed"?"Run completed on the server":record.status==="cancelled"?"Run stopped":"Run failed on the server";$("#run-failure-reason").textContent="The original connection was interrupted. Open History to inspect this attempt’s saved result; no retry was submitted.";}if(!runProgress.responsePending){if(runProgress.lastAttempt?.kind==="linked")setCaseBusy(false,$("#case-action-status").textContent);else setBusy(false);}return;}}}}
  catch(error){if(error.name!=="AbortError"&&runProgress.id===id)$("#run-progress-note").textContent="Progress updates are temporarily unavailable. The submitted run may still be working.";}
  finally{if(runProgress.controller===controller)runProgress.controller=null;if(runProgress.running&&runProgress.id===id&&state.page==="workspace")runProgress.timer=setTimeout(()=>pollRunProgress(id),1000);}
}
function startRunProgress() {pauseRunProgress();const id=crypto.randomUUID();runProgress.id=id;runProgress.running=true;runProgress.stopRequested=false;runProgress.stopAcknowledged=false;runProgress.responsePending=true;runProgress.pending=true;runProgress.uncertain=false;runProgress.serverAcknowledged=false;runProgress.partial=null;runProgress.cancelled=false;$("#run-failure-panel").hidden=true;renderRunProgress({status:"queued",current_stage:"Request submitted · waiting for server progress",completed_steps:null,total_steps:null,elapsed_seconds:null,percent:null});pollRunProgress(id);return id;}
async function finishRunProgress(success) {
  const id=runProgress.id;if(!id)return;runProgress.responsePending=false;runProgress.running=false;pauseRunProgress();
  if(success)runProgress.serverAcknowledged=true;
  let finalRecord=null;
  if(state.page==="workspace"){
    const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),2500);runProgress.controller=controller;
    try{const response=await fetch(`/api/progress/${encodeURIComponent(id)}`,{signal:controller.signal,cache:"no-store"});if(response.ok)finalRecord=await response.json();}catch(_){}finally{clearTimeout(timeout);if(runProgress.controller===controller)runProgress.controller=null;}
  }
  if(runProgress.id!==id)return;
  if(finalRecord){renderRunProgress(finalRecord);runProgress.pending=!["completed","failed","cancelled"].includes(finalRecord.status);}
  else runProgress.pending=!runProgress.serverAcknowledged;
  if(runProgress.pending){
    runProgress.running=true;runProgress.uncertain=!runProgress.serverAcknowledged;$("#refresh-active-progress").hidden=false;$("#stop-active-run").disabled=runProgress.stopRequested;
    $("#run-progress-stage").textContent=runProgress.stopRequested?"Stopping · awaiting server acknowledgement":"Connection interrupted · run may still be working";
    $("#run-progress-note").textContent="No retry was submitted. New runs remain blocked until a terminal server status is confirmed. Refresh progress or request Stop run.";
    pollRunProgress(id);
  }else if(!finalRecord){
    highlightLiveFlow(null);$("#run-progress-stage").textContent=runProgress.cancelled?"Stopped by user":success?"Run completed":"Run failed";$("#run-progress-percent").textContent=success?"Completed · final step total unavailable":runProgress.cancelled?"Stopped · final step total unavailable":"Failed · final step total unavailable";$("#run-progress-meter").classList.remove("indeterminate");$("#run-progress-meter").classList.toggle("run-stopped",!success);$("#stop-active-run").disabled=true;$("#run-progress-note").textContent="The request has ended. Final progress totals were unavailable; the displayed counts are the last server report.";
  }
  $("#retry-same-input").disabled=runProgress.pending||!runProgress.lastAttempt;$("#start-new-case").disabled=runProgress.pending;
}
function progressPageChanged(page) {if(page!=="workspace"){pauseRunProgress();}else if(runProgress.running&&runProgress.id&&!runProgress.controller&&!runProgress.timer)pollRunProgress(runProgress.id);}

async function requestRunStop() {
  if(!runProgress.id||!runProgress.running||runProgress.stopRequested)return;
  runProgress.stopRequested=true;$("#stop-active-run").disabled=true;$("#stop-active-run").textContent="Stopping…";
  $("#run-progress-note").textContent="Sending your stop request. A request already in progress may still finish and incur a charge.";
  try{const response=await api(`/api/progress/${encodeURIComponent(runProgress.id)}/stop`,{method:"POST",body:"{}"});renderRunProgress(response);}
  catch(_){runProgress.stopRequested=false;$("#stop-active-run").disabled=false;$("#stop-active-run").textContent="Stop run";$("#run-progress-note").textContent="The stop request was not acknowledged. The run may still be working; you can try Stop run again.";}
}
function showRunFailure(error) {
  const partial=error.partial||{};runProgress.partial=error.partial||null;const cancelled=partial.status==="cancelled"||runProgress.last?.status==="cancelled";
  globalThis.TraceInspector?.updateCase(partial, runProgress.last, false);
  runProgress.cancelled=cancelled;runProgress.serverAcknowledged=cancelled||["failed","rejected","completed"].includes(partial.status)||Number.isInteger(error.httpStatus);if(cancelled)runProgress.stopAcknowledged=true;
  $("#run-failure-panel").hidden=false;$("#run-failure-title").textContent=cancelled?"Run stopped":runProgress.serverAcknowledged?"Run did not complete":"Connection interrupted";
  $("#run-failure-reason").textContent=cancelled?"You requested a stop. Completed responses were retained, and no further stages will be started.":!runProgress.serverAcknowledged?"The request connection was interrupted. The server may still be running this attempt; no automatic retry has been made.":error.message||"The server did not return a specific reason.";
  const events=listValue(partial.events),failed=events.filter(event=>["failed","error","cancelled","rejected","validation_error"].includes(event.status)).at(-1)||events.at(-1);
  $("#run-failure-stage").textContent=failed?`Last recorded stage: ${humanize(failed.stage)}${failed.actor?` · ${failed.actor}`:""}. Status: ${humanize(failed.status)}.`:runProgress.last?.current_stage?`Last progress stage: ${humanize(runProgress.last.current_stage)}.`:"The failing stage was not recorded.";
  $("#run-failure-preserved").textContent=state.run?"The tree and answer cards still show the previous saved run; they are not a result from this attempt.":"No completed answer is available from this attempt. Any partial responses remain in the saved record.";
  $("#retry-same-input").disabled=!runProgress.lastAttempt;
  $("#run-progress-meter").classList.remove("indeterminate");$("#run-progress-meter").classList.add("run-stopped");
  if(runProgress.serverAcknowledged){$("#run-progress-percent").textContent=cancelled?"Stopped by user":"Run failed";runProgress.running=false;pauseRunProgress();$("#stop-active-run").disabled=true;if(!state.run)renderTree();highlightLiveFlow({...runProgress.last,status:cancelled?"cancelled":"failed",stages:events.map(event=>({stage:event.stage,actor:event.actor,status:event.status}))});}
}
async function reviewRetryInput() {
  if(state.busy||state.caseBusy||state.historyBusy||!runProgress.lastAttempt)return;
  const attempt=runProgress.lastAttempt;navigatePage("workspace");
  if(attempt.kind==="linked"){
    try{if(state.caseRecord?.case_id!==attempt.caseId)loadCaseRecord(await api(`/api/cases/${encodeURIComponent(attempt.caseId)}`));$("#workflow-mode").value="linked";switchWorkflow();const evidence=attempt.evidence[0]||{};$("#case-new-evidence").value=evidence.text||"";$("#case-evidence-source").value=evidence.source||"";$("#case-evidence-uncertainty").value=evidence.uncertainty||"";$("#case-new-evidence").focus();renderCaseControls();}catch(_){$("#run-retry-guidance").textContent="The prior case could not be reopened. Open it from History before retrying.";return;}
  }else{
    $("#workflow-mode").value="standalone";switchWorkflow();const payload=attempt.payload;$( `input[name=mode][value=${payload.mode}]`).checked=true;switchMode();$("#narrative").value=payload.narrative;$( `input[name=condition][value=${payload.condition}]`).checked=true;$("#history-list").replaceChildren();for(const report of payload.historical_reports||[])addHistory(report);$("#admitted-model").value=payload.admitted_model?JSON.stringify(payload.admitted_model,null,2):"";if(payload.task)restoreWorkspaceTask(payload.task);updateHistoryVisibility();$("#narrative").focus();
  }
  $("#run-retry-guidance").textContent="The same input is restored for review. Press its submit button when ready; live submission makes a new paid model request.";
}
function prepareNewCase() {if(state.busy||state.caseBusy||state.historyBusy)return;navigatePage("workspace");$("#workflow-mode").value="linked";switchWorkflow();const field=$("#new-case-label");field.closest("details").open=true;field.focus();$("#run-retry-guidance").textContent="Enter a new case label and choose its setup. No case or model request has been created yet.";}

function renderCaseMemory() {
  const target=$("#case-memory-node");target.replaceChildren();const context=caseContext();target.append(el("strong","","Case memory"));
  if(!context){target.append(el("p","",state.workflow==="history"?"Saved run opened read-only. No new execution or case update.":state.workflow==="linked"?"Start or open a case to retain evidence across stages.":"Standalone run — no linked case memory."));return;}
  target.append(el("span","case-memory-label",context.record.label || "Linked case"));
  if(!context.stage){target.append(el("p","","Case created. No evidence stage has been submitted yet."));return;}
  target.append(el("p","",`Stage ${context.index+1} of ${context.stages.length} · ${listValue(context.stage.submitted_evidence).length} new observations · ${listValue(context.stage.cumulative_evidence).length} retained observations.`));
  target.append(el("small","",context.previous?`Earlier state: stage ${context.stages.indexOf(context.previous)+1}.` : "Earlier state: the recorded case baseline."));
  const details=el("details","case-memory-evidence");details.append(el("summary","","See retained evidence"));const ul=el("ul");for(const item of listValue(context.stage.cumulative_evidence)){const li=el("li");li.append(el("span","",item.text || "Observation text not supplied"));if(item.source)li.append(el("small","",`Source: ${stringValue(item.source)}`));if(item.uncertainty)li.append(el("small","",`Uncertainty: ${stringValue(item.uncertainty)}`));ul.append(li);}details.append(ul);target.append(details);
  target.append(el("small","case-memory-boundary","This is memory within the current case. Historical reports remain a separate input."));
}
async function api(path, options={}) {
  const response = await fetch(path, {...options, headers:{"Content-Type":"application/json",...(options.headers || {})}});
  let data;
  try {data=await response.json();} catch {throw new Error(`The local server returned an unreadable response (${response.status}).`);}
  if (!response.ok || data.error) {const error=new Error(stringValue(data.error || `Request failed (${response.status}).`));error.partial=data.partial;error.httpStatus=response.status;throw error;}
  return data;
}

function flowNode(id,title,subtitle,kind="",icon="",meta="") {
  const button=el("button",`flow-node ${kind}`);button.type="button";button.dataset.step=id;
  if(icon) button.append(el("span","node-stage",icon));
  const copy=el("div");copy.append(el("strong","",title));if(subtitle)copy.append(el("small","",subtitle));button.append(copy);
  if(meta)button.append(el("span","node-meta",meta));
  else if(!kind.includes("specialist"))button.append(el("span","node-arrow","↗"));
  const help={synthesis:"Astra combines specialist findings into candidate statements. This synthesis still needs evidence checking.",jev:"Jev ranks every candidate. Forwarding is shown separately and does not verify a statement or turn its score into a Bayesian probability.",encoding:"Astra maps the forwarded ranked candidates to variables and evidence allowed by the defined Bayesian model. It must not treat ranking as verification.",bayesian:"The network calculates from its recorded variables, relationships, and probability tables. It cannot supply missing model parameters.",decoding:"Astra explains the saved numerical result in plain English without changing its values.",comparison:"Compare saved evidence, specialist changes, and English answers before and after inference."}[id];
  if(help)window.HelpUI?.describe(button,help);else if(id==="specialist-general")window.HelpUI?.describe(button,"The general agent reads every narrative without a domain-specific lens, alongside the selected specialists.");else if(id.startsWith("specialist-"))window.HelpUI?.describe(button,`${title} examines the evidence from its specialist perspective. Its hypotheses are distinct from observations.`);else if(id.startsWith("coordinator-"))window.HelpUI?.describe(button,"One of two coordinators selects relevant specialists. Both routing decisions are retained; the general agent is always included.");
  button.addEventListener("click",()=>inspect(id));
  return button;
}
function renderTree() {
  state.mainNetworkObserver?.disconnect();state.whyNetworkObserver?.disconnect();state.mainNetwork=null;state.whyNetwork=null;
  const run=state.run || runProgress.partial;
  renderCaseMemory();
  const coordinators=state.config?.models?.coordinators || ["Fable","Astra"];
  const decisions=run?.routing?.decisions || [];
  $("#coordinator-nodes").replaceChildren(...coordinators.map((actor,i)=>{
    const decision=decisions[i];
    const button=flowNode(`coordinator-${i}`,actorName(actor,`Coordinator ${i+1}`),decision?`${listValue(decision.roles).filter(id=>id!=="general").length} specialist perspectives selected`:`Coordinator ${i+1} · route the narrative`,"coordinator-node");button.dataset.actor=actorName(actor,`Coordinator ${i+1}`);return button;
  }));
  const selected=new Set(run?.routing?.selected_roles || []);
  const updateBadge=(role)=>{const update=listValue(run?.specialist_updates).find(item=>item.role===role);return update?humanize(update.status):"Selected";};
  const specialists=roleList().map(role=>{
    const active=selected.has(role.id);
    const node=flowNode(`specialist-${role.id}`,role.label,run?(active?updateBadge(role.id):"Unselected"):"Available",`specialist-node ${run?(active?"selected":"unselected"):""}`);
    window.HelpUI?.describe(node,`${role.perspective || role.label}. Reported observations and possible explanations remain separate.`);return node;
  });
  const missingSavedGeneral=state.workflow==="history"&&historyIsPartial(run,state.historyView?.metadata)&&!listValue(run?.assessments).some(item=>item.role==="general");
  specialists.push(flowNode("specialist-general","General perspective",missingSavedGeneral?"Always required · no output recorded":run?`Always included · ${updateBadge("general")}`:"Always receives the narrative","specialist-node general-node selected"));
  $("#specialist-nodes").replaceChildren(...specialists);
  renderMainSpecialistUpdates();
  $("#pipeline-nodes").replaceChildren(...pipeline.map(step=>{
    if(step.id==="bayesian")return renderMainBayesianBranches();
    const modelKey=step.id === "decoding"?"decoder":step.id === "encoding"?"encoder":step.id;
    const configuredActor=state.config?.models?.[modelKey] || (["synthesis","encoding","decoding"].includes(step.id)?state.config?.models?.astra:null);
    const actor=actorName(configuredActor,step.actor);
    let meta=actor;
    if(run && step.id==="synthesis")meta=`${run.synthesis?.candidates?.length || 0} candidates · ${actor}`;
    if(run && step.id==="jev")meta=`${run.rankings?.length || 0} estimates · Jev`;
    if(run && step.id==="bayesian")meta=humanize(run.bayesian?.status || "unavailable");
    const title=step.id==="encoding"&&run?(run.candidate_handoff?.mode==="all_ranked_candidates"?"Encode all ranked candidates":"Encode forwarded candidates"):step.title;
    const node=flowNode(step.id,title,step.subtitle,"pipeline-node",step.icon,meta);
    if(step.id!=="jev")return node;
    const wrapper=el("div","main-jev-step");wrapper.append(node,renderMainJevScores());return wrapper;
  }));
  layoutMainBayesianNetwork();
  layoutWhyNetwork();
  if(state.mainNetwork && typeof ResizeObserver!=="undefined"){
    state.mainNetworkObserver=new ResizeObserver(entries=>{const width=Math.floor(entries[0]?.contentRect.width || 0);if(width>0&&Math.abs(width-(state.mainNetworkWidth || 0))>1)layoutMainBayesianNetwork();});
    state.mainNetworkObserver.observe(state.mainNetwork.viewport);
  }
  if(state.whyNetwork && typeof ResizeObserver!=="undefined"){
    state.whyNetworkObserver=new ResizeObserver(entries=>{const width=Math.floor(entries[0]?.contentRect.width || 0);if(width>0&&Math.abs(width-(state.whyNetworkWidth || 0))>1)layoutWhyNetwork();});
    state.whyNetworkObserver.observe(state.whyNetwork.viewport);
  }
  if(state.inspected)document.querySelector(`[data-step="${state.inspected}"]`)?.classList.add("is-inspected");
  renderMainCaseDecision();
  renderOutcomeSummary();
  highlightLiveFlow(runProgress.running?runProgress.last:null);
  globalThis.TraceInspector?.updateCase(runProgress.running ? (runProgress.partial || {}) : (run || {}), runProgress.running ? runProgress.last : null, !runProgress.running && !!state.run);
}

function derivedOutcomes(run) {
  if (!run) return {diagnosis:{status:"unavailable",label:"Awaiting evidence",observations:[],candidates:[],statements:[],probabilities:{},basis:"Submit or open a saved run to inspect its recorded diagnosis."},prognosis:{status:"unavailable",label:"Awaiting evidence",statements:[],probabilities:{},basis:"A forecast appears only when a run includes a future-outcome model and time horizon."}};
  const saved=run.outcomes || run.output_contract;
  if(saved?.diagnosis && saved?.prognosis)return saved;
  const observations=[...new Set(listValue(run.assessments).flatMap(a=>listValue(a.observations)).filter(v=>typeof v==="string"))];
  const candidates=listValue(run.rankings).map(c=>({id:c.id,statement:c.statement,jev_estimate:c.score,status:"tentative_statement",evidence:listValue(c.evidence)}));
  const bn=run.bayesian || run.inference || {}, probabilities=bn.status==="computed"?Object.fromEntries(Object.entries(bn.posterior || {}).filter(([,v])=>typeof v==="number" && Number.isFinite(v))):{};
  const predictions=run.inference?.predictions || run.bayesian?.predictions || {}, hasForecast=typeof predictions.future_low_voltage_probability==="number" && Number.isFinite(predictions.horizon_seconds);
  return {diagnosis:{status:Object.keys(probabilities).length?"computed":candidates.length?"tentative":"unavailable",label:Object.keys(probabilities).length?"Model-based diagnosis":candidates.length?"Tentative explanations":"Diagnosis unavailable",observations,candidates,statements:[],probabilities,basis:Object.keys(probabilities).length?`Saved Bayesian model: ${bn.model_id || "ID not recorded"}. Parameter source: ${stringValue(bn.parameters_source || "Not recorded")}. These state probabilities depend on that model.`:"Jev scores rank candidate statements; they do not verify a diagnosis or replace Bayesian probabilities.",limitations:run.mode==="demo"?["Invented demonstration; the diagnosis parameters and agent estimates are illustrative."]:[]},prognosis:{status:hasForecast?"computed":"unavailable",label:hasForecast?"Model-based future prediction":"Prognosis not yet computed",statements:hasForecast?["Future low-voltage event under the saved model."]:[],probabilities:hasForecast?{future_low_voltage:predictions.future_low_voltage_probability}:{},horizon:hasForecast?{seconds:predictions.horizon_seconds,origin:"after the current observation stage"}:null,basis:hasForecast?`Saved forecast from model ${bn.model_id || "ID not recorded"}.`:"This saved run has no explicit future-outcome calculation with a time horizon. A possible cause or present low-voltage state is not a prognosis.",limitations:hasForecast?[]:["A defined future event, time horizon, and supported transition or forecast model are required."]}};
}
function outcomePercent(value) {return typeof value!=="number" || !Number.isFinite(value)?"Unavailable":value>0&&value<0.0001?"<0.01%":value<1&&value>0.9999?">99.99%":`${(value*100).toFixed(2)}%`;}
function outcomeList(target, values) {const items=listValue(values).filter(v=>typeof v==="string" && v);if(!items.length)return;const ul=el("ul","outcome-list");for(const item of items)ul.append(el("li","",item));target.append(ul);}
function renderOutcomeCard(target, record, kind) {
  target.replaceChildren();
  if(kind==="diagnosis"){
    if(listValue(record.observations).length){target.append(el("h4","","Reported observations"));outcomeList(target,record.observations);}
    const candidates=listValue(record.candidates);
    if(candidates.length){target.append(el("h4","","Assessed statements · not confirmed causes"));const list=el("ol","outcome-candidates");for(const candidate of candidates){const li=el("li");li.append(el("p","",candidate.statement || "No statement recorded"));const estimate=candidate.jev_estimate ?? candidate.score;if(typeof estimate==="number" && Number.isFinite(estimate))li.append(el("span","outcome-estimate",`Jev estimate: ${scoreText(estimate)} · not a Bayesian probability`));list.append(li);}target.append(list);}
    else outcomeList(target,record.statements);
  }else{
    outcomeList(target,record.statements);
    if(record.status!=="computed")target.append(el("p","outcome-unavailable","Prognosis not yet computed."));
    if(record.horizon && Number.isFinite(record.horizon.seconds))target.append(el("p","outcome-horizon",`Forecast horizon: ${record.horizon.seconds} seconds${record.horizon.origin?` · ${record.horizon.origin}`:""}.`));
  }
  const probabilities=Object.entries(record.probabilities || {}).filter(([,v])=>typeof v==="number" && Number.isFinite(v));
  if(probabilities.length){target.append(el("h4","",kind==="diagnosis"?"Bayesian model-state probabilities":"Future-event probabilities"));const list=el("div","outcome-probabilities");for(const [name,value] of probabilities){const row=el("div","outcome-probability");row.append(el("span","",humanize(name)),el("strong","",outcomePercent(value)));list.append(row);}target.append(list);}
  if(record.basis)target.append(el("p","provenance-line",record.basis));
  if(listValue(record.limitations).length){const details=el("details","outcome-limitations");details.append(el("summary","","Limitations and missing information"));outcomeList(details,record.limitations);target.append(details);}
}
function renderOutcomeSummary() {
  const outcomes=derivedOutcomes(state.run),main=$("#main-outcome-summary");main.replaceChildren();
  const heading=el("div","main-outcome-heading");heading.append(el("h3","","Diagnosis & prognosis"));const link=el("button","text-button","Read full outputs ↓");link.type="button";link.addEventListener("click",()=>$("#outcome-section").scrollIntoView({behavior:"smooth",block:"start"}));heading.append(link);main.append(heading);
  const pair=el("div","main-outcome-pair");for(const kind of ["diagnosis","prognosis"]){const record=outcomes[kind],card=el("article","main-outcome-card");card.append(el("h4","",kind==="diagnosis"?"Diagnosis · current explanation":"Prognosis · future outcome"),el("strong","",record.label || humanize(record.status)));const first=listValue(record.statements).find(x=>typeof x==="string") || listValue(record.candidates)[0]?.statement;card.append(el("p","",first || record.basis || "No output recorded."));pair.append(card);}main.append(pair);
  $("#diagnosis-status").textContent=outcomes.diagnosis.label || humanize(outcomes.diagnosis.status);$("#prognosis-status").textContent=outcomes.prognosis.label || humanize(outcomes.prognosis.status);
  renderOutcomeCard($("#diagnosis-content"),outcomes.diagnosis,"diagnosis");renderOutcomeCard($("#prognosis-content"),outcomes.prognosis,"prognosis");
}

function renderMainCaseDecision() {
  const target=$("#main-case-decision"),context=caseContext();target.replaceChildren();target.hidden=!context?.stage;if(!context?.stage)return;
  const comparison=context.stage.comparison,previous=comparison?.previous_decision,updated=comparison?.updated_decision || context.stage.decision;
  const status=previous?.status==="computed"&&updated?.status==="computed"?(comparison.action_changed===true?"Decision changed":comparison.action_changed===false?"Decision unchanged":"Decision comparison unavailable"):"Decision unavailable";
  const connector=el("div","flow-connector");const button=el("button","flow-node main-case-decision-node");button.type="button";const copy=el("div");copy.append(el("strong","","Previous → updated decision"),el("small","",status));
  if(comparison?.summary)copy.append(el("span","main-decision-summary",comparison.summary));button.append(copy);button.addEventListener("click",()=>$("#case-decision-section").scrollIntoView({behavior:"smooth",block:"start"}));target.append(connector,button);
}

function renderMainSpecialistUpdates() {
  const target=$("#main-specialist-updates");target.replaceChildren();
  target.append(el("h3","main-stage-title","P3: specialist state update"),el("p","main-stage-caption","Recorded changes from the current observations. A qualitative update is not a solved inverse model."));
  if(!state.run){const partial=runProgress.partial;target.append(el("p","main-stage-placeholder",partial?`${listValue(partial.assessments).length} specialist assessment(s) retained in the incomplete trace. No completed diagnosis is being displayed.`:"Run a narrative to see each selected agent’s before → after state."));return;}
  const updates=listValue(state.run.specialist_updates);const roles=[...new Set([...listValue(state.run.routing?.selected_roles),...updates.map(update=>update.role)])];
  const routed=Array.isArray(state.run.routing?.selected_roles)?new Set(state.run.routing.selected_roles):null;
  const grid=el("div","main-update-grid");
  for(const role of roles){const update=updates.find(item=>item.role===role);const button=el("button","main-update-card");button.type="button";button.append(el("strong","",roleName(role)));
    if(!update)button.append(el("span","main-update-value","Before/after state not recorded."));
    else{
      const retained=(routed&&!routed.has(role))||["carried_forward","unselected","retained"].includes(update.status);
      if(retained){button.classList.add("retained-update-card");button.append(el("span","main-update-value","State retained · not routed"));}
      else if(update.status==="unchanged")button.append(el("span","main-update-value","State unchanged"));
      const beforeNumbers=update.before?.numerical;const prior=caseContext()&&typeof beforeNumbers?.posterior==="number"?beforeNumbers.posterior:beforeNumbers?.prior,posterior=update.after?.numerical?.posterior;
      const hasPrior=typeof prior==="number"&&Number.isFinite(prior),hasPosterior=typeof posterior==="number"&&Number.isFinite(posterior);
      if(hasPrior||hasPosterior){button.append(el("span","main-update-value",`${caseContext()?"Earlier":"Prior"} ${hasPrior?probabilityText(prior):"not recorded"} → ${retained||update.status==="unchanged"?"current":caseContext()?"updated":"posterior"} ${hasPosterior?probabilityText(posterior):"unavailable"}`));const numerical=update.after?.numerical || update.before?.numerical;if(numerical?.target)button.append(el("span","main-update-target",humanize(numerical.target)));}
      else if(!retained&&update.status!=="unchanged")button.append(el("span","main-update-value","Qualitative evidence update"));
      const change=listValue(update.changes)[0];
      if(retained)button.append(el("span","main-update-change","No new specialist call for this stage."));
      else if(change)button.append(el("span","main-update-change",stringValue(change)));
      else if(update.before&&update.after)button.append(el("span","main-update-change",`Observations ${listValue(update.before.observations).length} → ${listValue(update.after.observations).length}; hypotheses ${listValue(update.before.hypotheses).length} → ${listValue(update.after.hypotheses).length}.`));
    }
    button.addEventListener("click",()=>showSpecialistUpdate(role));grid.append(button);
  }
  if(!roles.length)grid.append(el("p","main-stage-placeholder","No selected-agent update records were returned."));target.append(grid);
}

function renderMainJevScores() {
  const section=el("div","main-jev-scores");
  const recorded=state.run || runProgress.partial;
  if(!recorded){section.append(el("p","main-stage-placeholder","Run a narrative to calculate Jev estimates."));return section;}
  if(!state.run)section.append(el("p","main-incomplete-note","INCOMPLETE ATTEMPT · These are retained ranking outputs, not a completed diagnosis."));
  const selected=listValue(recorded.selected),handoff=recorded.candidate_handoff;
  const ranked=[...listValue(recorded.rankings)].sort((a,b)=>{const x=typeof a.score==="number"&&Number.isFinite(a.score)?a.score:-Infinity,y=typeof b.score==="number"&&Number.isFinite(b.score)?b.score:-Infinity;return y-x||String(a.id||"").localeCompare(String(b.id||""));});
  const forwardedIds=new Set(Array.isArray(handoff?.forwarded_ids)?handoff.forwarded_ids:selected.map(item=>item.id));
  const forwardedCount=Number.isInteger(handoff?.forwarded_count)?handoff.forwarded_count:Array.isArray(recorded.selected)?selected.length:null;
  const countText=handoff?`${handoff.ranked_count??ranked.length} ranked / ${forwardedCount??"unrecorded"} forwarded`:`${ranked.length} ranked / ${forwardedCount??"unrecorded"} selected in this saved record`;
  section.append(el("p","main-probability-label",countText),el("p","main-score-note",handoff?.mode==="all_ranked_candidates"?"Every ranked candidate is forwarded in this run, including low or zero estimates.":"This saved run keeps its original handoff. The current forward-all policy is not applied retroactively."));
  if(!ranked.length)section.append(el("p","main-stage-placeholder",!state.run?"No ranking values were retained in this incomplete trace. A finished-stage marker does not imply usable scores.":"No Jev estimates were returned."));
  ranked.forEach((item,index)=>{const row=el("div","main-jev-result"),copy=el("div");copy.append(el("p","",`${index+1}. ${item.statement || item.id || "Statement not recorded"}`),el("small","main-handoff-label",forwardedIds.has(item.id)?handoff?"Forwarded":"Selected in saved record":forwardedCount===null?"Handoff not recorded":"Retained in ranking only"));row.append(copy,el("strong","",scoreText(item.score)));section.append(row);});
  section.append(el("p","main-score-note","Jev estimates rank statements; they do not verify them and are separate from Bayesian posterior probabilities."));return section;
}

function causeLikelihoods(graph,cause,stateId) {
  const output=[];
  for(const node of listValue(graph.nodes)){
    if(node.observed_state===null||node.observed_state===undefined||!listValue(node.parents).includes(cause.id))continue;
    if(listValue(node.parents).length!==1){output.push({label:node.label || humanize(node.id),unavailable:true});continue;}
    const row=listValue(node.cpt).find(item=>item&&typeof item==="object"&&Object.keys(item.when || {}).length===1&&item.when[cause.id]===stateId);
    const value=row?.probabilities?.[node.observed_state];
    if(typeof value!=="number"||!Number.isFinite(value)){output.push({label:node.label || humanize(node.id),unavailable:true});continue;}
    output.push({label:`${node.label || humanize(node.id)} = ${networkStateLabel(node,node.observed_state)}`,value});
  }
  return output;
}

function renderMainBayesianBranches() {
  const section=el("section","main-bn-tree main-reasoning-section");section.dataset.step="bayesian";
  const tabs=el("div","main-reasoning-tabs");tabs.setAttribute("role","tablist");tabs.setAttribute("aria-label","Explanation and calculated model views");
  const whyTab=el("button","main-reasoning-tab","Why could this happen?");const calculatedTab=el("button","main-reasoning-tab","Calculated model");
  for(const button of [whyTab,calculatedTab]){button.type="button";button.setAttribute("role","tab");}whyTab.id="why-view-tab";calculatedTab.id="calculated-view-tab";whyTab.setAttribute("aria-controls","why-view-panel");calculatedTab.setAttribute("aria-controls","calculated-view-panel");tabs.append(whyTab,calculatedTab);section.append(tabs);
  const why=renderWhyProposalView();const calculated=renderCalculatedModelContents();why.id="why-view-panel";calculated.id="calculated-view-panel";why.setAttribute("role","tabpanel");calculated.setAttribute("role","tabpanel");why.setAttribute("aria-labelledby","why-view-tab");calculated.setAttribute("aria-labelledby","calculated-view-tab");section.append(why,calculated);
  const activate=(view)=>{state.mainReasoningView=view;why.hidden=view!=="why";calculated.hidden=view!=="calculated";whyTab.setAttribute("aria-selected",String(view==="why"));calculatedTab.setAttribute("aria-selected",String(view==="calculated"));whyTab.tabIndex=view==="why"?0:-1;calculatedTab.tabIndex=view==="calculated"?0:-1;if(view==="why")layoutWhyNetwork();else layoutMainBayesianNetwork();};
  whyTab.addEventListener("click",()=>activate("why"));calculatedTab.addEventListener("click",()=>activate("calculated"));
  tabs.addEventListener("keydown",event=>{if(["ArrowLeft","ArrowRight"].includes(event.key)){event.preventDefault();const next=state.mainReasoningView==="why"?"calculated":"why";activate(next);(next==="why"?whyTab:calculatedTab).focus();}});
  activate(state.mainReasoningView || "why");return section;
}

function renderCalculatedModelContents() {
  const section=el("section","calculated-model-view");
  const heading=el("div","main-bn-heading");heading.append(el("h3","","Bayesian model network"));window.HelpUI?.add(heading.firstElementChild,"A probability calculation needs explicit variables, relationships, and supported parameters. Missing parameters remain unavailable.","Bayesian network");const expand=el("button","text-button","Inspect full network");expand.type="button";expand.addEventListener("click",showNetwork);heading.append(expand);section.append(heading);
  section.append(el("p","main-stage-caption","Arrows show model dependencies. The highlight shows jointly selected states, not a safest action or a chronological path."));
  if(!state.run){section.append(el("div","main-oval-placeholder",runProgress.partial?`Incomplete attempt · Bayesian status: ${humanize(runProgress.partial.bayesian?.status || "not recorded")}. Inspect the retained trace; this is not a completed decoded result.`:"Run a narrative to calculate the network and its supported scenario."));return section;}
  const graph=state.run.bayesian?.graph,nodes=listValue(graph?.nodes),edges=listValue(graph?.edges);
  if(!nodes.length){section.append(el("p","main-stage-placeholder",state.run.bayesian?.reason || "A Bayesian network is unavailable for this run. No substitute nodes or probabilities were generated."));return section;}
  const scenario=graph.most_likely_scenario;
  const supported=scenario?.status==="computed"&&typeof scenario.posterior_probability==="number"&&Number.isFinite(scenario.posterior_probability)&&nodes.every(node=>listValue(node.states).some(value=>networkStateId(value)===scenario.states?.[node.id]));
  const scenarioBox=el("div",`main-joint-scenario${supported?" supported":""}`);
  scenarioBox.append(el("strong","","Most likely supported scenario"));
  if(supported){scenarioBox.append(el("span","main-joint-probability",`P(complete assignment | evidence) = ${probabilityText(scenario.posterior_probability)}`));if(scenario.tie_count>1)scenarioBox.append(el("small","",`Showing one of ${scenario.tie_count} equally likely joint scenarios.`));}
  else scenarioBox.append(el("span","","Joint scenario not available. No marginal maximum has been substituted."));
  scenarioBox.append(el("small","","This joint conditional probability is separate from each node’s marginal probabilities and from Jev estimates."));section.append(scenarioBox);
  section.append(el("p","main-network-legend",`Each oval is a model variable. Every state shows ${caseContext()?"earlier → updated":"marginal prior → posterior"}. Green marks the returned joint scenario.`));
  const viewport=el("div","main-model-viewport");const canvas=el("div","main-model-canvas");viewport.append(canvas);section.append(viewport);
  state.mainNetwork={section,viewport,canvas,graph,nodes,edges,scenario:supported?scenario:null};
  if(!nodes.some(node=>/outcome|future|prognos|intermediate/i.test(node.kind || "")))section.append(el("p","main-score-note","This model has no intermediate-event or future-outcome variables yet."));
  if(state.run.shared_inverse_receipt)section.append(el("p","main-score-note","The specialist update and this network reuse one inference result; they are not independent confirmations or a second update."));
  if(state.run.mode==="demo")section.append(el("p","main-score-note","Invented demonstration: these probabilities come from the toy model."));
  return section;
}

function renderWhyProposalView() {
  const panel=el("section","why-proposal-view");const heading=el("div","main-bn-heading");heading.append(el("h3","","Why could this happen?"));panel.append(heading);
  panel.append(el("p","main-stage-caption","Read downward to explore possible causes. Arrows point upward from proposed cause to effect. This explanation map is separate from the calculated Bayesian model."));
  if(!state.run){panel.append(el("p","main-stage-placeholder",runProgress.partial?"This attempt did not complete. Any proposed explanations are retained in its partial trace, separately from completed results.":"Submit a narrative to see its proposed explanation tree."));const button=el("button","secondary-button","Go to narrative input");button.type="button";button.addEventListener("click",()=>{$("#run-form").scrollIntoView({behavior:"smooth",block:"start"});$("#run-button").focus();});panel.append(button);return panel;}
  const graph=state.run.explanation_graph;const nodes=listValue(graph?.nodes),edges=listValue(graph?.edges),byId=new Map(nodes.map(node=>[node.id,node]));const roots=listValue(graph?.roots).filter(id=>byId.has(id));
  if(!nodes.length||!roots.length||byId.size!==nodes.length||edges.some(edge=>!byId.has(edge.source)||!byId.has(edge.target))){panel.append(el("p","main-stage-placeholder","No explanation graph was recorded for this run. Open Calculated model to inspect any available numerical result."));return panel;}
  const parents=new Map(nodes.map(node=>[node.id,edges.filter(edge=>edge.target===node.id).map(edge=>edge.source)]));
  if(state.whyRun!==state.run){state.whyRun=state.run;state.whyExpanded=new Set(roots);state.whySelected=roots[0];}
  const controls=el("div","why-controls");const expand=el("button","secondary-button","Expand all"),collapse=el("button","secondary-button","Collapse all");expand.type=collapse.type="button";const count=el("span","why-visible-count");count.setAttribute("aria-live","polite");controls.append(expand,collapse,count);panel.append(controls);
  const viewport=el("div","main-model-viewport why-model-viewport");const canvas=el("div","main-model-canvas why-model-canvas");canvas.id="why-model-canvas";viewport.append(canvas);panel.append(viewport);
  const detail=el("section","why-node-detail");detail.setAttribute("aria-live","polite");panel.append(detail);
  panel.append(el("p","main-score-note","All proposed-cause probabilities are unknown, not zero. This view does not select a highest-probability path."));
  if(graph.source)panel.append(el("p","main-score-note",`Source: ${stringValue(graph.source)}`));
  if(listValue(graph.limitations).length){const limitations=el("details","why-limitations");limitations.append(el("summary","","Explanation limits"),textList(graph.limitations,""));panel.append(limitations);}
  state.whyNetwork={panel,graph,nodes,edges,byId,roots,parents,viewport,canvas,detail,count,expand,collapse};
  expand.addEventListener("click",()=>{state.whyExpanded=new Set(nodes.map(node=>node.id));layoutWhyNetwork();});
  collapse.addEventListener("click",()=>{state.whyExpanded=new Set();state.whySelected=roots[0];layoutWhyNetwork();});
  return panel;
}

function visibleWhyNodes(view) {
  const visible=new Set(),queue=[...view.roots];
  while(queue.length){const id=queue.shift();if(visible.has(id))continue;visible.add(id);if(state.whyExpanded.has(id))queue.push(...(view.parents.get(id)||[]));}
  return visible;
}

function renderWhyNodeDetails(view,node) {
  view.detail.replaceChildren();if(!node)return;
  view.detail.append(el("span","why-detail-status",node.kind==="observation"?"Observed report":"Proposed explanation"),el("h4","",node.label || humanize(node.id)));
  view.detail.append(el("p","",node.explanation || "No explanation text was recorded."));
  view.detail.append(el("p","why-unknown-probability","Probability unknown — this explanation map does not calculate a probability for this node."));
  view.detail.append(namedBlock("Current-narrative evidence",textList(node.evidence,"No supporting current-narrative quotation was recorded.")));
  const related=view.edges.filter(edge=>edge.source===node.id||edge.target===node.id).map(edge=>`${view.byId.get(edge.source).label || edge.source} → ${view.byId.get(edge.target).label || edge.target}: ${edge.rationale || "No link rationale recorded."}`);
  if(related.length){const links=el("details","why-limitations");links.append(el("summary","","Proposed link explanations"),textList(related,""));view.detail.append(links);}
}

function layoutWhyNetwork() {
  const view=state.whyNetwork;if(!view)return;
  const width=Math.max(1,Math.floor(view.viewport.clientWidth || view.panel.clientWidth || $("#pipeline-nodes").clientWidth || 500));state.whyNetworkWidth=width;
  const visible=visibleWhyNodes(view);const nodes=view.nodes.filter(node=>visible.has(node.id));const edges=view.edges.filter(edge=>visible.has(edge.source)&&visible.has(edge.target)&&state.whyExpanded.has(edge.target));
  const reversed=edges.map(edge=>({source:edge.target,target:edge.source}));const layout=mainOvalLayout(nodes,reversed,width,{minimumWidth:120,maxColumns:2,nodeHeight:()=>170});
  view.canvas.replaceChildren();view.count.textContent=`${nodes.length} of ${view.nodes.length} nodes visible`;view.expand.disabled=view.nodes.every(node=>!view.parents.get(node.id).length||state.whyExpanded.has(node.id));view.collapse.disabled=state.whyExpanded.size===0;
  if(!layout){view.canvas.append(el("p","main-stage-placeholder","The proposed explanation links could not be drawn as an acyclic graph."));return;}
  view.canvas.style.width=`${width}px`;view.canvas.style.height=`${layout.height}px`;
  const svg=svgEl("svg",{width,height:layout.height,viewBox:`0 0 ${width} ${layout.height}`,class:"main-model-edges why-model-edges","aria-hidden":"true"});const defs=svgEl("defs");const marker=svgEl("marker",{id:"why-cause-arrow",markerWidth:8,markerHeight:8,refX:7,refY:4,orient:"auto",markerUnits:"strokeWidth"});marker.append(svgEl("path",{d:"M 0 0 L 7 4 L 0 8 z",fill:"#a18e71"}));defs.append(marker);svg.append(defs);
  for(const edge of edges){const from=layout.positions.get(edge.source),to=layout.positions.get(edge.target);const x1=from.x+from.width/2,y1=from.y,x2=to.x+to.width/2,y2=to.y+to.height,mid=(y1+y2)/2;
    const blocked=Math.abs(x1-x2)<1&&[...layout.positions.entries()].some(([id,pos])=>id!==edge.source&&id!==edge.target&&pos.y>=y2&&pos.y+pos.height<=y1&&x1>pos.x&&x1<pos.x+pos.width);
    const path=blocked?`M ${from.x+from.width} ${from.y+from.height/2} H ${width-3} V ${to.y+to.height/2} H ${to.x+to.width+3}`:`M ${x1} ${y1} C ${x1} ${mid}, ${x2} ${mid}, ${x2} ${y2+4}`;
    svg.append(svgEl("path",{d:path,fill:"none",stroke:"#b3a38b","stroke-width":1.4,"stroke-dasharray":"4 3","marker-end":"url(#why-cause-arrow)",class:"proposed-cause-edge"}));
  }
  view.canvas.append(svg);if(!visible.has(state.whySelected))state.whySelected=view.roots[0];
  for(const node of nodes){const position=layout.positions.get(node.id),parents=view.parents.get(node.id),isOpen=state.whyExpanded.has(node.id);const button=el("button",`main-variable-oval why-variable-oval ${node.kind==="observation"?"observed-node":"proposed-node"}${state.whySelected===node.id?" selected-explanation-node":""}${position.width<160?" compact-oval":""}`);button.type="button";button.dataset.node=node.id;button.style.left=`${position.x}px`;button.style.top=`${position.y}px`;button.style.width=`${position.width}px`;button.style.height=`${position.height}px`;button.setAttribute("aria-label",`${node.label || humanize(node.id)}. ${parents.length?(isOpen?"Hide":"Show")+" proposed causes":"No deeper causes proposed"}`);if(parents.length)button.setAttribute("aria-expanded",String(isOpen));button.setAttribute("aria-controls","why-model-canvas");
    button.append(el("span","main-oval-kind",node.kind==="observation"?"Observed":"Proposed cause"),el("strong","main-oval-title",node.label || humanize(node.id)),el("span","why-node-probability","Probability unknown"),el("span","why-node-toggle",parents.length?(isOpen?"Hide causes":`Show ${parents.length} deeper cause${parents.length===1?"":"s"}`):"No deeper causes proposed"));
    button.title=node.label || humanize(node.id);button.addEventListener("click",()=>{state.whySelected=node.id;if(parents.length){if(isOpen)state.whyExpanded.delete(node.id);else state.whyExpanded.add(node.id);}layoutWhyNetwork();[...view.canvas.children].find(child=>child.dataset?.node===node.id)?.focus({preventScroll:true});});view.canvas.append(button);
  }
  renderWhyNodeDetails(view,view.byId.get(state.whySelected));
}

function mainOvalLayout(nodes,edges,width,options={}) {
  const source=networkLayout(nodes,edges,1000);if(!source)return null;
  const layers=new Map();for(const node of nodes){const level=source.positions.get(node.id).y;if(!layers.has(level))layers.set(level,[]);layers.get(level).push(node);}
  const padding=10,gap=14,positions=new Map();let y=18;
  const columns=Math.min(options.maxColumns || Infinity,Math.max(1,Math.floor((width-padding*2+gap)/((options.minimumWidth || 104)+gap))));
  const nodeHeight=options.nodeHeight || (node=>116+listValue(node.states).length*28);
  for(const [,layer] of [...layers.entries()].sort(([a],[b])=>a-b)){
    for(let offset=0;offset<layer.length;offset+=columns){const row=layer.slice(offset,offset+columns);const slot=(width-padding*2-gap*(row.length-1))/row.length;const nodeWidth=Math.min(row.length===1?330:250,slot);const left=(width-(row.length*nodeWidth+gap*(row.length-1)))/2;const height=Math.max(...row.map(nodeHeight));
      row.forEach((node,index)=>positions.set(node.id,{x:left+index*(nodeWidth+gap),y,width:nodeWidth,height:nodeHeight(node)}));y+=height+68;
    }
  }
  return {width,height:y-68+18,positions};
}

function layoutMainBayesianNetwork() {
  const view=state.mainNetwork;if(!view)return;
  const measured=view.viewport.clientWidth || Math.max(0,(view.section.clientWidth || 0)-26) || $("#pipeline-nodes").clientWidth || 500;
  const width=Math.max(1,Math.floor(measured));state.mainNetworkWidth=width;
  const layout=mainOvalLayout(view.nodes,view.edges,width);view.canvas.replaceChildren();
  if(!layout){view.canvas.append(el("p","main-stage-placeholder","The supplied model is not a valid directed acyclic graph."));return;}
  view.canvas.style.width=`${width}px`;view.canvas.style.height=`${layout.height}px`;
  const svg=svgEl("svg",{width,height:layout.height,viewBox:`0 0 ${width} ${layout.height}`,class:"main-model-edges","aria-hidden":"true"});const defs=svgEl("defs");
  for(const [id,color] of [["main-model-arrow","#9caaa0"],["main-scenario-arrow","#4f8758"]]){const marker=svgEl("marker",{id,markerWidth:8,markerHeight:8,refX:7,refY:4,orient:"auto",markerUnits:"strokeWidth"});marker.append(svgEl("path",{d:"M 0 0 L 7 4 L 0 8 z",fill:color}));defs.append(marker);}svg.append(defs);
  for(const edge of view.edges){const from=layout.positions.get(edge.source),to=layout.positions.get(edge.target);const x1=from.x+from.width/2,y1=from.y+from.height,x2=to.x+to.width/2,y2=to.y,mid=(y1+y2)/2;
    const blocked=Math.abs(x1-x2)<1&&[...layout.positions.entries()].some(([id,pos])=>id!==edge.source&&id!==edge.target&&pos.y>=y1&&pos.y<y2&&x1>pos.x&&x1<pos.x+pos.width);
    const path=blocked?`M ${from.x+from.width} ${from.y+from.height/2} H ${width-3} V ${to.y+to.height/2} H ${to.x+to.width+3}`:`M ${x1} ${y1} C ${x1} ${mid}, ${x2} ${mid}, ${x2} ${y2-4}`;
    svg.append(svgEl("path",{d:path,fill:"none",stroke:"#a6b3a6","stroke-width":1.4,"marker-end":"url(#main-model-arrow)"}));
    if(view.scenario&&Object.hasOwn(view.scenario.states,edge.source)&&Object.hasOwn(view.scenario.states,edge.target))svg.append(svgEl("path",{d:path,fill:"none",stroke:"#4f8758","stroke-width":2.5,"marker-end":"url(#main-scenario-arrow)",class:"joint-scenario-edge"}));
  }
  view.canvas.append(svg);
  for(const node of view.nodes){const position=layout.positions.get(node.id),selected=view.scenario?.states?.[node.id];const button=el("button",`main-variable-oval${selected!==undefined?" joint-scenario-node":""}${position.width<160?" compact-oval":""}`);button.type="button";button.dataset.node=node.id;button.style.left=`${position.x}px`;button.style.top=`${position.y}px`;button.style.width=`${position.width}px`;button.style.height=`${position.height}px`;button.setAttribute("aria-label",`Inspect ${node.label || humanize(node.id)}`);
    button.append(el("span","main-oval-kind",node.observed_state!==null&&node.observed_state!==undefined?`Observed: ${networkStateLabel(node,node.observed_state)}`:humanize(node.kind)),el("strong","main-oval-title",node.label || humanize(node.id)));
    if(selected!==undefined)button.append(el("span","main-oval-selected",`Scenario: ${networkStateLabel(node,selected)}`));
    for(const value of listValue(node.states)){const id=networkStateId(value);const row=el("span",`main-oval-state${id===selected?" joint-selected-state":""}`);row.append(el("span","",networkStateLabel(node,value)),el("span","",`${scoreText(earlierNodeProbabilities(node)?.[id])} → ${scoreText(node.posterior?.[id])}`));button.append(row);}
    button.addEventListener("click",()=>{showNetwork();selectNetworkNode(node.id);});view.canvas.append(button);
  }
}

function addInspectGroup(title,value,{json=false}={}) {
  const group=el("section","inspect-group");group.append(el("h4","",title));
  if(json)group.append(el("pre","",stringValue(value)));
  else if(Array.isArray(value)){
    if(!value.length)group.append(el("p","","None supplied."));
    else{const ul=el("ul");for(const item of value)ul.append(el("li","",typeof item==="object"?stringValue(item):item));group.append(ul);}
  }else group.append(el("p","",stringValue(value)));
  $("#inspector-content").append(group);
}
function addInspectorAction(label,action) {const button=el("button","secondary-button inspector-action",label);button.type="button";button.addEventListener("click",action);$("#inspector-content").append(button);}
function showSpecialistUpdate(role) {
  if(role)state.updateRole=role;
  renderSpecialistUpdates();
  $("#specialist-updates-section").scrollIntoView({behavior:"smooth",block:"start"});
}
function showNetwork() {$("#network-section").open=true;$("#network-section").scrollIntoView({behavior:"smooth",block:"start"});}
function inspect(step) {
  state.inspected=step;
  document.querySelectorAll(".is-inspected").forEach(node=>node.classList.remove("is-inspected"));
  document.querySelector(`[data-step="${step}"]`)?.classList.add("is-inspected");
  $("#inspector-content").replaceChildren();
  const run=state.run;
  const stage=pipeline.find(item=>item.id===step);
  let title=stage?.title || "Before / after comparison";
  let subtitle="The output for this step appears after a run.";
  if(step.startsWith("coordinator-")) {
    const i=Number(step.split("-")[1]);
    const actor=state.config?.models?.coordinators?.[i] || ["Fable","Astra"][i];
    title=actorName(actor,`Coordinator ${i+1}`);subtitle="Select relevant specialist perspectives for this narrative.";
    if(run){const decision=run.routing?.decisions?.[i];addInspectGroup("Selected perspectives",listValue(decision?.roles).map(roleName));addInspectGroup("Routing reason",decision?.reason);addInspectGroup("Input narrative",run.narrative);}
  } else if(step.startsWith("specialist-")) {
    const id=step.slice("specialist-".length);title=roleName(id);
    subtitle=id==="general"?"A general reading, without a specialist perspective. Always included.":roleList().find(role=>role.id===id)?.perspective || "A focused specialist perspective.";
    if(run){const assessment=run.assessments?.find(item=>item.role===id);
      if(assessment){addInspectGroup("Model",assessment.actor);addInspectGroup("Observations",listValue(assessment.observations));addInspectGroup("Hypotheses",listValue(assessment.hypotheses));}
      else addInspectGroup("Participation",id==="general"?"No general-agent assessment was returned. Inspect the run warnings.":"This specialist was not selected by the coordinators.");
      if(listValue(run.routing?.selected_roles).includes(id) || listValue(run.specialist_updates).some(item=>item.role===id))addInspectorAction("View specialist before/after",()=>showSpecialistUpdate(id));
    }
  } else if(run) {
    if(step==="synthesis"){subtitle="Astra reconciles the specialist outputs into explicit candidate statements.";addInspectGroup("Candidates and evidence",run.synthesis?.candidates || [],{json:true});}
    if(step==="jev"){subtitle="Model estimates on a 0–1 scale. These are not calibrated Bayesian posteriors.";addInspectGroup("All estimates",run.rankings || [],{json:true});addInspectGroup("Forwarded candidate record",run.candidate_handoff || {selected:run.selected || []},{json:true});}
    if(step==="encoding"){subtitle="Map selected text into the network’s variables and states.";addInspectGroup("Encoding and mapping",run.encoding,{json:true});}
    if(step==="bayesian"){subtitle="Inference depends on the network structure and probability parameter sources.";addInspectGroup("Network status",humanize(run.bayesian?.status));addInspectorAction("Expand actual Bayesian network",showNetwork);}
    if(step==="decoding"){subtitle="Translate the actual inference result and its limitations into readable text.";addInspectGroup("Decoder",run.after?.actor);addInspectGroup("Decoded output",run.after?.text);}
    if(step==="comparison"){subtitle="Inspect the specialists’ evidence separately from the English Bayesian comparison.";addInspectorAction("View specialist before/after",()=>showSpecialistUpdate());addInspectorAction("Expand actual Bayesian network",showNetwork);addInspectGroup("Before Bayesian inference",run.before?.text);addInspectGroup("After Bayesian inference",run.after?.text);}
  }
  $("#inspector-title").textContent=title;$("#inspector-subtitle").textContent=subtitle;
  if(run){
    const engineStages={synthesis:"synthesize",jev:"score",encoding:"encode",bayesian:"bayesian",decoding:"decode"};
    const eventStage=step.startsWith("coordinator-")?"coordinate":step.startsWith("specialist-")?`specialist:${step.slice("specialist-".length)}`:engineStages[step];
    const coordinatorActor=step.startsWith("coordinator-")?run.routing?.decisions?.[Number(step.split("-")[1])]?.actor:null;
    const events=listValue(run.events).filter(event=>(event.stage===eventStage && (!coordinatorActor || event.actor===coordinatorActor)) || (step.startsWith("specialist-") && ["specialist_baselines","specialist_inverse"].includes(event.stage)));
    if(events.length){const details=el("details","inspect-records");details.append(el("summary","","Recorded inputs and outputs"),el("pre","",stringValue(events)));$("#inspector-content").append(details);}
  } else addInspectGroup("Architecture preview","Run the invented demo or live models to inspect actual outputs.");
}

function chip(label,score,posterior=false) {const node=el("span",`score-chip${posterior?" posterior":""}`);node.append(el("span","",label),el("strong","",scoreText(score)));return node;}
function posteriorEntries(posterior) {
  const entries=[];
  for(const [key,value] of Object.entries(posterior || {})) {
    if(typeof value==="number")entries.push([humanize(key),value]);
    else if(value && typeof value==="object")for(const [state,probability] of Object.entries(value))if(typeof probability==="number")entries.push([`${humanize(key)} · ${humanize(state)}`,probability]);
  }
  return entries;
}

function probabilityText(value) {return typeof value==="number" && Number.isFinite(value)?String(Number(value.toPrecision(6))):"Not available";}
function textList(items,emptyText,className="") {
  const values=listValue(items);
  if(!values.length)return el("p",`muted-copy ${className}`,emptyText);
  const ul=el("ul",className);for(const item of values)ul.append(el("li","",stringValue(item)));return ul;
}
function namedBlock(title,content) {const block=el("section","state-block");block.append(el("h4","",title),content);return block;}
function renderNumerical(numerical) {
  const box=el("div","numerical-state");
  if(!numerical){box.append(el("p","muted-copy","No numerical state was recorded."));return box;}
  box.append(el("p","numerical-status",humanize(numerical.status || "unavailable")));
  if(numerical.target)box.append(el("p","",`Target: ${humanize(numerical.target)}`));
  const values=el("div","numerical-values");
  for(const [label,value] of [["Prior",numerical.prior],["Case posterior",numerical.posterior]]){const item=el("div");item.append(el("span","",label),el("strong","",probabilityText(value)));values.append(item);}
  box.append(values);
  if(numerical.method)box.append(el("p","numerical-method",numerical.method));
  if(numerical.model_id || numerical.parameters_source)box.append(el("p","numerical-source",`Model: ${numerical.model_id || "not supplied"}. Parameters: ${stringValue(numerical.parameters_source)}.`));
  if(numerical.details){const details=el("details","state-more");details.append(el("summary","","Numerical details"),el("pre","",stringValue(numerical.details)));box.append(details);}
  return box;
}
function renderSpecialistState(target,record,label) {
  target.replaceChildren();target.classList.remove("empty-copy");
  if(!record){target.append(el("p","muted-copy",`${label} was not recorded in this run.`));return;}
  if(record.perspective)target.append(namedBlock("Perspective",el("p","",record.perspective)));
  target.append(namedBlock("Observations",textList(record.observations,"No current-case observations recorded.")));
  target.append(namedBlock("Hypotheses",textList(record.hypotheses,"No hypotheses recorded.")));
  target.append(namedBlock("Numerical state",renderNumerical(record.numerical)));
}
function renderSpecialistUpdates() {
  const run=state.run;const picker=$("#specialist-role");const updates=listValue(run?.specialist_updates);
  const roles=[...new Set([...listValue(run?.routing?.selected_roles),...updates.map(item=>item.role)])];
  picker.replaceChildren();picker.disabled=!roles.length;
  if(!roles.length){picker.append(el("option","","Run a narrative first"));$("#specialist-before").textContent="No starting state recorded yet.";$("#specialist-after").textContent="No updated state recorded yet.";$("#specialist-update-summary").textContent="Submit evidence to inspect the selected agents’ recorded states.";$("#specialist-update-details").hidden=true;return;}
  if(!roles.includes(state.updateRole))state.updateRole=roles[0];
  for(const role of roles){const option=el("option","",roleName(role));option.value=role;picker.append(option);}
  picker.value=state.updateRole;
  const update=updates.find(item=>item.role===state.updateRole);
  $("#specialist-before-title").textContent=caseContext()?"Previous case state":"Starting state";$("#specialist-before-caption").textContent=caseContext()?"Before this evidence stage":"Before the current narrative";
  $("#specialist-update-summary").textContent=update?`${roleName(update.role)} · ${humanize(update.status)} · ${update.actor || "Model not recorded"}. ${caseContext()?"Earlier and updated states are the saved records for this case stage.":"Starting and updated states come from this same narrative submission."}`:`${roleName(state.updateRole)} was selected. This saved run does not contain its starting and updated state records; no prior state has been inferred.`;
  renderSpecialistState($("#specialist-before"),update?.before,"Starting state");
  renderSpecialistState($("#specialist-after"),update?.after,"Updated state");
  const details=$("#specialist-update-details");details.replaceChildren();details.hidden=!update;
  if(update){
    const changes=namedBlock("What changed",textList(update.changes,"No change description was recorded."));
    const evidence=namedBlock("Evidence used",textList(update.evidence,"No evidence quotation was recorded.","evidence-quotes"));
    details.append(changes,evidence);
    if(update.method)details.append(namedBlock("Update method",el("p","",update.method)));
    if(listValue(update.limitations).length)details.append(namedBlock("Limitations",textList(update.limitations,"")));
  }
}

const SVG_NS="http://www.w3.org/2000/svg";
function svgEl(tag,attributes={}) {const node=document.createElementNS(SVG_NS,tag);for(const [name,value] of Object.entries(attributes))node.setAttribute(name,String(value));return node;}
function networkLayout(nodes,edges,availableWidth=740) {
  const byId=new Map(nodes.map(node=>[node.id,node]));
  if(byId.size!==nodes.length)return null;
  const parents=new Map(nodes.map(node=>[node.id,[]]));const children=new Map(nodes.map(node=>[node.id,[]]));
  for(const edge of edges){if(!byId.has(edge.source)||!byId.has(edge.target))return null;parents.get(edge.target).push(edge.source);children.get(edge.source).push(edge.target);}
  const pending=new Map([...parents].map(([id,values])=>[id,values.length]));
  const queue=nodes.filter(node=>pending.get(node.id)===0).map(node=>node.id);const depths=new Map(queue.map(id=>[id,0]));let processed=0;
  while(queue.length){const id=queue.shift();processed++;for(const child of children.get(id)){depths.set(child,Math.max(depths.get(child)||0,depths.get(id)+1));pending.set(child,pending.get(child)-1);if(pending.get(child)===0)queue.push(child);}}
  if(processed!==nodes.length)return null;
  const layers=[];for(const node of nodes){const depth=depths.get(node.id);(layers[depth] ||= []).push(node);}
  const narrow=availableWidth<720;
  if(narrow){
    const width=Math.max(1,Math.floor(availableWidth));const padding=16,gutter=44;
    const cardWidth=Math.max(1,Math.min(340,width-padding*2-gutter));
    const left=Math.max(padding,(width-gutter-cardWidth)/2);const positions=new Map();let y=24;
    for(const layer of layers)for(const node of layer){const height=112+listValue(node.states).length*34;positions.set(node.id,{x:left,y,width:cardWidth,height});y+=height+56;}
    return {width,height:y-56+24,positions,narrow:true};
  }
  const cardWidth=256,gap=32,padding=28;
  const width=Math.max(availableWidth,...layers.map(layer=>layer.length*(cardWidth+gap)-gap+padding*2));
  const positions=new Map();let y=padding;
  for(const layer of layers){const layerHeight=Math.max(...layer.map(node=>112+listValue(node.states).length*34));const left=(width-(layer.length*cardWidth+(layer.length-1)*gap))/2;
    layer.forEach((node,index)=>positions.set(node.id,{x:left+index*(cardWidth+gap),y,width:cardWidth,height:112+listValue(node.states).length*34}));y+=layerHeight+78;}
  return {width,height:y-78+padding,positions,narrow:false};
}
function networkStateId(value) {return typeof value==="string"?value:value?.id || value?.value || String(value);}
function networkStateLabel(node,value) {const id=networkStateId(value);return node.state_labels?.[id] || (typeof value==="object"?value.label:null) || humanize(id);}
function selectNetworkNode(id) {
  const graph=state.run?.bayesian?.graph;const node=listValue(graph?.nodes).find(item=>item.id===id);if(!node)return;
  state.networkNode=id;document.querySelectorAll(".network-model-node").forEach(item=>item.classList.toggle("is-selected",item.dataset.node===id));
  const detail=$("#network-node-detail");detail.hidden=false;$("#network-node-title").textContent=node.label || humanize(id);$("#network-node-kind").textContent=humanize(node.kind);
  const content=$("#network-node-content");content.replaceChildren();
  const context=el("div","node-context");context.append(el("p","",`Parents: ${listValue(node.parents).map(parent=>listValue(graph.nodes).find(item=>item.id===parent)?.label || humanize(parent)).join(", ") || "None (root node)"}.`));
  context.append(el("p","",node.observed_state!==null && node.observed_state!==undefined?`Observed state: ${networkStateLabel(node,node.observed_state)}.`:"No state was entered as observed for this node."));content.append(context);
  const linked=Boolean(caseContext());const table=el("table","node-state-table");const head=el("thead");const headRow=el("tr");for(const label of linked?["Modeled state","Original prior","Earlier stage","Updated stage"]:["Modeled state","Prior","Posterior"])headRow.append(el("th","",label));head.append(headRow);table.append(head);const body=el("tbody");
  for(const value of listValue(node.states)){const key=networkStateId(value);const row=el("tr");row.append(el("td","",networkStateLabel(node,value)),el("td","",probabilityText(node.prior?.[key])));if(linked)row.append(el("td","",probabilityText(earlierNodeProbabilities(node)?.[key])));row.append(el("td","",probabilityText(node.posterior?.[key])));body.append(row);}table.append(body);const tableWrap=el("div","table-scroll");tableWrap.append(table);content.append(tableWrap);
  const evidence=listValue(state.run?.encoding?.mapping).filter(item=>item.node===id || item.node_id===id).map(item=>item.source_quote || item.quote || item.evidence).filter(Boolean);
  content.append(namedBlock("Evidence entered for this node",textList(evidence,"No narrative quotation was mapped to this node.")));
  const cpt=listValue(node.cpt);const cptDetails=el("details","cpt-details");cptDetails.append(el("summary","","Conditional probability table"));
  if(cpt.length && cpt.every(row=>row && typeof row==="object" && row.probabilities)){
    const cptTable=el("table");const cptHead=el("thead");const cptHeadRow=el("tr");cptHeadRow.append(el("th","","Parent states"));for(const value of listValue(node.states))cptHeadRow.append(el("th","",networkStateLabel(node,value)));cptHead.append(cptHeadRow);cptTable.append(cptHead);const cptBody=el("tbody");
    for(const row of cpt){const tr=el("tr");const conditions=Object.entries(row.when || {}).map(([parent,value])=>`${listValue(graph.nodes).find(item=>item.id===parent)?.label || humanize(parent)}: ${networkStateLabel(listValue(graph.nodes).find(item=>item.id===parent)||{},value)}`);tr.append(el("td","",conditions.join("; ") || "Unconditional"));for(const value of listValue(node.states))tr.append(el("td","",probabilityText(row.probabilities[networkStateId(value)])));cptBody.append(tr);}cptTable.append(cptBody);const scroll=el("div","table-scroll");scroll.append(cptTable);cptDetails.append(scroll);
  }else cptDetails.append(el("pre","",cpt.length?stringValue(cpt):"No conditional probability table was recorded."));
  content.append(cptDetails);
}
function renderNetwork() {
  const graph=state.run?.bayesian?.graph;const canvas=$("#network-canvas");canvas.replaceChildren();canvas.removeAttribute("style");
  const nodes=listValue(graph?.nodes),edges=listValue(graph?.edges);
  const measuredWidth=$("#network-viewport").clientWidth || 740;
  state.networkWidth=measuredWidth;
  const layout=nodes.length?networkLayout(nodes,edges,measuredWidth):null;
  $("#network-status").textContent=graph?humanize(graph.status || "recorded"):state.run?"Not recorded":"Awaiting run";
  $("#network-node-detail").hidden=true;$("#network-legend").hidden=!layout;$("#network-scope").hidden=!layout;$("#network-notes").hidden=!graph;
  $("#network-description").textContent=layout?"These are the variables and directed dependencies in the recorded probability model. Every modeled state remains visible, including alternatives not selected by Jev.":state.run?"An actual Bayesian graph is not available for this run. No replacement nodes or probabilities have been invented.":"Run a narrative to inspect its recorded Bayesian model. No model nodes have been supplied yet.";
  const notes=$("#network-notes-content");notes.replaceChildren();
  if(graph){notes.append(namedBlock("Probability parameters",el("p","",stringValue(graph.parameters_source || state.run?.bayesian?.parameters_source))),namedBlock("Assumptions",textList(graph.assumptions,"No model assumptions were recorded.")),namedBlock("Limitations",textList(graph.limitations,"No graph limitations were recorded.")));}
  if(!layout){canvas.append(el("p","network-empty",nodes.length?"The recorded graph could not be drawn because its nodes or directed dependencies are inconsistent.":graph?.reason || state.run?.bayesian?.reason || "No recorded Bayesian graph is available."));return;}
  canvas.style.width=`${layout.width}px`;canvas.style.height=`${layout.height}px`;
  const svg=svgEl("svg",{width:layout.width,height:layout.height,viewBox:`0 0 ${layout.width} ${layout.height}`,class:"network-edges","aria-hidden":"true"});
  const defs=svgEl("defs");const marker=svgEl("marker",{id:"network-arrowhead",markerWidth:9,markerHeight:9,refX:8,refY:4,orient:"auto",markerUnits:"strokeWidth"});marker.append(svgEl("path",{d:"M 0 0 L 8 4 L 0 8 z",fill:"#829c8b"}));defs.append(marker);svg.append(defs);
  edges.forEach((edge,index)=>{const from=layout.positions.get(edge.source),to=layout.positions.get(edge.target);let path;
    if(layout.narrow){const x1=from.x+from.width,y1=from.y+from.height/2,x2=to.x+to.width,y2=to.y+to.height/2,lane=layout.width-12-(index%4)*8;path=`M ${x1} ${y1} H ${lane} V ${y2} H ${x2+3}`;}
    else{const x1=from.x+from.width/2,y1=from.y+from.height,x2=to.x+to.width/2,y2=to.y,mid=(y1+y2)/2;path=`M ${x1} ${y1} C ${x1} ${mid}, ${x2} ${mid}, ${x2} ${y2-3}`;}
    svg.append(svgEl("path",{d:path,fill:"none",stroke:"#829c8b","stroke-width":1.5,"marker-end":"url(#network-arrowhead)"}));});canvas.append(svg);
  for(const node of nodes){const position=layout.positions.get(node.id);const button=el("button",`network-model-node${node.observed_state!==null && node.observed_state!==undefined?" has-observation":""}`);button.type="button";button.dataset.node=node.id;button.style.left=`${position.x}px`;button.style.top=`${position.y}px`;button.style.width=`${position.width}px`;button.style.height=`${position.height}px`;button.setAttribute("aria-label",`Inspect ${node.label || humanize(node.id)}`);
    const header=el("div","network-card-header");header.append(el("span","network-kind",humanize(node.kind)),el("strong","",node.label || humanize(node.id)));button.append(header);
    const columns=el("div","network-state-head");columns.append(el("span","","State"),el("span","",caseContext()?"Earlier":"Prior"),el("span","",caseContext()?"Updated":"Posterior"));button.append(columns);
    for(const value of listValue(node.states)){const id=networkStateId(value);const row=el("div",`network-state-row${id===node.observed_state?" observed":""}`);const label=el("span","",networkStateLabel(node,value));label.title=networkStateLabel(node,value);row.append(label,el("span","",scoreText(earlierNodeProbabilities(node)?.[id])),el("span","",scoreText(node.posterior?.[id])));button.append(row);}
    button.append(el("span","network-card-foot",node.observed_state!==null && node.observed_state!==undefined?`Observed: ${networkStateLabel(node,node.observed_state)}`:"Click to inspect table and evidence"));button.addEventListener("click",()=>selectNetworkNode(node.id));canvas.append(button);
  }
  const futureNodes=nodes.some(node=>/outcome|future|prognos/i.test(node.kind || ""));$("#network-scope").textContent=futureNodes?"The diagram shows only the outcome variables defined in this model.":"This model represents diagnosis only; no future-outcome nodes.";
  const selected=nodes.some(node=>node.id===state.networkNode)?state.networkNode:nodes[0].id;selectNetworkNode(selected);
}
function renderRun(run,options={}) {
  state.run=run;
  if(run.physical_model_evidence)document.dispatchEvent(new CustomEvent("realpilot:saved-calculation",{detail:{packet:run.physical_model_evidence,run_id:run.run_id,status:run.status}}));
  else document.dispatchEvent(new CustomEvent("realpilot:cleared"));
  $("#run-state").textContent=options.savedHistory?(run.status==="cancelled"?"Saved stopped run":options.partial?"Saved incomplete run":"Saved run · read-only"):run.mode==="live"?"Live run saved":run.mode==="demo"?"Invented demo complete":"Run saved";$("#run-state").className=`status-pill ${run.status==="cancelled"?"stopped":options.partial?"failed":"complete"}`;
  const selected=listValue(run.routing?.selected_roles).filter(id=>id!=="general");
  $("#metric-specialists").replaceChildren(document.createTextNode(String(selected.length)),el("small",""," / 9 + general"));
  $("#metric-candidates").textContent=String(run.synthesis?.candidates?.length || 0);
  $("#metric-jev").textContent=run.rankings?.length?`${run.rankings.length} ranked`:"Unavailable";
  $("#metric-bn").textContent=humanize(run.bayesian?.status || "unavailable");
  $("#input-summary").textContent=run.narrative || "Narrative received";
  $("#flow-caption").textContent=`${runModeLabel(run.mode)} · ${historyConditionLabel(run.condition)}`;
  setNotice("#run-notice",options.savedHistory?(options.partial?"SAVED INCOMPLETE RUN · Only recorded outputs are shown. This attempt did not complete; opening it makes no model calls.":"SAVED RUN · These are the stored results. Opening this view makes no new model calls."):run.mode==="demo"?"INVENTED DEMO · This run uses illustrative inputs and probability parameters. It demonstrates the flow and does not establish aviation accuracy or calibration.":"LIVE MODEL RUN · Jev estimates and Bayesian results have different sources. Check the network status and parameter provenance before interpreting the comparison.");
  $("#before-content").textContent=run.before?.text || "No pre-network text was returned.";$("#before-content").classList.remove("empty-copy");
  $("#after-content").textContent=run.after?.text || "No decoded network output was returned.";$("#after-content").classList.remove("empty-copy");
  $("#after-actor").textContent=`${run.after?.actor || "Decoder"} · network result translated into plain English`;
  const scores=listValue(run.selected).length?listValue(run.selected):listValue(run.before?.scores);
  $("#before-scores").replaceChildren(...scores.map((item,i)=>chip(item.id || `Statement ${i+1}`,item.score)));
  $("#after-scores").replaceChildren(...posteriorEntries(run.bayesian?.posterior).map(([label,score])=>chip(run.bayesian?.state_labels?.[label.replaceAll(" ","_")] || label,score,true)));
  $("#bn-provenance").textContent=`Network: ${run.bayesian?.model_id || "not supplied"}. Parameters: ${stringValue(run.bayesian?.parameters_source)}. Status: ${humanize(run.bayesian?.status || "unavailable")}.`;
  const rankings=listValue(run.rankings);const chosen=new Set(listValue(run.selected).map(item=>item.id));
  $("#candidate-count").textContent=`${rankings.length} candidate${rankings.length===1?"":"s"}`;
  const rows=rankings.map(item=>{const tr=el("tr");const statement=el("td");statement.append(el("strong","",`${item.id || "Candidate"} · `),document.createTextNode(item.statement || "Statement unavailable"));tr.append(statement,el("td","",scoreText(item.score)));const choice=el("td");choice.append(el("span",chosen.has(item.id)?"selected-label":"",chosen.has(item.id)?"Selected":"Retained for review"));tr.append(choice);return tr;});
  if(!rows.length){const row=el("tr");const td=el("td","empty-table","No candidate estimates were returned.");td.colSpan=3;row.append(td);rows.push(row);}
  $("#rankings-body").replaceChildren(...rows);
  $("#encoding-json").textContent=stringValue(run.encoding);$("#bayesian-json").textContent=stringValue(run.bayesian);
  const warnings=listValue(run.warnings);const warningBox=$("#warnings");warningBox.hidden=!warnings.length;warningBox.replaceChildren();
  if(warnings.length){warningBox.append(el("strong","","Run notes & limitations"));const ul=el("ul");for(const warning of warnings)ul.append(el("li","",stringValue(warning)));warningBox.append(ul);}
  $("#download-run").disabled=false;renderTree();renderSpecialistUpdates();renderNetwork();renderCaseDecisions();inspect(state.inspected || "synthesis");announce(options.savedHistory?(options.partial?"Saved incomplete run opened. Recorded outputs are available.":"Saved run opened read-only."):`${run.mode==="demo"?"Invented demonstration":"Live run"} complete. Results and comparison are ready.`);
}

function clearRunDisplay() {
  document.dispatchEvent(new CustomEvent("realpilot:cleared"));
  state.run=null;$("#run-state").textContent="Awaiting evidence";$("#run-state").className="status-pill";
  for(const id of ["metric-specialists","metric-candidates","metric-jev","metric-bn"])$("#"+id).textContent="—";
  $("#input-summary").textContent="No evidence stage selected";$("#flow-caption").textContent="Architecture preview";
  $("#before-content").textContent="Submit evidence to see the pre-network answer.";$("#after-content").textContent="The decoded result will appear here.";
  $("#before-scores").replaceChildren();$("#after-scores").replaceChildren();$("#warnings").hidden=true;$("#download-run").disabled=true;
  $("#encoding-json").textContent="Awaiting evidence";$("#bayesian-json").textContent="Awaiting evidence";
  $("#rankings-body").replaceChildren();$("#candidate-count").textContent="0 candidates";setNotice("#run-notice","");
  renderTree();renderSpecialistUpdates();renderNetwork();renderCaseDecisions();
}
function selectCaseStage(stageId) {
  state.caseStageId=stageId;const context=caseContext();renderCaseControls();
  if(context?.stage?.run)renderRun(context.stage.run);else clearRunDisplay();
  if(context?.stage){$("#run-state").textContent=`${context.record.mode==="demo"?"Invented demo":"Live case"} · stage ${context.index+1}`;$("#flow-caption").textContent=`${context.record.label} · evidence stage ${context.index+1}`;}
}
function loadCaseRecord(record,stageId) {
  if(state.caseRecord?.case_id!==record.case_id){if(state.caseRecord)state.caseEvidenceDrafts[state.caseRecord.case_id]={text:$("#case-new-evidence").value,source:$("#case-evidence-source").value,uncertainty:$("#case-evidence-uncertainty").value};const draft=state.caseEvidenceDrafts[record.case_id] || {};$("#case-new-evidence").value=draft.text || "";$("#case-evidence-source").value=draft.source || "";$("#case-evidence-uncertainty").value=draft.uncertainty || "";}
  state.caseRecord=record;state.workflow="linked";$("#workflow-mode").value="linked";$("#run-form").hidden=true;$("#linked-case-controls").hidden=false;
  $("#saved-run-banner").hidden=true;
  renderCaseFailures();
  const summary={case_id:record.case_id,label:record.label,mode:record.mode,stage_count:listValue(record.stages).length};
  state.caseList=[...state.caseList.filter(item=>item.case_id!==record.case_id),summary];renderCaseList();selectCaseStage(stageId===undefined?record.current_stage_id:stageId);
}
function renderCaseList() {
  const picker=$("#saved-case-select");const old=picker.value;picker.replaceChildren();
  const empty=el("option","",state.caseList.length?"Choose a saved case":"No saved cases listed");empty.value="";picker.append(empty);
  for(const item of state.caseList){const option=el("option","",`${item.label || "Untitled case"} · ${item.mode || "saved"}${item.stage_count!==undefined?` · ${item.stage_count} stages`:""}`);option.value=item.case_id;picker.append(option);}
  picker.value=state.caseRecord?.case_id || old || "";$("#open-saved-case").disabled=state.caseBusy||state.busy||!picker.value;
}
function renderCaseFailures() {
  const failures=listValue(state.caseRecord?.failed_attempts),section=$("#case-failed-attempts"),content=$("#case-failed-attempts-content");section.hidden=!failures.length;content.replaceChildren();$("#case-failed-attempts-label").textContent=`Saved stopped or failed attempts (${failures.length})`;
  failures.forEach((attempt,index)=>{const details=el("details","saved-case-failure");details.append(el("summary","",`${attempt.status==="cancelled"||attempt.partial?.status==="cancelled"?"Stopped":"Failed"} attempt ${index+1}${attempt.created_at?` · ${readableHistoryDate(attempt.created_at)}`:""}`),el("p","",listValue(state.caseRecord.stages).length?"This attempt did not advance the case. The saved successful stage remains displayed.":"No successful evidence stage was saved by this attempt."),el("p","saved-failure-error",attempt.error || "No failure explanation was recorded."));
    const evidence=el("ul");for(const item of listValue(attempt.submitted_evidence)){const li=el("li");li.append(el("span","",item.text || "No observation text retained."));if(item.source)li.append(el("small","",`Source: ${stringValue(item.source)}`));if(item.uncertainty)li.append(el("small","",`Uncertainty: ${stringValue(item.uncertainty)}`));evidence.append(li);}details.append(evidence);
    if(attempt.partial){const partial=el("details","inspect-records");partial.append(el("summary","","Recorded partial output"),el("pre","",stringValue(attempt.partial)));details.append(partial);}content.append(details);
  });
}
function renderCaseControls() {
  const record=state.caseRecord,context=caseContext(),stages=listValue(record?.stages),busy=state.caseBusy||state.busy||state.historyBusy||!state.ready;
  $("#linked-case-controls").inert=!state.ready;
  for(const id of ["load-staged-demo","refresh-cases","create-live-case","add-case-history"])$("#"+id).disabled=busy;
  if(!state.ready)$("#case-action-status").textContent="Loading the local workspace before enabling case actions…";
  $("#workflow-mode").disabled=busy;$("#case-stage-controls").hidden=!record;$("#case-evidence-controls").hidden=!record||record.mode!=="live";
  const picker=$("#case-stage-select");picker.replaceChildren();
  if(!stages.length){const option=el("option","","No evidence stages yet");option.value="";picker.append(option);}
  for(let index=0;index<stages.length;index++){const stage=stages[index],option=el("option","",`Stage ${index+1}${stage.stage_id===record.current_stage_id?" · latest":""}`);option.value=stage.stage_id;picker.append(option);}picker.value=state.caseStageId || "";picker.disabled=busy||!stages.length;
  const currentIndex=context?.index ?? -1,isHead=Boolean(record)&&((!record.current_stage_id&&!state.caseStageId)||state.caseStageId===record.current_stage_id);
  $("#previous-stage").disabled=busy||currentIndex<=0;$("#next-stage").disabled=busy||currentIndex<0||currentIndex>=stages.length-1;
  $("#next-demo-stage").disabled=busy||!record||record.mode!=="demo"||!isHead||stages.length>=(state.caseDemo?.stages?.length || 2);
  $("#case-new-evidence").disabled=busy||!isHead;$("#case-evidence-source").disabled=busy||!isHead;$("#case-evidence-uncertainty").disabled=busy||!isHead;
  $("#submit-case-evidence").disabled=busy||!record||record.mode!=="live"||!isHead||!$("#case-new-evidence").value.trim();
  $("#case-stage-status").textContent=!record?"":!stages.length?"This case is ready for its first evidence submission.":isHead?"Viewing the latest saved stage. New evidence will build on this state.":"Viewing an earlier saved stage. Select the latest stage before adding new evidence.";
  $("#open-saved-case").disabled=busy||!$("#saved-case-select").value;$("#download-case").disabled=!record;
  $("#return-to-work").disabled=busy;$("#open-history").disabled=busy;$("#history-back").disabled=state.historyBusy;renderRunHistory();
}
function setCaseBusy(busy,message="") {
  busy=busy||runProgress.pending;state.caseBusy=busy;for(const node of document.querySelectorAll('#linked-case-controls button,#linked-case-controls input,#linked-case-controls select,#linked-case-controls textarea'))node.disabled=busy;
  $("#case-action-status").textContent=message;renderCaseControls();
}
async function caseAction(message,action) {
  if(!state.ready||state.caseBusy||state.busy||state.historyBusy)return;setNotice("#case-error","");setCaseBusy(true,message);
  try{await action();$("#case-action-status").textContent="Saved case state is ready to inspect.";}
  catch(error){setNotice("#case-error",error.message);$("#case-action-status").textContent=error.partial?.status==="cancelled"?"Run stopped by user. The last saved case state is preserved.":"The requested update did not complete. The last saved case state is preserved.";}
  finally{setCaseBusy(false,$("#case-action-status").textContent);}
}
async function refreshCases() {const response=await api("/api/cases");state.caseList=listValue(response.cases);renderCaseList();}
async function appendCaseEvidence(evidence) {
  const record=state.caseRecord;if(!record)throw Error("Create or open a case first.");
  if((state.caseStageId || null)!==(record.current_stage_id || null))throw Error("Select the latest saved stage before adding evidence.");
  const progress_id=startRunProgress();runProgress.lastAttempt={kind:"linked",caseId:record.case_id,evidence:JSON.parse(JSON.stringify(evidence))};let succeeded=false;try{const updated=await api(`/api/cases/${encodeURIComponent(record.case_id)}/stages`,{method:"POST",body:JSON.stringify({evidence,expected_previous_stage_id:record.current_stage_id || null,progress_id})});succeeded=true;loadCaseRecord(updated);return updated;}catch(error){showRunFailure(error);throw error;}finally{await finishRunProgress(succeeded);}
}
function renderDecision(target,decision) {
  target.replaceChildren();if(!decision||decision.status!=="computed"){target.append(el("p","muted-copy","Decision unavailable. No supported numerical decision was recorded."));if(decision?.reason)target.append(el("p","decision-note",decision.reason));if(listValue(decision?.limitations).length)target.append(textList(decision.limitations,""));return;}
  target.append(el("h3","decision-choice",decision.selected_label || humanize(decision.selected_action)),el("p","decision-note",`Basis: ${humanize(decision.basis)}. Units: ${decision.units || "not recorded"}.`));
  const table=el("table","decision-loss-table"),body=el("tbody");
  for(const [action,loss] of Object.entries(decision.expected_losses || {})){const row=el("tr");row.append(el("td","",humanize(action)),el("td","",probabilityText(loss)));if(action===decision.selected_action)row.className="decision-selected-row";body.append(row);}table.append(body);target.append(table);
  target.append(el("p","decision-note","Expected loss values are a research comparison, not flight instructions."));if(listValue(decision.limitations).length)target.append(textList(decision.limitations,""));
}
function renderCaseDecisions() {
  const context=caseContext();$("#case-decision-section").hidden=!context;$("#download-case").disabled=!context;if(!context)return;
  const comparison=context.stage?.comparison,previous=comparison?.previous_decision || context.previous?.decision || context.record.baseline_decision,current=comparison?.updated_decision || context.stage?.decision;
  $("#previous-decision-basis").textContent=context.previous?`Evidence stage ${context.stages.indexOf(context.previous)+1}`:"Recorded case baseline";$("#updated-decision-basis").textContent=context.stage?`Evidence stage ${context.index+1}`:"No evidence stage yet";
  renderDecision($("#previous-decision-content"),previous);renderDecision($("#updated-decision-content"),current);
  $("#case-decision-summary").textContent=comparison?.summary || (context.record.mode==="demo"?"Invented research decision model. Changes are shown only when the recorded calculation supports them.":"Live decisions remain unavailable until a suitable decision model is supplied.");
  const changes=$("#case-decision-changes");changes.replaceChildren();
  if(comparison){changes.append(namedBlock("Decision change",el("p","",comparison.action_changed===true?"The recorded selected action changed.":comparison.action_changed===false?"The recorded selected action stayed the same.":"A decision change could not be calculated.")));
    const updates=listValue(comparison.probability_changes);if(updates.length){const ul=el("ul");for(const item of updates)ul.append(el("li","",`${humanize(item.state)}: ${probabilityText(item.previous)} → ${probabilityText(item.updated)}`));changes.append(namedBlock("Earlier → updated cause probabilities",ul));}
    if(Object.keys(comparison.expected_loss_deltas || {}).length){const ul=el("ul");for(const [action,delta] of Object.entries(comparison.expected_loss_deltas))ul.append(el("li","",`${humanize(action)}: ${probabilityText(delta)}`));changes.append(namedBlock("Change in expected loss",ul));}
  }else changes.append(el("p","muted-copy","Submit evidence to create a previous-versus-updated decision comparison."));
}
function switchWorkflow() {
  if(state.busy||state.caseBusy||state.historyBusy)return;state.workflow=$("#workflow-mode").value;$("#run-form").hidden=state.workflow!=="standalone";$("#linked-case-controls").hidden=state.workflow!=="linked";$("#saved-run-banner").hidden=state.workflow!=="history";
  if(state.workflow==="history"&&state.historyView)renderSavedRunView();else if(state.workflow==="linked"&&state.caseRecord)selectCaseStage(state.caseStageId);else if(state.workflow==="standalone"&&state.standaloneRun)renderRun(state.standaloneRun);else clearRunDisplay();renderCaseControls();
}

function historyTimestamp(metadata) {
  if(!metadata.created_at)return "Timestamp not recorded";const date=new Date(metadata.created_at);const label=metadata.created_at_source==="saved_at"?"Saved":"File timestamp";
  return `${label}: ${Number.isNaN(date.getTime())?metadata.created_at:date.toLocaleString()}`;
}
function historyIsPartial(result,metadata={}) {return metadata.partial===true||["failed","rejected","incomplete","partial","aborted","error","cancelled"].includes(result?.status);}
function savedRunCostLabel(summary) {return window.CostUI?.label(summary) || "Cost unavailable · recorded usage and pricing required";}
function historyRunTitle(metadata) {return typeof metadata.label==="string"&&metadata.label.trim()?metadata.label:metadata.mode==="live"?"Live run":metadata.mode==="demo"?"Invented demo":"Saved run";}
function historyRunStatus(metadata) {const status=metadata.status==="cancelled"?"Stopped":metadata.partial?"Incomplete":humanize(metadata.status || "saved");return ["passed","failed","inconclusive"].includes(metadata.pilot_check_status)?`${status} · Pilot check ${metadata.pilot_check_status}`:status;}
function historyExecutionLabel(metadata) {return /revalidat|replay/i.test(metadata.execution_mode || "")?"Replay / revalidation":"Saved output";}
const viewMenu = {open:false,index:0};
function closeViewMenu(restoreFocus=false) {viewMenu.open=false;$("#view-switcher-menu").hidden=true;$("#view-switcher-trigger").setAttribute("aria-expanded","false");for(const id of ["open-workspace","open-multiple-runs","open-maha-expectations","open-pranav-expectations","open-jesse-expectations"])$("#"+id).tabIndex=-1;if(restoreFocus)$("#view-switcher-trigger").focus();}
function focusViewMenu(index) {const ids=["open-workspace","open-multiple-runs","open-maha-expectations","open-pranav-expectations","open-jesse-expectations"];viewMenu.index=(index+ids.length)%ids.length;ids.forEach((id,i)=>$("#"+id).tabIndex=i===viewMenu.index?0:-1);$("#"+ids[viewMenu.index]).focus();}
function openViewMenu(index=0) {viewMenu.open=true;$("#view-switcher-menu").hidden=false;$("#view-switcher-trigger").setAttribute("aria-expanded","true");focusViewMenu(index);}
function toggleViewMenu() {if(viewMenu.open)closeViewMenu(true);else openViewMenu(state.page==="batch"?1:0);}
function handleViewMenuKey(event) {if(["Enter"," ","ArrowDown","ArrowUp"].includes(event.key)&&event.currentTarget===$("#view-switcher-trigger")){event.preventDefault();openViewMenu(event.key==="ArrowUp"?4:state.page==="batch"?1:0);return;}if(!viewMenu.open)return;if(event.key==="Escape"){event.preventDefault();closeViewMenu(true);}else if(event.key==="ArrowDown"||event.key==="ArrowUp"){event.preventDefault();focusViewMenu(viewMenu.index+(event.key==="ArrowDown"?1:-1));}else if(event.key==="Home"||event.key==="End"){event.preventDefault();focusViewMenu(event.key==="Home"?0:4);}}
window.ViewMenuUI={close:closeViewMenu};
function showExpectations(person) { navigatePage("research"); closeViewMenu(false); for (const name of ["maha","pranav","jesse"]) $("#"+name+"-expectations").open=name===person; const detail=$("#"+person+"-expectations"); detail.querySelector("summary").focus({preventScroll:true}); detail.scrollIntoView({behavior:"auto",block:"start"}); }

function setPage(page) {
  window.ViewMenuUI?.close(false);
  const viewName={workspace:"Workspace",batch:"Multiple runs",research:"Research",settings:"Settings",history:"History"}[page]||page;$("#view-switcher-trigger").setAttribute("aria-label",`Switch workspace view; current view: ${viewName}`);
  window.HelpUI?.hide();
  const changed=state.page!==page;
  state.page=page;$("#open-workspace").setAttribute("aria-current",page==="workspace"?"page":"false");$("#open-multiple-runs").setAttribute("aria-current",page==="batch"?"page":"false");$("#workspace-page").hidden=page!=="workspace";$("#history-page").hidden=page!=="history";$("#research-page").hidden=page!=="research";$("#settings-page").hidden=page!=="settings";$("#batch-page").hidden=page!=="batch";$("#open-settings").setAttribute("aria-current",page==="settings"?"page":"false");$("#open-history").setAttribute("aria-current",page==="history"?"page":"false");$("#open-research").setAttribute("aria-current",page==="research"?"page":"false");
  if(page==="history"&&state.ready&&(changed||!state.historyLoaded))refreshRunHistory();
  progressPageChanged(page);
  window.ResearchUI?.onPage(page);
  window.SettingsUI?.onPage(page);
  window.ExecutionBudgetUI?.onPage(page);
  window.BatchUI?.onPage(page);
}
function navigatePage(page) {
  setPage(page);const hash=page==="history"?"#history":page==="research"?"#research":page==="settings"?"#settings":page==="batch"?"#batch":"#workspace";if(window.location.hash!==hash)window.location.hash=hash;
  window.scrollTo({top:0,behavior:"auto"});
}
function pageFromHash() {setPage(window.location.hash==="#history"?"history":window.location.hash==="#research"?"research":window.location.hash==="#settings"?"settings":window.location.hash==="#batch"?"batch":"workspace");}
function renderRunHistory() {
  const target=$("#run-history-list");target.replaceChildren();const caseTarget=$("#case-history-items");caseTarget.replaceChildren();const filter=$("#run-history-filter").value || "all";const runs=state.runHistory.filter(item=>filter==="all"||item.mode==="live"),cases=state.historyCases.filter(item=>filter==="all"||item.mode==="live");
  if(!state.historyLoaded)target.append(el("p","history-empty","Refresh to load saved model runs."));
  else if(!runs.length)target.append(el("p","history-empty",filter==="live"?"No saved live runs found. Choose All saved work to include demonstrations.":"No saved runs found."));
  const disabled=!state.ready||state.historyBusy||state.busy||state.caseBusy;
  if(!state.historyLoaded)caseTarget.append(el("p","history-empty","Refresh to load saved cases."));
  else if(!cases.length)caseTarget.append(el("p","history-empty",filter==="live"?"No saved live cases found. Choose All saved work to include demonstrations.":"No saved linked cases found."));
  for(const metadata of cases){const button=el("button","history-run-item history-case-item");button.type="button";button.disabled=disabled;const labels=el("span","history-run-labels");labels.append(el("strong","",metadata.label || "Untitled case"),el("span","",metadata.mode==="live"?"Live case":metadata.mode==="demo"?"Invented demo case":"Saved case"));button.append(labels);
    const stages=Number(metadata.stage_count)||0,failures=Number(metadata.failed_attempt_count)||0;button.append(el("span","history-run-preview",`${stages} saved evidence stage${stages===1?"":"s"}${failures?` · ${failures} stopped or failed attempt${failures===1?"":"s"} retained`:""}`),el("small","",historyConditionLabel(metadata.condition)));
    if(stages>0&&metadata.updated_at)button.append(el("small","",`Last stage saved: ${readableHistoryDate(metadata.updated_at)}`));else if(metadata.created_at)button.append(el("small","",`Created: ${readableHistoryDate(metadata.created_at)}`));const caseCost=savedRunCostLabel(metadata.cost_summary);button.append(el("small","history-cost-summary",caseCost.startsWith("Estimated cost:")?caseCost.replace("Estimated cost:","Case total estimate:"):`Case estimate · ${caseCost}`));button.addEventListener("click",()=>openHistoryCase(metadata));caseTarget.append(button);
  }
  $("#case-history-count").textContent=String(cases.length);$("#standalone-history-count").textContent=String(runs.length);
  for(const metadata of runs){const button=el("button",`history-run-item${metadata.partial?" incomplete-history-item":""}`);button.type="button";button.disabled=disabled;button.dataset.runId=metadata.run_id;
    const labels=el("span","history-run-labels");labels.append(el("strong","",historyRunTitle(metadata)),el("span","",historyRunStatus(metadata)));button.append(labels);
    button.append(el("span","history-run-preview",metadata.narrative_preview || "No narrative preview recorded."),el("small","",`${historyConditionLabel(metadata.condition)} · ${historyExecutionLabel(metadata)}`),el("small","",historyTimestamp(metadata)),el("small","history-cost-summary",savedRunCostLabel(metadata.cost_summary)));button.addEventListener("click",()=>openHistoryRun(metadata));target.append(button);
  }
  const suffix=state.historySkipped?` ${state.historySkipped} unreadable record${state.historySkipped===1?" was":"s were"} omitted.`:"";
  $("#run-history-status").textContent=state.historyBusy?"Loading saved work…":state.historyLoaded?`${cases.length} linked case${cases.length===1?"":"s"} · ${runs.length} standalone run${runs.length===1?"":"s"}.${suffix}`:"Open History or refresh to load saved work.";
  $("#refresh-run-history").disabled=disabled;$("#run-history-filter").disabled=disabled;
}
function readableHistoryDate(value) {const date=new Date(value);return Number.isNaN(date.getTime())?value:date.toLocaleString();}
async function refreshRunHistory() {
  if(!state.ready||state.historyBusy||state.busy||state.caseBusy)return;state.historyBusy=true;setNotice("#run-history-error","");renderRunHistory();renderCaseControls();
  try{const response=await api("/api/history");state.runHistory=listValue(response.runs);state.historyCases=listValue(response.cases);state.historySkipped=Number(response.skipped_count)||0;state.historyLoaded=true;}
  catch(error){setNotice("#run-history-error",`Could not load saved run history. ${error.message}`);}
  finally{state.historyBusy=false;renderRunHistory();renderCaseControls();}
}
async function openHistoryRun(metadata) {
  if(!state.ready||state.historyBusy||state.busy||state.caseBusy)return;state.historyBusy=true;setNotice("#run-history-error","");renderRunHistory();renderCaseControls();
  try{const originPage=state.page,result=await api(`/api/runs/${encodeURIComponent(metadata.run_id)}`);if(state.page!==originPage)return;if(state.workflow!=="history")state.historyReturnWorkflow=state.workflow;state.historyView={metadata,result};state.workflow="history";$("#workflow-mode").value="history";$("#history-workflow-option").disabled=false;$("#run-form").hidden=true;$("#linked-case-controls").hidden=true;renderSavedRunView();navigatePage("workspace");}
  catch(error){setNotice("#run-history-error",`Could not open that saved run. ${error.message}`);}
  finally{state.historyBusy=false;renderRunHistory();renderCaseControls();}
}
async function openHistoryCase(metadata) {
  if(!state.ready||state.historyBusy||state.busy||state.caseBusy)return;state.historyBusy=true;setNotice("#run-history-error","");renderRunHistory();renderCaseControls();
  try{const originPage=state.page,record=await api(`/api/cases/${encodeURIComponent(metadata.case_id)}`);if(state.page!==originPage)return;loadCaseRecord(record);navigatePage("workspace");}
  catch(error){setNotice("#run-history-error",`Could not open that saved case. ${error.message}`);}
  finally{state.historyBusy=false;renderRunHistory();renderCaseControls();}
}
function renderSavedRunView() {
  const view=state.historyView;if(!view)return;const {metadata,result}=view,partial=historyIsPartial(result,metadata),replay=/revalidat|replay/i.test(metadata.execution_mode || result.execution_mode || "");
  $("#saved-run-banner").hidden=false;$("#saved-run-title").textContent=result.status==="cancelled"?"Saved stopped run":partial?"Saved incomplete run":replay?"Saved replay / revalidation":"Saved model run";
  $("#saved-run-metadata").textContent=`${runModeLabel(metadata.mode || result.mode)} · ${historyConditionLabel(metadata.condition || result.condition)} · ${historyTimestamp(metadata)}. ${replay?"This is a saved replay/revalidation, not a fresh provider call.":"This read-only view does not call providers."}`;
  if(window.CostUI)window.CostUI.render($("#saved-run-cost"),result.cost_summary || metadata.cost_summary);
  $("#saved-run-narrative").textContent=result.narrative || "No narrative was retained in this saved record.";
  const reports=listValue(result.historical_reports),reportContent=$("#saved-run-history-content");reportContent.replaceChildren();$("#saved-run-history-label").textContent=`Saved historical reports (${reports.length})`;
  if(!reports.length){const condition=metadata.condition || result.condition;reportContent.append(el("p","history-empty",condition==="with_history"?"No historical report text was retained in this saved record.":condition==="without_history"?"This run did not include project-supplied historical reports.":"Historical-report input was not recorded."));}
  reports.forEach((report,index)=>{const article=el("article","saved-history-report");article.append(el("h4","",`Historical report ${index+1}`),el("pre","",stringValue(report)));reportContent.append(article);});
  $("#saved-run-incomplete").hidden=!partial;$("#saved-run-event-list").replaceChildren();
  if(partial){$("#saved-run-failure").textContent=`${result.status==="cancelled"?"This attempt was stopped by user request.":"This attempt did not complete."} ${stringValue(result.error || result.failure || "No failure explanation was recorded.")}`;for(const event of listValue(result.events))$("#saved-run-event-list").append(el("li","",`${humanize(event.stage)} · ${event.actor || "Actor not recorded"} · ${humanize(event.status || "recorded")}`));$("#saved-run-partial-json").textContent=stringValue(result);}
  renderRun(result,{savedHistory:true,partial});$("#flow-caption").textContent=`Read-only saved ${partial?"incomplete ":""}${metadata.mode || result.mode || "model"} run`;$("#saved-run-banner").scrollIntoView({behavior:"smooth",block:"start"});
}

function setBusy(busy) {
  busy=busy||runProgress.pending;state.busy=busy;$("#workspace-new-analysis").disabled=busy;$("#run-button").disabled=busy;$("#load-demo").disabled=busy;
  document.querySelectorAll('#run-form input,#run-form textarea,#run-form select,#add-history').forEach(node=>node.disabled=busy || (node.id==="live-option" && !state.config?.live_available));
  $("#run-button span:first-child").textContent=busy?"Tracing the narrative…":"Trace this narrative";
  updateModeHelp();
  renderCaseControls();
  if(busy){$("#run-state").textContent="Run in progress";$("#run-state").className="status-pill running";announce("Run in progress. Waiting for the local pipeline.");}
}
function updateModeHelp() {
  const live=$("input[name=mode]:checked").value==="live";
  $("#admitted-model-fields").hidden=!live;$("#workspace-task-fields").hidden=!live;
  $("#mode-help").textContent=live?"Uses your saved provider connections. Sends these inputs to your external model providers and incurs API charges. Bayesian inference needs a reviewed network parameterization; otherwise the result will explain its unavailability.":"Fixed invented demonstration with illustrative probabilities. Choose live models for your own narrative.";
  $("#narrative").readOnly=!live;
  document.querySelectorAll(".history-input").forEach(node=>node.readOnly=!live);
  $("#add-history").disabled=state.busy || !live;
}
function updateHistoryVisibility() {
  const withHistory=$("input[name=condition]:checked").value==="with_history";
  $("#history-fields").hidden=!withHistory || Boolean(state.pilotInput?.knowledge_version && withHistory);
  if(withHistory && $("input[name=mode]:checked").value==="demo" && state.demo?.historical_report){
    $("#history-list").replaceChildren();addHistory(state.demo.historical_report);
  }
  updateModeHelp();
}
function addHistory(text="") {const count=document.querySelectorAll(".history-input").length+1;const textarea=el("textarea","history-input");textarea.id=`history-${count}`;textarea.rows=5;textarea.placeholder="Paste a complete historical report…";textarea.setAttribute("aria-label",`Complete historical report ${count}`);textarea.value=text;textarea.readOnly=$("input[name=mode]:checked").value==="demo";$("#history-list").append(textarea);return textarea;}
function captureDraft() {state.drafts[state.activeMode]={narrative:$("#narrative").value,reports:[...document.querySelectorAll(".history-input")].map(node=>node.value),admittedModel:$("#admitted-model").value,task:{task_type:$("#workspace-task-type").value,question:$("#workspace-task-question").value,observation_cutoff:$("#workspace-task-cutoff").value,forecast_event:$("#workspace-forecast-event").value,forecast_horizon:$("#workspace-forecast-horizon").value}};}
function switchMode() {
  captureDraft();const nextMode=$("input[name=mode]:checked").value;
  const draft=nextMode==="demo"?{narrative:state.demo?.narrative || "",reports:state.demo?.historical_reports || (state.demo?.historical_report?[state.demo.historical_report]:[])}:state.drafts.live || {narrative:"",reports:[]};
  $("#narrative").value=draft.narrative;$("#history-list").replaceChildren();
  $("#admitted-model").value=draft.admittedModel || "";if(draft.task)restoreWorkspaceTask(draft.task);
  for(const report of draft.reports.length?draft.reports:[""])addHistory(report);
  state.activeMode=nextMode;updateModeHelp();updateHistoryVisibility();
}
async function loadDemo() {
  try {if(state.activeMode==="live")captureDraft();state.demo=state.demo || await api("/api/demo");$("#narrative").value=state.demo.narrative || "";
    const reports=state.demo.historical_reports?.length?state.demo.historical_reports:state.demo.historical_report?[state.demo.historical_report]:[];
    if(reports.length){$("#history-list").replaceChildren();for(const text of reports)addHistory(text);}
    $("input[name=mode][value=demo]").checked=true;state.activeMode="demo";updateModeHelp();setNotice("#run-error","");
  }catch(error){setNotice("#run-error",`Could not load the invented example. ${error.message}`);}
}
function restoreWorkspaceTask(task) {
  if(!task)return;
  for(const [key,id] of Object.entries({task_type:"workspace-task-type",question:"workspace-task-question",observation_cutoff:"workspace-task-cutoff",forecast_event:"workspace-forecast-event",forecast_horizon:"workspace-forecast-horizon"}))$("#"+id).value=task[key] || "";
  $("#workspace-prognosis-fields").hidden=task.task_type!=="prognosis";
}
function workspaceTask() {
  const kind=$("#workspace-task-type").value, question=$("#workspace-task-question").value.trim(), cutoff=$("#workspace-task-cutoff").value.trim();
  const future=kind==="prognosis", forecast_event=future?$("#workspace-forecast-event").value.trim():null, forecast_horizon=future?$("#workspace-forecast-horizon").value.trim():null;
  if(!question||!cutoff||future&&(!forecast_event||!forecast_horizon))throw Error("Enter the exact question and available-information boundary. Prognosis also needs a future event and prediction horizon.");
  return {task_type:kind,question,observation_cutoff:cutoff,forecast_event,forecast_horizon};
}
$("#workspace-task-type").addEventListener("change",()=>{const future=$("#workspace-task-type").value==="prognosis";$("#workspace-prognosis-fields").hidden=!future;});
$("#run-form").addEventListener("submit",async event=>{
  event.preventDefault();if(state.busy)return;
  const narrative=$("#narrative").value.trim();const mode=$("input[name=mode]:checked").value;const condition=$("input[name=condition]:checked").value;
  const historical_reports=condition==="with_history"?[...document.querySelectorAll(".history-input")].map(node=>node.value).filter(text=>text.trim()):[];
  if(!narrative){setNotice("#run-error","Enter a current-case narrative first.");return;}
  if(condition==="with_history" && !historical_reports.length && !state.pilotInput?.knowledge_version){setNotice("#run-error","Add at least one complete historical report for this condition.");return;}
  if(mode==="live" && !state.config?.live_available){setNotice("#run-error","Live provider connections are unavailable. The invented demo remains available.");return;}
  let task; if(mode==="live"){try{task=workspaceTask();}catch(error){setNotice("#run-error",error.message);return;}}
  let admittedModel;
  if(mode==="live" && $("#admitted-model").value.trim()){try{admittedModel=JSON.parse($("#admitted-model").value);}catch{setNotice("#run-error","The reviewed model package must be valid JSON.");return;}}
  setNotice("#run-error","");$("#partial-run").hidden=true;setBusy(true);
  const progress_id=startRunProgress();let runSucceeded=false;
  try{const payload={mode,narrative,condition,historical_reports,progress_id};if(task)payload.task=task;if(state.pilotInput?.narrative===narrative && mode==="live"){payload.input_source={...state.pilotInput.input_source};if(condition==="with_history" && state.pilotInput.knowledge_version)payload.knowledge_version=state.pilotInput.knowledge_version;}if(admittedModel!==undefined)payload.admitted_model=admittedModel;runProgress.lastAttempt={kind:"standalone",payload:{...payload}};const run=await api("/api/run",{method:"POST",body:JSON.stringify(payload)});runSucceeded=true;state.standaloneRun=run;renderRun(run);}
  catch(error){showRunFailure(error);setNotice("#run-error",error.message);$("#run-state").textContent=runProgress.cancelled?"Stopped by user":"Latest attempt failed";$("#run-state").className=`status-pill ${runProgress.cancelled?"stopped":"failed"}`;
    if(error.partial){$("#partial-run").hidden=false;$("#partial-run-json").textContent=stringValue(error.partial);}
    setNotice("#run-notice",state.run?(runProgress.cancelled?"LATEST ATTEMPT STOPPED · The tree and comparison below show the previous saved run.":"LATEST ATTEMPT FAILED · The tree and comparison below still show the previous completed run. Inspect the incomplete trace beside the input for this attempt’s recorded events."):runProgress.cancelled?"ATTEMPT STOPPED · No completed model output is available.":"ATTEMPT FAILED · No completed model output is available. Inspect any returned incomplete trace beside the input.");
    announce(runProgress.cancelled?"Run stopped by user.":`Run failed. ${error.message}`);}
  finally{await finishRunProgress(runSucceeded);setBusy(false);}
});
$("#workspace-new-analysis").addEventListener("click",()=>{if(state.busy||runProgress.pending)return;state.pilotInput=null;state.standaloneRun=null;$("#narrative").value="";clearRunDisplay();$("#narrative").focus();});
$("#stop-active-run").addEventListener("click",requestRunStop);
$("#refresh-active-progress").addEventListener("click",()=>{if(runProgress.id&&runProgress.pending){runProgress.running=true;pauseRunProgress();pollRunProgress(runProgress.id);}});
$("#retry-same-input").addEventListener("click",reviewRetryInput);
$("#start-new-case").addEventListener("click",prepareNewCase);
$("#workflow-mode").addEventListener("change",switchWorkflow);
$("#refresh-run-history").addEventListener("click",refreshRunHistory);
$("#run-history-filter").addEventListener("change",renderRunHistory);
$("#open-history").addEventListener("click",()=>navigatePage("history"));
$("#open-research").addEventListener("click",()=>navigatePage("research"));
$("#open-workspace").addEventListener("click",()=>{navigatePage("workspace");closeViewMenu(true);});
$("#open-multiple-runs").addEventListener("click",()=>{navigatePage("batch");closeViewMenu(true);});
$("#open-maha-expectations").addEventListener("click",()=>showExpectations("maha"));
$("#open-pranav-expectations").addEventListener("click",()=>showExpectations("pranav"));
$("#open-jesse-expectations").addEventListener("click",()=>showExpectations("jesse"));
$("#view-switcher-trigger").addEventListener("click",toggleViewMenu);
$("#view-switcher-trigger").addEventListener("keydown",handleViewMenuKey);
$("#view-switcher-menu").addEventListener("keydown",handleViewMenuKey);
document.addEventListener("click",event=>{if(viewMenu.open&&!$("#view-switcher").contains(event.target))closeViewMenu(false);});
document.addEventListener("focusin",event=>{if(viewMenu.open&&!$("#view-switcher").contains(event.target))closeViewMenu(false);});
$("#batch-back").addEventListener("click",()=>navigatePage("workspace"));
$("#open-settings").addEventListener("click",()=>navigatePage("settings"));
$("#settings-back").addEventListener("click",()=>navigatePage("workspace"));
$("#research-back").addEventListener("click",()=>navigatePage("workspace"));
$("#history-back").addEventListener("click",()=>navigatePage("workspace"));
$(".brand").addEventListener("click",event=>{event.preventDefault();navigatePage("workspace");});
window.addEventListener("hashchange",pageFromHash);
$("#return-to-work").addEventListener("click",()=>{if(state.historyBusy||state.busy||state.caseBusy)return;$("#workflow-mode").value=state.historyReturnWorkflow==="standalone"?"standalone":"linked";switchWorkflow();});
$("#load-staged-demo").addEventListener("click",()=>caseAction("Creating a staged invented demonstration…",async()=>{
  const fixture=state.caseDemo || await api("/api/case-demo");state.caseDemo=fixture;
  const record=await api("/api/cases",{method:"POST",body:JSON.stringify({label:fixture.label,mode:fixture.mode || "demo",condition:fixture.condition || "without_history"})});loadCaseRecord(record);
  if(!fixture.stages?.[0])throw Error("The staged demonstration has no first evidence stage.");await appendCaseEvidence(fixture.stages[0].evidence);
}));
$("#next-demo-stage").addEventListener("click",()=>caseAction("Adding the next invented evidence stage…",async()=>{
  const fixture=state.caseDemo || await api("/api/case-demo");state.caseDemo=fixture;const index=listValue(state.caseRecord?.stages).length;
  if(!fixture.stages?.[index])throw Error("All supplied demonstration stages are already saved.");await appendCaseEvidence(fixture.stages[index].evidence);
}));
$("#refresh-cases").addEventListener("click",()=>caseAction("Loading saved cases…",refreshCases));
$("#saved-case-select").addEventListener("change",renderCaseControls);
$("#open-saved-case").addEventListener("click",()=>caseAction("Opening the saved case…",async()=>{const id=$("#saved-case-select").value;if(!id)throw Error("Select a saved case first.");loadCaseRecord(await api(`/api/cases/${encodeURIComponent(id)}`));}));
$("#case-stage-select").addEventListener("change",event=>selectCaseStage(event.target.value));
$("#previous-stage").addEventListener("click",()=>{const context=caseContext();if(context&&context.index>0)selectCaseStage(context.stages[context.index-1].stage_id);});
$("#next-stage").addEventListener("click",()=>{const context=caseContext();if(context&&context.index<context.stages.length-1)selectCaseStage(context.stages[context.index+1].stage_id);});
$("#case-condition").addEventListener("change",()=>{$("#case-history-fields").hidden=$("#case-condition").value!=="with_history";});
$("#add-case-history").addEventListener("click",()=>{const textarea=el("textarea","case-history-input");textarea.rows=4;textarea.setAttribute("aria-label",`Complete historical report ${document.querySelectorAll(".case-history-input").length+1}`);$("#case-history-list").append(textarea);textarea.focus();});
$("#create-live-case").addEventListener("click",()=>caseAction("Creating an empty live case…",async()=>{
  const label=$("#new-case-label").value.trim();if(!label)throw Error("Give the live case a label first.");const condition=$("#case-condition").value;
  const reports=condition==="with_history"?[...document.querySelectorAll(".case-history-input")].map(node=>node.value).filter(text=>text.trim()):[];if(condition==="with_history"&&!reports.length)throw Error("Add at least one complete historical report for this condition.");
  const record=await api("/api/cases",{method:"POST",body:JSON.stringify({label,mode:"live",condition,historical_reports:reports})});loadCaseRecord(record);
}));
for(const id of ["case-new-evidence","case-evidence-source","case-evidence-uncertainty"])$("#"+id).addEventListener("input",renderCaseControls);
$("#submit-case-evidence").addEventListener("click",()=>caseAction("Submitting new evidence through the live models…",async()=>{
  const text=$("#case-new-evidence").value;if(!text.trim())throw Error("Enter the new observation first.");const source=$("#case-evidence-source").value.trim(),uncertainty=$("#case-evidence-uncertainty").value.trim();
  const signature=JSON.stringify([state.caseRecord?.case_id,text,source,uncertainty]);
  if(state.pendingCaseEvidence?.signature!==signature){const evidence={id:`obs-${crypto.randomUUID()}`,text};if(source)evidence.source=source;if(uncertainty)evidence.uncertainty=uncertainty;state.pendingCaseEvidence={signature,evidence};}
  await appendCaseEvidence([state.pendingCaseEvidence.evidence]);state.pendingCaseEvidence=null;$("#case-new-evidence").value="";$("#case-evidence-source").value="";$("#case-evidence-uncertainty").value="";
}));
$("#download-case").addEventListener("click",()=>{if(!state.caseRecord)return;const blob=new Blob([JSON.stringify(state.caseRecord,null,2)],{type:"application/json"}),url=URL.createObjectURL(blob),link=el("a");link.href=url;link.download=`aviation-case-${state.caseRecord.case_id}.json`;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);});
$("#load-demo").addEventListener("click",loadDemo);
$("#add-history").addEventListener("click",()=>addHistory().focus());
document.querySelectorAll('input[name="mode"]').forEach(node=>node.addEventListener("change",switchMode));
document.querySelectorAll('input[name="condition"]').forEach(node=>node.addEventListener("change",updateHistoryVisibility));
$("#comparison-node").addEventListener("click",()=>inspect("comparison"));
$("#specialist-role").addEventListener("change",event=>{state.updateRole=event.target.value;renderSpecialistUpdates();});
$("#network-section").addEventListener("toggle",()=>{$(".network-expand-label").textContent=$("#network-section").open?"Collapse network":"Expand network";if($("#network-section").open)renderNetwork();});
if(typeof ResizeObserver!=="undefined")new ResizeObserver(entries=>{const width=Math.floor(entries[0]?.contentRect.width || 0);if($("#network-section").open && width>0 && Math.abs(width-(state.networkWidth || 0))>1)renderNetwork();}).observe($("#network-viewport"));
$("#download-run").addEventListener("click",()=>{
  if(!state.run)return;const blob=new Blob([JSON.stringify(state.run,null,2)],{type:"application/json"});const url=URL.createObjectURL(blob);const link=el("a");link.href=url;link.download=`aviation-twin-${state.run.run_id || "run"}.json`;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
});
async function initialize() {
  renderTree();renderCaseControls();
  try{state.config=await api("/api/config");$("#live-option").disabled=!state.config.live_available;renderTree();
    if(!state.config.live_available)$("#live-option").closest("label").title="Live provider connections are unavailable.";
    await loadDemo();state.ready=true;$("#case-action-status").textContent="Ready to load or create a case.";switchWorkflow();pageFromHash();
  }catch(error){$("#live-option").disabled=true;setNotice("#connection-error",`The local API is unavailable. Start the V3 server and reload this page. ${error.message}`);}
}
initialize();

function clearPreparedInputSource() {
  if(!state.pilotInput)return;
  state.pilotInput=null;
  updateHistoryVisibility();
  document.dispatchEvent(new CustomEvent("realpilot:cleared"));
}
$("#narrative").addEventListener("input",clearPreparedInputSource);
$("#workflow-mode").addEventListener("change",clearPreparedInputSource);
document.querySelectorAll('input[name="mode"]').forEach(node=>node.addEventListener("change",clearPreparedInputSource));
window.canLoadReviewedPilotInput=()=>state.ready&&!state.busy&&!state.caseBusy&&!state.historyBusy&&!runProgress.pending&&!runProgress.running;
window.loadReviewedPilotInput=function(payload) {
  if(!window.canLoadReviewedPilotInput())throw Error("Wait for the current work to finish before loading another case.");
  if(!payload||typeof payload.narrative!=="string"||!payload.narrative.trim()||!payload.case_id||!payload.stage_id||!payload.provenance?.contract_sha256)throw Error("The reviewed case input is incomplete. Refresh the case list.");
  captureDraft();
  navigatePage("workspace");$("#workflow-mode").value="standalone";switchWorkflow();
  $("input[name=mode][value=live]").checked=true;switchMode();
  $(payload.knowledge_version?'input[name=condition][value=with_history]':'input[name=condition][value=without_history]').checked=true;
  $("#narrative").value=payload.narrative;$("#admitted-model").value="";
  $("#history-list").replaceChildren();addHistory("");
  state.pilotInput={narrative:payload.narrative.trim(),knowledge_version:payload.knowledge_version||null,input_source:{case_id:payload.case_id,stage_id:payload.stage_id,contract_sha256:payload.provenance.contract_sha256}};
  updateHistoryVisibility();
  captureDraft();state.standaloneRun=null;pauseRunProgress();runProgress.last=null;runProgress.lastAttempt=null;
  $("#run-progress-panel").hidden=true;$("#partial-run").hidden=true;setNotice("#run-error","");clearRunDisplay();
  $("#input-summary").textContent=payload.narrative;
  $("#run-state").textContent="Real observations loaded · not run";
  setNotice("#run-notice","REAL DEVELOPMENT INPUT · No run has started. This retrospective source is ready for inspection; a causal Bayesian model has not been supplied.");
  document.dispatchEvent(new CustomEvent("realpilot:loaded",{detail:payload}));
  $("#narrative").focus();return true;
};

window.refreshProviderConfiguration = async function () {
  const config = await api("/api/config");
  state.config = config;
  $("#live-option").disabled = !config.live_available;
  $("#live-option").closest("label").title = config.live_available ? "" : "Live provider connections are unavailable.";
  renderTree();
  updateModeHelp();
};
