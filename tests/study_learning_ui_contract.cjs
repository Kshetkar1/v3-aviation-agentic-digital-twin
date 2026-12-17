const assert=require('assert/strict'),fs=require('fs'),vm=require('vm');
const ids=new Map();
class Element{
 constructor(tag='div'){this.tagName=tag;this.children=[];this.events={};this.value='';this.hidden=false;this.disabled=false;this.textContent='';this.checked=false;}
 set id(value){this._id=value;ids.set(value,this);}get id(){return this._id;}
 append(...items){this.children.push(...items);}replaceChildren(...items){this.children=[...items];}
 addEventListener(name,fn){this.events[name]=fn;}
 async click(){if(!this.disabled)return this.events.click?.({target:this});}
}
for(const [,id]of fs.readFileSync('web/index.html','utf8').matchAll(/id="([^"]+)"/g)){const el=new Element();el.id=id;}
const field=id=>ids.get(id),text=n=>[n.textContent,...n.children.map(text)].join('\n');
field('study-learning-count').value='1';
const study={study_id:'a'.repeat(32),title:'Real study'},plan={plan_id:'b'.repeat(32),study_id:study.study_id,report_count:2,
 model_identity:{model_id:'configured-real-model'},reports:[{report_id:'training-1',event_date:'1990-01-01',source:{ev_id:'older-event'},recipients:['general','mechanical']},
 {report_id:'training-2',event_date:'1991-01-01',source:{ev_id:'next-event'},recipients:['general','electrical']}]};
let record={plan,progress:{status:'ready',completed_reports:0,total_reports:2,reason:'Ready for an explicit learning action'},knowledge:null};
let requests=[],plans=[],timers=[],failStart=false,failPrepare=false,badRecord=false,traceShown=null;
const base=`/api/studies/${study.study_id}/learning`,path=`${base}/${plan.plan_id}`;
const context={document:{getElementById:id=>ids.get(id),createElement:tag=>new Element(tag)},encodeURIComponent,
 window:{StudySetupUI:{refreshControls(){}},TraceInspector:{updateStudy(value){traceShown=value;}}},setTimeout:fn=>{timers.push(fn);return timers.length;},clearTimeout(){},
 fetch:async(url,options={})=>{
   const method=options.method||'GET';requests.push({url,method,body:options.body&&JSON.parse(options.body)});
   let result;
   if(url.endsWith('/readiness'))result={gates:[],final_test_ready:false};
   else if(url.endsWith('/runs'))result={runs:[]};
   else if(url.endsWith('/runs/paired-case'))result={predictions_locked:false,predictions:{with_history:{prediction:{raw_output:{run_id:'saved-pair',status:'completed'}}}},evaluation:{reference:'HIDDEN'}};
   else if(url.endsWith('/versions'))result={versions:[]};
   else if(url===path+'/versions/version-1')result={version_id:'version-1',processed_report_ids:['training-1']};
   else if(url===`${base}/plans`&&method==='GET')result={plans};
   else if(url===`${base}/plans`&&method==='POST'){
     if(failPrepare)throw Error('Plan response lost');plans=[{...plan,progress:record.progress}];result=record;
   }else if(url===path&&method==='GET'){
     result=badRecord?{plan:{...plan,study_id:'wrong-study'},progress:record.progress}:record;
   }else if(url===`${path}/start`&&method==='POST'){
     if(failStart)throw Error('Start response lost');record={...record,progress:{...record.progress,status:'running'},execution:{active:true}};result=record;
   }else if(url===`${path}/stop`&&method==='POST'){
     record={...record,progress:{...record.progress,status:'stopping',reason:'Stop requested'},execution:{active:true}};result=record;
   }else throw Error(`Unexpected endpoint ${method} ${url}`);
   return{ok:true,json:async()=>JSON.parse(JSON.stringify(result))};
 }};
vm.createContext(context);vm.runInContext(fs.readFileSync('web/study-learning.js','utf8'),context);
const tick=()=>new Promise(setImmediate),change=(id,value)=>{field(id).value=value;field(id).events.input?.();},consent=()=>{field('study-learning-consent').checked=true;field('study-learning-consent').events.change();};
(async()=>{
 plans=[{plan_id:'c'.repeat(32),report_count:1410,progress:{completed_reports:2,total_reports:1410,status:'completed_batch'}},{plan_id:'d'.repeat(32),report_count:99,status:'prepared'}];
 assert.equal(requests.length,0);assert.deepEqual(JSON.parse(JSON.stringify(traceShown)),{},'Research renders waiting architecture before any API execution');context.window.StudyLearningUI.openStudy(study);await tick();
 assert.deepEqual(requests.filter(r=>r.url.startsWith(base)).map(r=>[r.method,r.url]),[['GET',`${base}/plans`]]);assert(!field('study-learning').hidden);
 assert.match(text(field('study-learning-select')),/2 of 1,410 reports completed · Batch finished/);assert.match(text(field('study-learning-select')),/99 reports planned · completed count not recorded/);plans=[];
 failPrepare=true;await field('study-learning-prepare').click();assert(field('study-learning-prepare').disabled);assert.match(field('study-learning-status').textContent,/could not be confirmed/);
 failPrepare=false;await field('study-learning-refresh').click();assert(!field('study-learning-prepare').disabled);
 await field('study-learning-prepare').click();assert(!field('study-learning-plan').hidden);assert.equal(requests.filter(r=>r.url.endsWith('/start')).length,0);
 assert.match(text(field('study-learning-reports')),/1990-01-01/);assert.match(text(field('study-learning-reports')),/older-event/);
 assert.match(field('study-learning-progress-label').textContent,/0 of 2/);assert.equal(field('study-learning-meter').value,0);assert(field('study-learning-run').disabled);
 consent();change('study-learning-count','0');assert(field('study-learning-run').disabled);change('study-learning-count','21');assert(field('study-learning-run').disabled);change('study-learning-count','1');assert(!field('study-learning-run').disabled);
 failStart=true;await field('study-learning-run').click();assert(field('study-learning-run').disabled);assert.match(field('study-learning-status').textContent,/could not be confirmed/);
 const failedCalls=requests.filter(r=>r.url.endsWith('/start')).length;await field('study-learning-run').click();assert.equal(requests.filter(r=>r.url.endsWith('/start')).length,failedCalls);
 failStart=false;await field('study-learning-refresh').click();consent();await field('study-learning-run').click();
 assert(context.window.StudyLearningUI.isActive());assert(!field('study-learning-stop').hidden);assert(field('study-learning-run').disabled);
 assert.throws(()=>context.window.StudyLearningUI.openStudy({study_id:'other',title:'Other'}),/Finish or stop/);
 await field('study-learning-stop').click();assert(field('study-learning-stop').disabled);assert.match(field('study-learning-status').textContent,/may finish and incur charges/);
 record={...record,execution:{active:false},progress:{status:'cancelled',completed_reports:1,total_reports:2,reason:'Stopped by you',resume_required:true,unconfirmed_calls:1,provider_calls:2,total_provider_calls:5},
   knowledge:{version_id:'version-1',role_states:{general:{status:'notes_added',before:{note_count:0},after:{note_count:1,notes:[{text:'Saved lesson',quote:'TRAINING_ONLY_QUOTE',report_id:'training-1'}]},limitations:[]},
   electrical:{status:'unchanged',before:{note_count:0},after:{note_count:0,notes:[]},limitations:[]}}}};
 await field('study-learning-refresh').click();assert(!context.window.StudyLearningUI.isActive());assert(field('study-learning-stop').hidden);
 assert.match(text(field('study-learning-notes')),/TRAINING_ONLY_QUOTE/);assert.match(text(field('study-learning-notes')),/No supported lessons/);
 assert.equal(field('study-learning-meter').value,1);assert.equal(field('study-learning-meter').max,2);assert.match(field('study-learning-run').textContent,/Resume/);
 assert.match(field('study-learning-progress-label').textContent,/50%/);assert.match(field('study-learning-calls').textContent,/this batch: 2/);assert.match(field('study-learning-calls').textContent,/this plan: 5/);
 record={...record,stage_checkpoints:[{plan_id:plan.plan_id,knowledge_version_id:'different-version',stage:{stage:5,cumulative_reports:1410},parameter_status:'not_available',parameter_version:null}]};await field('study-learning-refresh').click();field('study-version-select').value='version-1';field('study-version-select').events.change();let beforeVersion=requests.length;await field('study-version-open').click();assert.match(text(field('study-version-details')),/No stage-completion receipt/);assert(!/Saved stage 5/.test(text(field('study-version-details'))),'Another notebook cannot manufacture stage completion');assert(requests.slice(beforeVersion).every(r=>r.method==='GET'));
 record={...record,stage_checkpoints:[{plan_id:plan.plan_id,knowledge_version_id:'version-1',stage:{stage:1,cumulative_reports:2},parameter_status:'not_available',parameter_version:null,execution_plan_id:null},{plan_id:plan.plan_id,knowledge_version_id:'version-1',stage:{stage:1,cumulative_reports:2},parameter_status:'saved_version_referenced',parameter_version:{snapshot_sha256:'a'.repeat(64),model_contract_sha256:'c'.repeat(64)},execution_plan_id:'e'.repeat(64)}]};await field('study-learning-refresh').click();field('study-version-select').value='version-1';field('study-version-select').events.change();beforeVersion=requests.length;await field('study-version-open').click();const stageText=text(field('study-version-details'));assert.match(stageText,/Saved stage 1 checkpoint.*2 reports processed/);assert.match(stageText,/Standalone notebook receipt/);assert.match(stageText,/No numerical table available/);assert.match(stageText,/Execution-specific receipt/);assert(stageText.includes('a'.repeat(64)));assert.match(stageText,/not a new approval or calibration/);assert(requests.slice(beforeVersion).every(r=>r.method==='GET'),'Opening stage receipts cannot make paid requests');
 record.request_transport={status:'selected_experimental',selected:true,admission_sha256:'c'.repeat(64),latest_attempt_admission_sha256:null,start_completed_reports:1};await field('study-learning-refresh').click();assert.match(field('study-learning-transport').textContent,/after 1 completed reports/);assert.match(field('study-learning-transport').textContent,/latest attempt was not configured/);assert.match(field('study-learning-transport').textContent,/not an accuracy validation/);
 record.request_transport.latest_attempt_admission_sha256='c'.repeat(64);await field('study-learning-refresh').click();assert.match(field('study-learning-transport').textContent,/latest attempt was configured for this setting/);assert.match(field('study-learning-transport').textContent,/does not confirm that a request was sent or accepted/);
 consent();assert(field('study-learning-run').disabled,'General cost consent does not authorize uncertain paid retry');assert(!field('study-learning-retry-warning').hidden);
 field('study-learning-retry').checked=true;field('study-learning-retry').events.change();assert(!field('study-learning-run').disabled);
 await field('study-learning-run').click();assert.equal(requests.filter(r=>r.url.endsWith('/start')).at(-1).body.resume,true);assert.equal(requests.filter(r=>r.url.endsWith('/start')).at(-1).body.retry_unconfirmed,true);
 record={...record,execution:{active:false},progress:{status:'learning_complete',completed_reports:2,total_reports:2,reason:'All planned reports processed'}};
 await field('study-learning-refresh').click();assert(field('study-learning-run').disabled);assert.equal(field('study-learning-meter').value,2);
 field('study-pair-select').value='paired-case';field('study-pair-select').events.change();field('study-pair-condition').value='with_history';await field('study-pair-open').click();
 assert.equal(traceShown.run.run_id,'saved-pair');assert.equal(traceShown.evaluation,null,'Unverified pair reference must not enter inspector');assert(!field('study-return-learning').hidden);
 await field('study-learning-refresh').click();assert.equal(traceShown.run.run_id,'saved-pair','Status polling must preserve explicit saved-pair inspection');
 await field('study-return-learning').click();assert.equal(traceShown.plan.plan_id,plan.plan_id);assert(field('study-return-learning').hidden);
 badRecord=true;await field('study-learning-refresh').click();assert(field('study-learning-run').disabled);assert.match(field('study-learning-error').textContent,/does not match/);
 assert(requests.every(r=>r.url.startsWith(base)||r.url.endsWith('/readiness')||r.url.endsWith('/runs')||r.url.endsWith('/runs/paired-case')),'Learning UI must not request test inputs, reference answers, or generic runs');
 assert(requests.filter(r=>r.method==='POST').every(r=>r.url.endsWith('/plans')||r.url.endsWith('/start')||r.url.endsWith('/stop')));
 console.log('PASS: explicit real learning plan, no auto calls, bounded batch, cost consent, stop/resume, cumulative notes, uncertain status.');
})().catch(error=>{console.error(error);process.exitCode=1;});
