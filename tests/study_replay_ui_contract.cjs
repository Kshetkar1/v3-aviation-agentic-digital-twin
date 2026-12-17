const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const ids=new Map();class E{constructor(){this.children=[];this.events={};this.value='';this.disabled=false;this.hidden=false;this.checked=false;this.textContent='';}append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}addEventListener(n,f){this.events[n]=f}async click(){if(!this.disabled)return this.events.click?.({target:this})}}
for(const [,id]of fs.readFileSync('web/index.html','utf8').matchAll(/id="([^"]+)"/g))ids.set(id,new E());
const field=id=>ids.get(id);field('study-learning-count').value='1';
const study={study_id:'a'.repeat(32),title:'Part 121 historical learning',package_id:'p'},dataset={package_id:'p',available:true,label:'Real Part 121 source',counts:{learning_reports:830,training_events:796,test_events:341}};
const plan={plan_id:'b'.repeat(32),study_id:study.study_id,report_count:830,reports:[],model_identity:{model_id:'saved-model'},limitations:['Accident dates are not publication dates.']};
let record={plan,progress:{status:'ready',completed_reports:0,total_reports:830},knowledge:null},requests=[],adopted=[],failStart=false;
const context={document:{getElementById:field,createElement:()=>new E()},encodeURIComponent,clearTimeout(){},setTimeout(){return 1},
window:{StudySetupUI:{refreshControls(){},replayCatalog:()=>({datasets:[dataset],selectedId:'p'}),adoptReplaySetup:r=>adopted.push(r)}},
fetch:async(url,o={})=>{const method=o.method||'GET';requests.push({url,method,body:o.body?JSON.parse(o.body):null});let result;
if(url.endsWith('/readiness'))result={gates:[],final_test_ready:false};
else if(url.endsWith('/runs'))result={runs:[]};
else if(url.endsWith('/versions'))result={versions:[]};
else if(url==='/api/studies'){result={...study,status:'setup_saved'};}
else if(url.endsWith('/plans'))result=method==='GET'?{plans:[]}:record;
else if(url.endsWith('/start')){if(failStart)throw Error('lost start');record={...record,execution:{active:true},progress:{...record.progress,status:'running'}};result=record;}
else if(url.endsWith('/stop')){record={...record,execution:{active:false},progress:{...record.progress,status:'cancelled'}};result=record;}
else result=record;
return{ok:true,json:async()=>JSON.parse(JSON.stringify(result))};}};
vm.createContext(context);vm.runInContext(fs.readFileSync('web/study-learning.js','utf8'),context);
(async()=>{
 assert.equal(requests.length,0,'Opening the page must not start a replay');assert.equal(field('study-replay-start').disabled,false);
 assert.match(field('study-replay-dataset').textContent,/830 complete historical reports/);assert(field('study-replay-package-field').hidden);
 await field('study-replay-start').click();
 const posts=requests.filter(r=>r.method==='POST');assert.deepEqual(posts.map(r=>[r.method,r.url]),[['POST','/api/studies'],['POST',`/api/studies/${study.study_id}/learning/plans`],['POST',`/api/studies/${study.study_id}/learning/${plan.plan_id}/start`]]);
 const payload=posts[0].body;assert.equal(payload.title,'Part 121 historical learning');assert.equal(payload.task_type,'diagnosis');assert.equal(payload.forecast_horizon,null);
 assert.equal(payload.question,'What possible causes explain the approved current observations?');assert.equal(posts[2].body.continuous,true);assert.equal(posts[2].body.max_reports,1);assert.equal(posts[2].body.resume,false);
 assert.equal(adopted.length,1);assert(field('study-replay-start').disabled);assert(!field('study-learning-stop').hidden);
 await field('study-learning-stop').click();assert.equal(field('study-replay-start').textContent,'Resume historical learning');
 await field('study-replay-start').click();assert.equal(requests.filter(r=>r.url.endsWith('/start')).at(-1).body.resume,true);assert.equal(requests.filter(r=>r.url.endsWith('/start')).at(-1).body.continuous,true);
 assert(requests.every(r=>!r.url.includes('evaluat')&&!r.url.includes('/api/run')));
 console.log('PASS: one click creates default setup, prepares real plan and starts continuous learning; stop and explicit resume remain separate.');
})().catch(e=>{console.error(e);process.exitCode=1});
