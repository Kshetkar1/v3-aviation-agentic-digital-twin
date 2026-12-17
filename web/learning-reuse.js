/* Explicit references to compatible original notebooks; never copies or learns. */
"use strict";
(() => {
  const $=id=>document.getElementById('learning-reuse-'+id);
  if(!document.getElementById('learning-reuse'))return;
  const S={study:null,candidates:[],records:[],busy:false,serial:0,uncertain:false};
  const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);return n;};
  const root=()=>`/api/studies/${encodeURIComponent(S.study.study_id)}/learning-lineages`;
  const candidate=()=>S.candidates.find(r=>r.source_plan_id===$('source').value);
  const active=()=>S.busy||window.StudyExecutionUI?.isActive?.()||window.StudyLearningUI?.isActive?.();
  function error(text=''){$('error').textContent=text;$('error').hidden=!text;}
  function message(text){$('status').textContent=text;}
  function controls(){const busy=active(),c=candidate(),frozen=$('mode').value==='frozen_snapshot';
    for(const id of ['source','mode','record'])$(id).disabled=busy||!S.study;
    $('refresh').disabled=busy||!S.study;
    $('save').disabled=busy||S.uncertain||!c||(frozen?!c.latest_version_id:!c.continuation_available);
    $('apply').disabled=busy||S.uncertain||!S.records.some(r=>r.sha256===$('record').value);
    $('description').textContent=!c?'Choose an existing compatible notebook.':frozen?`Use only these ${c.completed_reports} saved reports out of ${c.report_count}. A partial snapshot will not be called completed full-history learning.`:`Reuse ${c.completed_reports} completed reports and continue from the next original report, up to ${c.report_count}. This link starts no learning or predictions.`;
  }
  async function request(url,options={}){let response;try{response=await fetch(url,{...options,headers:{'Content-Type':'application/json'}});}catch(_){const e=Error('The response was lost. Refresh saved links before retrying.');e.uncertain=options.method==='POST';throw e;}
    let data;try{data=await response.json();}catch(_){const e=Error('The saved link could not be confirmed. Refresh before retrying.');e.uncertain=options.method==='POST';throw e;}
    if(!data||typeof data!=="object"||Array.isArray(data)){const e=Error("The response is malformed. Refresh saved records before retrying.");e.uncertain=options.method==="POST";throw e;}
    if(!response.ok||data.error){const e=Error(data.error||'The learning link could not be read.');e.uncertain=response.status>=500||data.save_status==='unconfirmed';throw e;}return data;
  }
  function renderRecords(){const previous=$('record').value;$('record').replaceChildren();const empty=node('option','Choose a saved learning link');empty.value='';$('record').append(empty);for(const r of S.records){const option=node('option',`${r.mode==='frozen_snapshot'?'Frozen snapshot':'Continue original learning'} · ${r.starting_completed_reports} reports already learned`);option.value=r.sha256;$('record').append(option);}$('record').value=S.records.some(r=>r.sha256===previous)?previous:'';controls();}
  async function refresh(){if(!S.study||active())return;S.busy=true;controls();error();const serial=S.serial;
    try{const data=await request(root());if(serial!==S.serial)return;if(data.study_id!==S.study.study_id||!Array.isArray(data.candidates)||!Array.isArray(data.records))throw Error('The learning catalog does not match this study.');S.candidates=data.candidates;S.records=data.records;S.uncertain=false;
      const previous=$('source').value;$('source').replaceChildren();const empty=node('option','Choose existing learning');empty.value='';$('source').append(empty);for(const c of S.candidates){const option=node('option',`${c.completed_reports} of ${c.report_count} reports · ${c.model_identity?.model_id||'saved model'} · ${c.source_plan_id.slice(0,8)}`);option.value=c.source_plan_id;$('source').append(option);}$('source').value=S.candidates.some(c=>c.source_plan_id===previous)?previous:'';renderRecords();message('Compatible learning metadata loaded. No reports were copied, learned, or approved.');
    }catch(e){if(serial===S.serial)error(e.message);}finally{if(serial===S.serial){S.busy=false;controls();}}
  }
  async function save(){controls();if($('save').disabled)return;S.busy=true;controls();error();const serial=S.serial,c=candidate(),mode=$('mode').value;
    try{const record=await request(root(),{method:'POST',body:JSON.stringify({source_plan_id:c.source_plan_id,mode,starting_version_id:c.latest_version_id})});if(serial!==S.serial)return;
      if(!/^[a-f0-9]{64}$/.test(record.sha256||'')||record.target_study_id!==S.study.study_id||record.source_plan_id!==c.source_plan_id||record.mode!==mode||record.starting_version_id!==c.latest_version_id){const e=Error('The saved learning link could not be verified. Refresh before retrying.');e.uncertain=true;throw e;}
      S.records=[record,...S.records.filter(r=>r.sha256!==record.sha256)];renderRecords();$('record').value=record.sha256;message('Learning link saved. Choose Use this learning link, then save execution configuration. No run started.');
    }catch(e){if(serial===S.serial){S.uncertain=e.uncertain===true;error(e.message);}}finally{if(serial===S.serial){S.busy=false;controls();}}
  }
  $('refresh').addEventListener('click',refresh);$('save').addEventListener('click',save);
  $('apply').addEventListener('click',()=>{try{window.StudyExecutionUI.stageLearningLineage(S.study.study_id,$('record').value);message('Link added to execution settings. Save that configuration before preparing the study.');}catch(e){error(e.message);}});
  for(const id of ['source','mode','record'])$(id).addEventListener('change',controls);
  window.LearningReuseUI={setStudy(study){S.serial++;S.study=study;S.records=[];S.candidates=[];S.uncertain=false;S.busy=false;document.getElementById('learning-reuse').hidden=!study;renderRecords();if(study)refresh();}};controls();
})();
