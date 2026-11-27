/* Fake transport/DOM; the actual batch controller is executed unchanged. */
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const elements=new Map();
class Element {
 constructor(tag='div'){this.tagName=tag;this.children=[];this.dataset={};this.events={};this.value='';this.open=false;this.disabled=false;this.hidden=false;this.textContent='';this.style={setProperty(){}};this.classList={toggle(){}};}
 set id(value){this._id=value;elements.set(value,this);}get id(){return this._id;}
 append(...nodes){this.children.push(...nodes);}replaceChildren(...nodes){this.children=[...nodes];}
 setAttribute(name,value){this[name]=value;}removeAttribute(name){delete this[name];}
 addEventListener(name,fn){this.events[name]=fn;}click(){if(!this.disabled)return this.events.click?.({target:this});}
}
for(const [,id]of fs.readFileSync('web/index.html','utf8').matchAll(/id="([^"]+)"/g)){const n=new Element();n.id=id;}
const walk=n=>n&&typeof n==='object'?[n,...n.children.flatMap(walk)]:[];
const inputTypes=['input','select','textarea','button'];
const document={getElementById:id=>elements.get(id),createElement:tag=>new Element(tag),querySelectorAll:()=>walk(elements.get('batch-inputs')).filter(n=>inputTypes.includes(n.tagName))};
let requests=[],record=null,stageCounter=0;
const context={document,window:{location:{hash:''},HelpUI:{describe(){}},CostUI:{label:()=>'$0 (fake test)'}},clearTimeout(){},setTimeout(){return 1},
 openHistoryRun(){},derivedOutcomes:r=>r.outcomes,renderOutcomeCard:(n,v)=>n.textContent=v.label,
 fetch:async(path,options={})=>{requests.push({path,method:options.method||'GET'});let data;
  if(path==='/api/batches')data={batches:record?[record]:[]};
  else if(path==='/api/batches/test-group')data=record;
  else if(path.startsWith('/api/progress/'))data={status:'completed',current_stage:'stage-'+(++stageCounter),completed_steps:5,total_steps:5,percent:100};
  else if(path.startsWith('/api/runs/'))data={status:'completed',mode:'live',outcomes:{diagnosis:{label:'test diagnosis'},prognosis:{label:'test prognosis'}}};
  else throw Error('Unexpected request '+path);
  return{ok:true,json:async()=>JSON.parse(JSON.stringify(data))};}};
vm.createContext(context);
vm.runInContext(fs.readFileSync('web/batch.js','utf8').replace('window.BatchUI={','window.__batch=B;window.BatchUI={'),context);
const tick=()=>new Promise(setImmediate),edit=(id,value)=>{const n=elements.get(id);n.value=value;n.events.input?.();};
const toggle=(n,open)=>{n.open=open;n.events.toggle?.();};
(async()=>{
 context.window.BatchUI.onPage('batch');await tick();const B=context.window.__batch;
 assert.equal(B.count,2);assert.equal(elements.get('batch-remove-run').hidden,true);
 edit('batch-narrative-0','Unchanged independent observations');edit('batch-report-1-0','Whole invented historical report');
 const first=elements.get('batch-inputs').children[0];assert.equal(first.tagName,'details');assert.equal(first.children[0].tagName,'summary');
 assert.equal(walk(first.children[0]).filter(n=>inputTypes.includes(n.tagName)).length,0,'Native summary must not contain competing controls');
 toggle(first,false);const requestsBefore=requests.length;
 await elements.get('batch-add-run').click();assert.equal(B.count,3);assert.equal(elements.get('batch-inputs').children.length,3);
 assert.equal(elements.get('batch-add-run').disabled,true);await elements.get('batch-add-run').click();assert.equal(B.count,3);
 assert.equal(elements.get('batch-inputs').children[0].open,false);assert.equal(elements.get('batch-narrative-0').value,'Unchanged independent observations');
 assert.equal(elements.get('batch-narrative-1').value,'Unchanged independent observations');assert.equal(elements.get('batch-report-1-0').value,'Whole invented historical report');
 assert.equal(requests.length,requestsBefore,'Adding or collapsing forms must not call any API');
 edit('batch-narrative-2','Retained third draft');toggle(elements.get('batch-inputs').children[2],true);
 await elements.get('batch-remove-run').click();assert.equal(B.count,2);assert.equal(elements.get('batch-remove-run').hidden,true);
 await elements.get('batch-add-run').click();assert.equal(elements.get('batch-narrative-2').value,'Retained third draft');assert.equal(elements.get('batch-inputs').children[2].open,true);
 B.pending=true;context.window.BatchUI.onPage('batch');await tick();await elements.get('batch-remove-run').click();assert.equal(B.count,3,'Pending group prevents form-count changes');B.pending=false;
 record={batch_id:'test-group',label:'Saved fake group',created_at:'2026-11-27T00:00:00Z',status:'completed',jobs:[0,1].map(i=>({job_id:'job'+i,progress_id:'progress'+i,run_id:'run'+i,label:'Run '+i,mode:'live',condition:'without_history',status:'completed'}))};
 B.id=record.batch_id;B.record=record;context.window.BatchUI.onPage('batch');await tick();await tick();
 const view=B.views.get('job0');assert(view);assert.equal(view.detail.tagName,'details');assert.equal(view.detail.children[0].tagName,'summary');
 assert.equal(walk(view.detail.children[0]).filter(n=>inputTypes.includes(n.tagName)).length,0);
 assert(!walk(view.detail).includes(view.stop),'Stop must remain outside collapsible output');
 assert(!walk(view.detail).includes(view.stage),'Progress stage must remain outside collapsible output');
 assert(!walk(view.detail).includes(view.meter),'Progress meter must remain outside collapsible output');
 assert(view.card.children.includes(view.stop));assert(view.card.children.includes(view.cost));
 toggle(view.detail,false);const output=view.output.children[0];const initialDraft=elements.get('batch-narrative-0').value;
 context.window.BatchUI.onPage('batch');await tick();await tick();
 assert.equal(B.views.get('job0'),view);assert.equal(view.detail.open,false,'Polling must not reopen output');
 assert.equal(view.output.children[0],output,'Polling must not rebuild existing output');
 assert.equal(elements.get('batch-narrative-0').value,initialDraft,'Polling must not overwrite input drafts');
 assert.equal(requests.filter(r=>r.method==='POST').length,0,'Add/collapse/remove/poll/reopen must not submit a run');
 console.log('PASS: native accessible details, add/remove2–3 without calls or lost drafts, visible Stop/progress, stable output across polls.');
})().catch(e=>{console.error(e);process.exitCode=1;});
