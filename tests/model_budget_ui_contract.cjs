const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class Element {
 constructor(){this.children=[];this.events={};this.value='';this.textContent='';this.open=false;}
 append(...nodes){this.children.push(...nodes)}
 replaceChildren(...nodes){this.children=nodes}
 addEventListener(name,fn){this.events[name]=fn}
 fire(name){return this.events[name]?.({preventDefault(){}})}
}
const text=e=>[e.textContent,...e.children.map(text)].join('\n');
function harness(file,values){const ids=new Map(Object.entries(values).map(([key,value])=>[key,Object.assign(new Element(),value)])),calls=[];let responder=()=>({});
 const ctx={document:{getElementById:id=>ids.get(id),createElement:()=>new Element()},window:{location:{hash:''}},fetch:async(url,options={})=>{calls.push({url,...options});const body=await responder(url,options);return {ok:body.ok!==false,json:async()=>body.data??body};}};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync(file,'utf8'),ctx);return {ids,calls,ctx,respond(fn){responder=fn;}};}
(async()=>{
 const m=harness('web/model-workbench.js',Object.fromEntries(['model-workbench','model-workbench-status','model-contract-select','model-contract-details','model-record-details','model-record-open','model-record-type','model-record-id'].map(id=>[id,{}])));
 assert.equal(m.calls.length,0,'Collapsed workbench must not load or call models');
 m.respond(url=>url==='/api/models/catalog'?{models:[{model_id:'safe',label:'Cylinder model',readiness:{status:'unavailable'}}]}:{label:'Cylinder model',question:'Does damage exist?',target:'damage',population:'Documented cylinders',readiness:{coding:'unreviewed'},nodes:[{label:'Examination',states:['present','absent'],parents:['damage'],coding:'Missing is not absent.'}]});
 m.ids.get('model-workbench').open=true;await m.ids.get('model-workbench').fire('toggle');await new Promise(resolve=>setImmediate(resolve));
 assert.match(text(m.ids.get('model-contract-select')),/Cylinder model/);
 m.ids.get('model-contract-select').value='safe';await m.ids.get('model-contract-select').fire('change');
 assert.match(text(m.ids.get('model-contract-details')),/Missing is not absent/);assert.match(text(m.ids.get('model-contract-details')),/Unreviewed: coding/);
 m.ids.get('model-record-type').value='snapshots';m.ids.get('model-record-id').value='not-a-hash';await m.ids.get('model-record-open').fire('click');assert.equal(m.calls.length,2,'Malformed receipt must not fetch');
 m.respond(()=>({status:'unreviewed',rows:[{p:.2}],update_receipt:{before:.1,after:.2},parent_version:'prior'}));m.ids.get('model-record-id').value='a'.repeat(64);await m.ids.get('model-record-open').fire('click');await new Promise(resolve=>setImmediate(resolve));assert.match(text(m.ids.get('model-record-details')),/prior/);assert.match(text(m.ids.get('model-record-details')),/"after": 0.2/);assert(m.calls.every(c=>!c.method||c.method==='GET'));
 const b=harness('web/execution-budget.js',Object.fromEntries(['execution-budget-form','budget-usd','budget-calls','budget-seconds','budget-save','budget-refresh','execution-budget-status','execution-budget-details','research-budget-status','research-open-budget','execution-budget'].map(id=>[id,{}])));
 assert.equal(b.calls.length,0);assert.equal(b.ids.get('budget-usd').value,'','Never invent a dollar cap');
 b.respond(()=>({configured:false,reason:'No saved cap'}));b.ctx.window.ExecutionBudgetUI.onPage('research');await new Promise(resolve=>setImmediate(resolve));assert.match(b.ids.get('research-budget-status').textContent,/No saved/);assert.equal(b.calls.length,1);
 b.ids.get('budget-usd').value='1';b.ids.get('budget-calls').value='3';b.ids.get('budget-seconds').value='120';
 b.respond(()=>({configured:true,max_usd:'1',max_calls:3,max_seconds:120,reserved_usd:'0.20',reserved_calls:1}));await b.ids.get('execution-budget-form').fire('submit');
 assert.deepEqual(JSON.parse(b.calls.at(-1).body),{max_usd:'1',max_calls:3,max_seconds:120});assert.match(text(b.ids.get('execution-budget-details')),/not an actual billing total/);assert.match(b.ids.get('execution-budget-status').textContent,/No model call was made/);
 b.ids.get('budget-usd').value='9'.repeat(400);await b.ids.get('execution-budget-form').fire('submit');assert.equal(b.calls.length,2,'Nonfinite cap must not post');
 b.ids.get('budget-usd').value='1';b.respond(()=>({ok:false,data:{error:'Saved cap unavailable'}}));await b.ids.get('execution-budget-form').fire('submit');assert.match(b.ids.get('execution-budget-status').textContent,/Refresh the saved budget/);assert(b.calls.every(c=>c.url==='/api/execution-budget'));
 b.respond(()=>({max_usd:'170',max_calls:1000,max_seconds:86400,reserved_usd:'166.70',reserved_calls:232,
   accounting:{committed_usd:'14.07',remaining_usd:'155.93',settled_usage_estimate_usd:'11.77',unsettled_reserved_usd:'2.30',settled_calls:228,held_calls:4}}));
 await b.ctx.window.ExecutionBudgetUI.refresh();
 const reconciled=text(b.ids.get('execution-budget-details'));
 assert.match(reconciled,/Tracked against the USD 170 cap: USD 14.07/);
 assert.match(reconciled,/Available within this local cap: USD 155.93/);
 assert.match(reconciled,/Original reservation history retained: USD 166.70/);
 assert.match(reconciled,/not a provider invoice or account balance/);
 assert.match(b.ids.get('research-budget-status').textContent,/155.93 available/);
 b.respond(()=>({max_usd:'170',reserved_usd:'166.70',reserved_calls:232,max_calls:1000,accounting:{committed_usd:'NaN',remaining_usd:'155.93'}}));
 await b.ctx.window.ExecutionBudgetUI.refresh();
 assert.match(text(b.ids.get('execution-budget-details')),/Usage reconciliation is unavailable/);
 assert(!/155.93 available/.test(b.ids.get('research-budget-status').textContent),'Malformed accounting must not claim available funds');
 console.log('PASS: model receipts read-only; budget explicit, finite, preserves reservations and does not invoke providers.');
})().catch(error=>{console.error(error);process.exitCode=1;});
