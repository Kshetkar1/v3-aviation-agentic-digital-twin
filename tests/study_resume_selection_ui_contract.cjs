const assert=require('assert/strict'),fs=require('fs'),vm=require('vm');
class E{constructor(){this.children=[];this.events={};this.value='';this.textContent='';this.disabled=false;this.hidden=false;this.checked=false;}append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}addEventListener(n,f){this.events[n]=f}async fire(n='click'){if(!this.disabled)return this.events[n]?.({preventDefault(){}})}}
const tick=()=>new Promise(setImmediate);
function elements(){return new Map([...fs.readFileSync('web/index.html','utf8').matchAll(/id="([^"]+)"/g)].map(x=>[x[1],new E()]));}
const study={study_id:'a'.repeat(32),title:'Saved study',package_id:'dataset'},old='b'.repeat(32),fresh='c'.repeat(32);
function learning(saved, failList=false){
 const ids=elements(),f=id=>ids.get(id),calls=[];
 const record=id=>({plan:{plan_id:id,study_id:study.study_id,report_count:1410,reports:[],model_identity:{model_id:'same-model'}},progress:{status:id===old?'completed_batch':'ready',completed_reports:id===old?2:0,total_reports:1410},knowledge:null});
 const ctx={document:{getElementById:f,createElement:()=>new E()},window:{StudySetupUI:{refreshControls(){},adoptReplaySetup(){}},TraceInspector:{updateStudy(){}}},setTimeout(){},clearTimeout(){},fetch:async(url,o={})=>{
  const method=o.method||'GET';calls.push({url,method});let data,ok=true;
  if(url.endsWith('/readiness'))data={gates:[]};else if(url.endsWith('/runs'))data={runs:[]};else if(url.endsWith('/versions'))data={versions:[]};
  else if(url==='/api/studies')data={...study,status:'setup_saved'};
  else if(url.endsWith('/plans')&&method==='GET'){if(failList){ok=false;data={error:'Saved plans unavailable'};}else data={plans:saved.map(id=>({...record(id).plan,progress:record(id).progress}))};}
  else if(url.endsWith('/plans'))data=record(fresh);
  else if(url.endsWith('/start'))data={...record(old),progress:{...record(old).progress,status:'running'},execution:{active:true}};
  else data=record(url.split('/').at(-1));
  return{ok,json:async()=>structuredClone(data)};
 }};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('web/study-learning.js','utf8'),ctx);
 return {ctx,f,calls};
}
(async()=>{
 // Reload does not silently select the fresh current-spec plan over old progress.
 const a=learning([old,fresh]);a.ctx.window.StudyLearningUI.openStudy(study);await tick();
 await assert.rejects(a.ctx.window.StudyLearningUI.ensurePlan(),/Choose and open a saved learning plan/);
 assert.equal(a.calls.filter(x=>x.method==='POST').length,0);
 assert.equal(a.ctx.window.StudyLearningUI.context().learning_plan_id,null);
 a.ctx.window.StudyLearningUI.updateCatalog([{package_id:'dataset',available:true,counts:{}}],'dataset');
 await a.f('study-replay-start').fire();
 assert(!a.calls.some(x=>x.method==='POST'&&(x.url.endsWith('/plans')||x.url.endsWith('/start'))),
   'A direct replay click cannot replace an unopened saved plan or begin paid learning');
 a.f('study-learning-select').value=old;await a.f('study-learning-select').fire('change');await a.f('study-learning-open').fire();
 assert.equal((await a.ctx.window.StudyLearningUI.ensurePlan()).learning_plan_id,old);
 assert.match(a.f('study-learning-progress-label').textContent,/2 of 1,410/);
 assert(!a.calls.some(x=>x.method==='POST'&&(x.url.endsWith('/plans')||x.url.endsWith('/start'))));
 a.ctx.window.StudyLearningUI.updateCatalog([{package_id:'dataset',available:true,counts:{}}],'dataset');
 await a.f('study-replay-start').fire();
 assert(!a.calls.some(x=>x.method==='POST'&&x.url.endsWith('/plans')),'Replay must retain the explicitly opened plan');
 assert(a.calls.some(x=>x.method==='POST'&&x.url.endsWith(`/${old}/start`)));
 // A genuinely empty study can still prepare its first plan.
 const b=learning([]);b.ctx.window.StudyLearningUI.openStudy(study);await tick();
 assert.equal((await b.ctx.window.StudyLearningUI.ensurePlan()).learning_plan_id,fresh);
 assert.equal(b.calls.filter(x=>x.method==='POST'&&x.url.endsWith('/plans')).length,1);
 // Explicit new preparation stays available, rather than being inferred by Start.
 const d=learning([old,fresh]);d.ctx.window.StudyLearningUI.openStudy(study);await tick();
 await d.f('study-learning-prepare').fire();
 assert.equal(d.calls.filter(x=>x.method==='POST'&&x.url.endsWith('/plans')).length,1);
 assert(!d.calls.some(x=>x.url.endsWith('/start')));
 // An unreadable list is not permission to create a replacement.
 const c=learning([],true);c.ctx.window.StudyLearningUI.openStudy(study);await tick();
 await assert.rejects(c.ctx.window.StudyLearningUI.ensurePlan(),/Saved plans unavailable/);assert(!c.calls.some(x=>x.method==='POST'));
 // Opening and resuming a saved execution uses its immutable binding directly.
 const ids=new Map(['study-execution','study-execution-prepare','study-execution-start','study-execution-pause','study-execution-stop','study-execution-refresh','study-execution-status','study-execution-error','study-execution-progress','study-execution-retry-warning','study-execution-retry','study-execution-select','study-execution-open','study-execution-details','study-report-export'].map(id=>[id,new E()]));
 const f=id=>ids.get(id),execution='d'.repeat(64),requests=[];let ensures=0,status='paused';
 const result=()=>({plan_id:execution,binding:{learning_plan_id:old,learning_offset:2},learning:{progress:{completed_reports:2,total_reports:1410}},progress:{status,unconfirmed_calls:0},execution:{active:status==='running'}});
 const ctx={document:{getElementById:f,createElement:()=>new E()},window:{StudyLearningUI:{refreshControls(){},ensurePlan:async()=>{ensures++;throw Error('No learning plan should be selected for this resume');}}},setTimeout(){},clearTimeout(){},fetch:async(url,o={})=>{
  requests.push({url,method:o.method||'GET'});if(url.endsWith('/start'))status='running';
  return{ok:true,json:async()=>url.endsWith('/plans')?{plans:[{plan_id:execution,status}]}:result()};
 }};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('web/study-execution.js','utf8'),ctx);
 ctx.window.StudyExecutionUI.setStudy(study);await tick();f('study-execution-select').value=execution;await f('study-execution-select').fire('change');await f('study-execution-open').fire();await tick();
 const detail=f('study-execution-details').children.map(n=>n.textContent).join(' ');
 assert(detail.includes(old));assert.match(detail,/2 reports were already completed/);assert.match(detail,/2 of 1410 reports completed/);
 await f('study-execution-start').fire();assert.equal(ensures,0);assert.equal(requests.filter(r=>r.method==='POST').length,1);assert(requests.at(-1).url.endsWith(`/${execution}/start`));
 console.log('PASS: explicit learning-plan selection, intact old progress, no implicit replacement, saved-execution resume uses its binding.');
})().catch(e=>{console.error(e);process.exitCode=1});
