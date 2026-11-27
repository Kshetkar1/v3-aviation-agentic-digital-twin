const fs=require('fs'),vm=require('vm'),assert=require('assert');
const elements=new Map(),all=[];
class Element {
  constructor(tag='div'){this.tagName=tag;this.children=[];this.dataset={};this.events={};this.value='';this.disabled=false;this.hidden=false;this.textContent='';this.style={setProperty(){}};this.classList={toggle(){}};all.push(this);}
  set id(value){this._id=value;elements.set(value,this);} get id(){return this._id;}
  append(...nodes){this.children.push(...nodes);} replaceChildren(...nodes){this.children=[...nodes];}
  setAttribute(name,value){this[name]=value;} removeAttribute(name){delete this[name];}
  addEventListener(name,fn){this.events[name]=fn;} click(){return this.events.click?.({target:this});}
}
for(const [,id] of fs.readFileSync('web/index.html','utf8').matchAll(/id="([^"]+)"/g)){const node=new Element();node.id=id;}
const walk=node=>[node,...node.children.flatMap(walk)];
const document={getElementById:id=>elements.get(id),createElement:tag=>new Element(tag),querySelectorAll:()=>walk(elements.get('batch-inputs')).filter(n=>['input','select','textarea','button'].includes(n.tagName))};
let record=null,requests=[],outcomes=[];
function jobs(count,status='running'){return Array.from({length:count},(_,i)=>({job_id:'job'+i,label:'Run '+(i+1),progress_id:'progress'+i,mode:'demo',condition:i===1?'with_history':'without_history',status,run_id:status==='completed'?'run'+i:null,error:null}));}
const context={document,window:{location:{hash:''},HelpUI:{describe(){}},CostUI:{label:c=>c?'Cost '+c.estimated_cost_usd:'Cost unknown'}},clearTimeout(){},setTimeout(){return 1},openHistoryRun(){},derivedOutcomes:run=>run.outcomes,renderOutcomeCard:(target,value,kind)=>{target.textContent=value.label;outcomes.push([kind,value.label]);},fetch:async(path,options={})=>{
 requests.push([path,options.method||'GET',options.body]);let data;
 if(path==='/api/batches'&&options.method==='POST'){const input=JSON.parse(options.body);record={batch_id:'batch-test',label:'Group',created_at:'2026-11-27T15:30:00Z',status:'running',jobs:jobs(input.runs.length)};data=record;}
 else if(path==='/api/batches')data={batches:record?[record]:[]};
 else if(path==='/api/batches/batch-test')data=record;
 else if(path.endsWith('/jobs/job0/stop')){record.jobs[0].status='cancelled';data=record;}
 else if(path==='/api/batches/batch-test/stop'){record.status='cancelled';record.jobs.forEach(j=>j.status='cancelled');data=record;}
 else if(path.startsWith('/api/progress/')){const id=Number(path.slice(-1));data={status:record.jobs[id].status,current_stage:'stage-'+id,current_actor:'actor-'+id,completed_steps:id+1,total_steps:null,elapsed_seconds:id+2,percent:null};}
 else if(path.startsWith('/api/runs/')){const id=path.slice(-1);data={status:'completed',outcomes:{diagnosis:{label:'diagnosis-'+id},prognosis:{label:'prognosis-'+id}},cost_summary:{estimated_cost_usd:'0.0000000'+id}};}
 else throw Error('Unexpected route '+path);
 return {ok:true,json:async()=>JSON.parse(JSON.stringify(data))};
}};
vm.createContext(context);const source=fs.readFileSync('web/batch.js','utf8');vm.runInContext(source.replace('window.BatchUI={','window.__batch=B;window.__pollBatch=pollBatch;window.BatchUI={'),context);
const tick=()=>new Promise(setImmediate);
(async()=>{
 context.window.BatchUI.onPage('batch');await tick();assert.equal(context.window.__batch.count,2);
 elements.get('batch-narrative-0').value='Same current observations';elements.get('batch-narrative-0').events.input();
 assert.equal(elements.get('batch-narrative-1').value,'Same current observations');assert.equal(elements.get('batch-narrative-1').readOnly,true);
 elements.get('batch-report-1-0').value='Complete training report';elements.get('batch-report-1-0').events.input();
 await elements.get('batch-add-run').click();assert.equal(elements.get('batch-count-label').textContent,'3 runs');assert.equal(elements.get('batch-add-run').disabled,true);elements.get('batch-narrative-2').value='Independent third observations';elements.get('batch-narrative-2').events.input();
 await elements.get('batch-start').click();const sent=JSON.parse(requests.find(r=>r[0]==='/api/batches'&&r[1]==='POST')[2]);assert.equal(sent.max_parallel,3);assert.equal(sent.runs.length,3);assert.equal(sent.runs[0].narrative,sent.runs[1].narrative);assert.equal(sent.runs[0].historical_reports.length,0);assert.equal(sent.runs[1].historical_reports.length,1);
 assert.equal(context.window.__batch.views.size,3);assert.equal(context.window.__batch.views.get('job0').badge.textContent,'INVENTED DEMO · Without historical reports');assert.equal(context.window.__batch.views.get('job1').badge.textContent,'INVENTED DEMO · With historical reports');for(let i=0;i<3;i++)assert(context.window.__batch.views.get('job'+i).stage.textContent.includes('stage-'+i));
 const listsBefore=requests.filter(([path,method])=>path==='/api/batches'&&method==='GET').length;record.status='completed';record.jobs=jobs(3,'completed');await context.window.__pollBatch();const listsAfter=requests.filter(([path,method])=>path==='/api/batches'&&method==='GET').length;assert.equal(listsAfter,listsBefore+1);await context.window.__pollBatch();assert.equal(requests.filter(([path,method])=>path==='/api/batches'&&method==='GET').length,listsAfter);assert.equal(outcomes.length,6);assert(context.window.__batch.views.get('job0').modeNote.textContent.includes('invented'));assert(!elements.get('batch-saved').children.some(n=>n.textContent.includes('2026-11-27T15:30:00Z')));for(let i=0;i<3;i++)assert(context.window.__batch.views.get('job'+i).output.children[0].children[2].textContent==='diagnosis-'+i);
 const posts=requests.filter(r=>r[1]==='POST').length;elements.get('batch-saved').value='batch-test';await elements.get('batch-open-saved').click();assert.equal(requests.filter(r=>r[1]==='POST').length,posts);
 record.status='running';record.jobs=jobs(3);context.window.BatchUI.onPage('batch');await tick();await tick();await context.window.__batch.views.get('job0').stop.click();assert.equal(record.jobs[0].status,'cancelled');assert.equal(record.jobs[1].status,'running');await elements.get('batch-stop-all').click();assert(record.jobs.every(j=>j.status==='cancelled'));
 assert(!requests.some(([path])=>/reference|answer|evaluator/.test(path)));assert.equal(requests.filter(([path,method])=>path==='/api/batches'&&method==='POST').length,1);
 console.log('PASS: 2/3 configuration, matched evidence/history isolation, independent streams/results, explicit stop one/all, read-only reopen, no answer-key calls or automatic rerun.');
})().catch(error=>{console.error(error);process.exit(1);});
