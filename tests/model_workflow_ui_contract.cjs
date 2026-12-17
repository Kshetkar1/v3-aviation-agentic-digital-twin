const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class E{constructor(){this.children=[];this.events={};this.value='';this.textContent='';this.checked=false;this.disabled=false;}append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}addEventListener(k,f){this.events[k]=f}fire(k='click'){if(!this.disabled)return this.events[k]?.({preventDefault(){}})}}
const ids=new Map([...fs.readFileSync('web/index.html','utf8').matchAll(/id="([^"]+)"/g)].map(x=>[x[1],new E()])),f=id=>ids.get(id),calls=[];
const contractId='a'.repeat(64),prepId='b'.repeat(64),snapId='c'.repeat(64),updateId='d'.repeat(64),admissionId='e'.repeat(64);let fail=false;
const definition={sha256:contractId,model_id:'reviewed-model',label:'Test definition',readiness:{population:'unreviewed',coding:'unreviewed',applicability:'unreviewed'},nodes:[]};
const preparation={sha256:prepId,readiness:{status:'ready_for_parameter_review'},questions:[{question:'Does the stated feature occur?',node_id:'feature'}]};
const snapshot={sha256:snapId,condition:'without_history',status:'estimated'},updated={...snapshot,sha256:updateId};
const context={document:{getElementById:id=>ids.get(id),createElement:()=>new E()},window:{},fetch:async(url,options={})=>{calls.push({url,method:options.method||'GET',body:options.body&&JSON.parse(options.body)});let data;
 if(url==='/api/models/catalog')data={models:[definition]};
 else if(url==='/api/models/contracts'&&options.method==='POST'){data={...JSON.parse(options.body).contract,sha256:contractId};Object.assign(definition,data);}
 else if(url.startsWith('/api/models/contracts/'))data=definition;
 else if(url==='/api/models/preparations'&&options.method==='POST')data=preparation;
 else if(url.endsWith('/elicit')){if(fail)throw Error('Response lost');data=snapshot;}
 else if(url.endsWith('/status'))data={status:'failed',provider_calls:1,in_flight_question:'q1',completed_estimates:{}};
 else if(url.endsWith('/updates'))data=updated;
 else if(url.endsWith('/admission'))data={sha256:admissionId,snapshot_id:updateId,package:{review:JSON.parse(options.body).review}};
 else if(url===`/api/models/preparations/${prepId}`)data=preparation;
 else if(url===`/api/models/snapshots/${snapId}`)data=snapshot;
 else if(url===`/api/models/snapshots/${updateId}`)data=updated;else throw Error('Unexpected '+url);
 return {ok:true,json:async()=>structuredClone(data)};}};
vm.createContext(context);vm.runInContext(fs.readFileSync('web/model-workbench.js','utf8'),context);const tick=()=>new Promise(setImmediate),click=async id=>{await f(id).fire();await tick();};
(async()=>{
 assert.equal(calls.length,0);assert(f('model-elicit').disabled);assert.equal(f('model-admission-review').value,'');
 f('model-contract-select').value=contractId;await f('model-contract-select').fire('change');await click('model-copy-definition');let draft=JSON.parse(f('model-definition-json').value);assert.equal(draft.readiness.coding,'unreviewed','Copy must not manufacture review');
 draft.readiness={population:'reviewed',coding:'reviewed',applicability:'reviewed'};f('model-definition-json').value=JSON.stringify(draft);await click('model-contract-save');assert(!('sha256' in calls.find(c=>c.url==='/api/models/contracts').body.contract));
 const before=calls.length;await click('model-prepare');assert.equal(calls.length,before,'Empty source context is not posted');f('model-context-json').value=JSON.stringify({condition:'without_history',sources:[]});await click('model-prepare');assert(f('model-elicit').disabled,'Preparation does not authorize paid calls');
 f('model-elicit-consent').checked=true;f('model-elicit-consent').fire('change');fail=true;await click('model-elicit');assert(f('model-elicit').disabled);let charged=calls.filter(c=>c.url.endsWith('/elicit')).length;await click('model-elicit');assert.equal(calls.filter(c=>c.url.endsWith('/elicit')).length,charged);
 await click('model-status-refresh');assert(!f('model-retry-label').hidden);assert(f('model-elicit').disabled,'Unknown request requires separate acknowledgement');f('model-retry-confirm').checked=true;f('model-retry-confirm').fire('change');fail=false;await click('model-elicit');assert.equal(calls.filter(c=>c.url.endsWith('/elicit')).at(-1).body.retry_unconfirmed,true);assert(f('model-elicit').disabled,'Completed estimates do not rerun automatically');
 f('model-update-records').value='[]';f('model-update-strengths').value='{"row":3}';f('model-update-review').value='{"reviewer":"Named reviewer"}';await click('model-update');assert.deepEqual(calls.find(c=>c.url.endsWith('/updates')).body.prior_strengths,{row:3});
 f('model-admission-review').value=JSON.stringify({status:'reviewed',reviewer:'Named reviewer',scope:'Declared scope',parameter_sources:['parameter-snapshot:'+updateId]});await click('model-admit');const attachments=context.window.ModelWorkbench.executionAttachments();assert.equal(attachments.baseline_snapshot_id,updateId);assert.equal(attachments.baseline_admission_id,admissionId);assert.equal(attachments.model_contract_id,contractId);
 console.log('PASS: explicit model workflow, no approval defaults, paid consent and unknown retry, exact saved attachments.');
})().catch(e=>{console.error(e);process.exitCode=1});
