/* Forecast review metadata and explicit imports; no prediction or answer lookup. */
"use strict";
(() => {
  const $=id=>document.getElementById(id);
  if(!$("study-prognosis"))return;
  const S={study:null,records:[],busy:false,serial:0,fileSerial:0,uncertain:false};
  const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);return n;};
  const root=()=>`/api/studies/${encodeURIComponent(S.study.study_id)}`;
  const task=()=>$("study-prognosis-task").value;
  const record=()=>$("study-prognosis-record").value;
  const locked=()=>S.busy||window.StudyExecutionUI?.isActive?.()||window.StudyLearningUI?.isActive?.();
  function message(text){$("study-prognosis-status").textContent=text;}
  function error(text=""){$("study-prognosis-error").textContent=text;$("study-prognosis-error").hidden=!text;}
  function controls(){
    const busy=locked();
    for(const id of ["task","record","kind","file","json","confirm"])$("study-prognosis-"+id).disabled=busy;
    $("study-prognosis-refresh").disabled=busy||!S.study;
    $("study-prognosis-source").disabled=busy||!task();
    for(const id of ["inspect","apply"])$("study-prognosis-"+id).disabled=busy||S.uncertain||!record();
    $("study-prognosis-save").disabled=busy||S.uncertain||!task()||!$("study-prognosis-json").value.trim()||!$("study-prognosis-confirm").checked||($("study-prognosis-kind").value==="outcome"&&!record());
  }
  async function request(url,options={}){
    let response;try{response=await fetch(url,{...options,headers:{"Content-Type":"application/json"}});}catch(_){const e=Error("Connection lost. Refresh saved records before retrying; the save may have completed.");e.uncertain=options.method==="POST";throw e;}
    let data;try{data=await response.json();}catch(_){const e=Error("The save or response could not be confirmed. Refresh before retrying.");e.uncertain=true;throw e;}
    if(!data||typeof data!=="object"||Array.isArray(data)){const e=Error("The response is malformed. Refresh saved records before retrying.");e.uncertain=options.method==="POST";throw e;}
    if(!response.ok||data.error){const e=Error(data.error||"Forecast review request failed.");e.uncertain=response.status>=500||data.save_status==="unconfirmed";throw e;}return data;
  }
  function renderRecords(){
    const select=$("study-prognosis-record"),old=select.value;select.replaceChildren();
    const blank=node("option","Choose a saved forecast review");blank.value="";select.append(blank);
    for(const r of S.records.filter(r=>r.task_id===task())){const id=r.review_sha256||r.sha256;const o=node("option",`${r.question||r.task?.question||"Reviewed forecast"} · ${String(id).slice(0,12)}`);o.value=id;select.append(o);}
    select.value=[...select.options].some(o=>o.value===old)?old:"";controls();
  }
  function clear(){S.serial++;S.fileSerial++;$("study-prognosis-clues").replaceChildren();$("study-prognosis-original").replaceChildren();$("study-prognosis-source-panel").hidden=true;$("study-prognosis-confirm").checked=false;$("study-prognosis-json").value="";$("study-prognosis-file").value="";renderRecords();}
  async function refresh(){
    if(!S.study||locked())return;S.busy=true;controls();error();const serial=S.serial;
    try{const data=await request(root()+"/prognosis-reviews");if(serial!==S.serial)return;
      if(data.study_id!==S.study.study_id||!Array.isArray(data.tasks)||!Array.isArray(data.records)||data.outcome_text_returned!==false)throw Error("Forecast metadata could not be verified.");
      S.records=data.records;const select=$("study-prognosis-task"),old=select.value;select.replaceChildren();const blank=node("option","Choose a task");blank.value="";select.append(blank);
      for(const t of data.tasks){const o=node("option",`${t.task_id} · ${t.event_date||"date not recorded"}`);o.value=t.task_id;select.append(o);}select.value=data.tasks.some(t=>t.task_id===old)?old:"";
      S.uncertain=false;$("study-prognosis-confirm").checked=false;renderRecords();message(`${data.records.length} saved forecast reviews. Saving a diagnosis review does not approve a forecast. No model call was made.`);
    }catch(e){if(serial===S.serial)error(e.message);}finally{if(serial===S.serial){S.busy=false;controls();}}
  }
  async function inspect(source=false){
    if(locked()||!S.study||(source?!task():!record()))return;S.busy=true;controls();error();const serial=S.serial;
    try{const data=await request(source?`/api/real-research/${encodeURIComponent(S.study.package_id)}/tasks/${encodeURIComponent(task())}/review-source`:root()+`/prognosis-reviews?review_id=${encodeURIComponent(record())}`);if(serial!==S.serial)return;
      if(source){if(data.task_id!==task()||data.package_id!==S.study.package_id||!data.fields)throw Error("Original source identity differs.");const host=$("study-prognosis-original");host.replaceChildren();for(const f of ["narr_accp","narr_accf"]){host.append(node("h3",f));const box=node("textarea");box.readOnly=true;box.rows=6;box.className="case-input";box.value=data.fields[f]||"";host.append(box);}$("study-prognosis-source-panel").hidden=false;}
      else{if(data.study_id!==S.study.study_id||data.outcome_text_returned!==false)throw Error("Forecast response differs from selected study.");const r=data.record,host=$("study-prognosis-clues");host.replaceChildren();host.append(node("h3",r.task.question),node("p",`Stop reading at: ${r.task.observation_cutoff}`),node("p",`Predict: ${r.task.forecast_event}. Through: ${r.task.forecast_horizon||"not recorded"}`));if(r.selection_commitment)host.append(node("p","Bound to the saved early-question commitment. Its question, cutoff, horizon and source are rechecked when this review is used."));host.append(node("p",r.observation_text),node("p","Later outcome remains private until both predictions are locked."));}
    }catch(e){if(serial===S.serial)error(e.message);}finally{if(serial===S.serial){S.busy=false;controls();}}
  }
  async function save(){
    controls();if($("study-prognosis-save").disabled)return;S.busy=true;controls();error();const serial=S.serial;
    try{const payload=JSON.parse($("study-prognosis-json").value),outcome=$("study-prognosis-kind").value==="outcome";
      if(!payload||typeof payload!=="object"||Array.isArray(payload))throw Error("Import one reviewed record object.");
      const body=outcome?{review_id:record(),payload}:{task_id:task(),payload};
      const data=await request(root()+(outcome?"/prognosis-outcomes":"/prognosis-reviews"),{method:"POST",body:JSON.stringify(body)});if(serial!==S.serial)return;
      const valid=outcome?data.saved===true&&data.study_id===S.study.study_id&&data.review_id===record()&&data.outcome_text_returned===false:data.approved===true&&data.study_id===S.study.study_id&&data.task_id===task()&&data.stage_id==="approved_forecast"&&/^[a-f0-9]{64}$/.test(data.review_sha256||"");
      if(!valid){const e=Error("The saved record response could not be verified. Refresh before retrying.");e.uncertain=true;throw e;}
      $("study-prognosis-confirm").checked=false;$("study-prognosis-json").value="";$("study-prognosis-file").value="";
      if(!outcome){S.records=[data,...S.records.filter(r=>(r.review_sha256||r.sha256)!==(data.review_sha256||data.sha256))];renderRecords();$("study-prognosis-record").value=data.review_sha256||data.sha256;}
      message(outcome?"Private later outcome saved. Its text is not displayed or released to predicting agents.":"Forecast input saved. Select Use this forecast review, then save the execution configuration. No run started.");
    }catch(e){if(serial===S.serial){S.uncertain=e.uncertain===true;error(e.message);}}finally{if(serial===S.serial){S.busy=false;controls();}}
  }
  $("study-prognosis-file").addEventListener("change",async()=>{const f=$("study-prognosis-file").files?.[0],serial=S.serial,n=++S.fileSerial;$("study-prognosis-confirm").checked=false;$("study-prognosis-json").value="";if(!f)return;try{if(f.size>2000000)throw Error("Choose a reviewed JSON file smaller than 2 MB.");const text=await f.text();JSON.parse(text);if(serial===S.serial&&n===S.fileSerial)$("study-prognosis-json").value=text;}catch(e){if(serial===S.serial&&n===S.fileSerial)error(e.message);}finally{controls();}});
  $("study-prognosis-task").addEventListener("change",clear);
  $("study-prognosis-record").addEventListener("change",()=>{$("study-prognosis-clues").replaceChildren();controls();});
  $("study-prognosis-refresh").addEventListener("click",refresh);
  $("study-prognosis-source").addEventListener("click",()=>inspect(true));
  $("study-prognosis-inspect").addEventListener("click",()=>inspect(false));
  $("study-prognosis-save").addEventListener("click",save);
  $("study-prognosis-apply").addEventListener("click",()=>{try{window.StudyExecutionUI.stagePrognosisReview(S.study.study_id,task(),record());message("Forecast review added to the execution form. Save configuration before running.");}catch(e){error(e.message);}});
  $("study-prognosis-json").addEventListener("input",()=>{S.fileSerial++;$("study-prognosis-confirm").checked=false;});
  for(const id of ["json","confirm","kind"])$("study-prognosis-"+id).addEventListener("input",controls);
  window.StudyPrognosisUI={setStudy(study){S.study=study?.task_type==="prognosis"?study:null;S.records=[];S.busy=false;S.uncertain=false;clear();$("study-prognosis").hidden=!S.study;if(S.study)refresh();}};controls();
})();
