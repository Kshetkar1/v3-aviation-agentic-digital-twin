/* Execute the actual study setup controller with a fake DOM and transport. */
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const ids=new Map();
class Element{
 constructor(tag='div'){this.tagName=tag;this.children=[];this.events={};this.value='';this.disabled=false;this.hidden=false;this.textContent='';this.classList={toggle(){}};}
 set id(id){this._id=id;ids.set(id,this);}get id(){return this._id;}
 append(...items){this.children.push(...items);}replaceChildren(...items){this.children=[...items];}
 addEventListener(name,fn){this.events[name]=fn;}
 setAttribute(name,value){this[name]=value;}
 async click(){if(!this.disabled)return this.events.click?.({target:this});}
}
for(const [,id]of fs.readFileSync('web/index.html','utf8').matchAll(/id="([^"]+)"/g)){const el=new Element();el.id=id;}
const field=id=>ids.get(id),walk=n=>[n,...n.children.flatMap(walk)],text=n=>walk(n).map(x=>x.textContent).join('\n');
field('study-task').value='diagnosis';field('study-horizon-unit').value='minutes';field('study-horizon-kind').value='event';
const dataset={package_id:'a'.repeat(32),label:'Prepared FAR Part 121 dataset',available:true,
 counts:{training_events:796,test_events:341,learning_reports:830,test_aircraft_tasks:353,approved_test_tasks:null},
 split:{training_fraction:.7,test_fraction:.3,unit:'event',editable:false},execution:{enabled:false}};
let requests=[],saved=[],failDatasets=false,failSave=false,failServerSave=false,holdSave=null,badOpen=false;
const context={document:{getElementById:id=>ids.get(id),createElement:tag=>new Element(tag)},
 window:{location:{hash:''}},encodeURIComponent,fetch:async(path,options={})=>{
   requests.push({path,method:options.method||'GET',body:options.body&&JSON.parse(options.body)});
   if(path==='/api/studies/datasets'&&failDatasets)throw Error('Connection unavailable');
   if(options.method==='POST'){
     if(failSave)throw Error('Connection lost after request');
     if(failServerSave)return{ok:false,status:503,json:async()=>({error:'The study save could not be confirmed.',save_status:'unconfirmed'})};
     if(holdSave)await holdSave;
     const record={...JSON.parse(options.body),study_id:'b'.repeat(32),config_sha256:'c'.repeat(64),status:'setup_saved',dataset,execution:{enabled:false}};
     saved=[record];return{ok:true,json:async()=>record};
   }
   const result=path==='/api/studies/datasets'?{datasets:[dataset]}:path==='/api/studies'?{studies:saved}:badOpen?{...saved[0],status:'unavailable'}:saved[0];
   return{ok:true,json:async()=>JSON.parse(JSON.stringify(result))};
 }};
vm.createContext(context);vm.runInContext(fs.readFileSync('web/study-setup.js','utf8'),context);
const tick=()=>new Promise(setImmediate),edit=(id,value)=>{field(id).value=value;field(id).events.input?.();field(id).events.change?.();};
const submit=()=>field('study-setup-form').events.submit({preventDefault(){}});
(async()=>{
 assert.equal(requests.length,0,'Hidden setup should not fetch narratives on script load');
 assert(field('study-save').disabled);assert(field('study-start').disabled);
 const researchSource=fs.readFileSync('web/research.js','utf8');
 const modeFunction=researchSource.slice(researchSource.indexOf('function setResearchMode(mode)'),researchSource.indexOf('function realMessage(message)'));
 vm.runInContext(`(()=>{const real={loaded:false};const $r=id=>document.getElementById(id);const refreshRealPackages=()=>{throw Error('Opening Real data must not load legacy source packages');};${modeFunction};setResearchMode('real');})()`,context);
 await tick();
 assert.deepEqual(requests.map(r=>r.path),['/api/studies/datasets','/api/studies']);
 assert(field('study-horizon-fields').hidden);assert(field('study-horizon-value').disabled);
 edit('study-title','My study');edit('study-question','What caused this observation?');
 assert.equal(field('study-dataset').value,dataset.package_id,'The sole real dataset is selected automatically');edit('study-dataset',dataset.package_id);
 assert(!field('study-save').disabled);assert.match(text(field('study-dataset-summary')),/796/);assert.match(text(field('study-dataset-summary')),/341/);
 assert(!text(field('study-dataset-summary')).includes('0 of 353'),'Unknown reviews must not become zero');
 let resolveSave;holdSave=new Promise(resolve=>resolveSave=resolve);const first=submit();
 assert(field('study-save').disabled);await submit();assert.equal(requests.filter(r=>r.method==='POST').length,1,'Repeated submit is blocked');
 resolveSave();await first;holdSave=null;
 assert.equal(saved[0].forecast_horizon,null);assert.equal(saved[0].task_type,'diagnosis');assert(field('study-start').disabled);
 assert.match(field('study-status').textContent,/No model calls/);assert.match(text(field('study-saved-detail')),/saving this form starts no predictions/);
 edit('study-question','Unsaved question stays here');await field('study-open').click();
 assert.equal(field('study-question').value,'Unsaved question stays here');assert.match(text(field('study-saved-detail')),/What caused this observation/);
 badOpen=true;await field('study-open').click();assert(field('study-saved-detail').hidden);assert.match(field('study-error').textContent,/could not be verified/);badOpen=false;
 saved.push({study_id:'d'.repeat(32),status:'unavailable'});await field('study-refresh').click();
 const unavailable=field('study-saved').children.find(n=>n.value==='d'.repeat(32));assert(unavailable.disabled);assert.match(unavailable.textContent,/Unavailable/);
 edit('study-task','prognosis');assert(!field('study-horizon-fields').hidden);assert(field('study-horizon-value').disabled);assert(field('study-save').disabled);
 edit('study-horizon-description','Until the aircraft stops in this landing roll');assert(!field('study-save').disabled);await submit();
 assert.deepEqual(saved[0].forecast_horizon,{kind:'event',description:'Until the aircraft stops in this landing roll'});assert.match(text(field('study-saved-detail')),/Until the aircraft stops/);
 edit('study-horizon-kind','duration');assert(!field('study-horizon-value').disabled);assert(field('study-horizon-description').disabled);assert(field('study-save').disabled);
 edit('study-horizon-value','0');assert(field('study-save').disabled);edit('study-horizon-value','15');assert(!field('study-save').disabled);
 await submit();assert.equal(saved[0].forecast_horizon.value,15);assert.equal(saved[0].forecast_horizon.unit,'minutes');
 failSave=true;await submit();assert.match(field('study-error').textContent,/could not be confirmed/);assert(field('study-save').disabled);
 const afterFailure=requests.filter(r=>r.method==='POST').length;await submit();assert.equal(requests.filter(r=>r.method==='POST').length,afterFailure);
 failSave=false;await field('study-refresh').click();assert(!field('study-save').disabled,'Explicit refresh reconciles uncertain save');
 failServerSave=true;await submit();assert(field('study-save').disabled,'Server-declared uncertain save must remain blocked');
 assert.match(field('study-error').textContent,/Refresh saved setups/);const afterServerFailure=requests.filter(r=>r.method==='POST').length;
 await submit();assert.equal(requests.filter(r=>r.method==='POST').length,afterServerFailure);
 failServerSave=false;await field('study-refresh').click();assert(!field('study-save').disabled);
 failDatasets=true;await field('study-refresh').click();assert(field('study-save').disabled);assert.equal(field('study-question').value,'Unsaved question stays here');assert.equal(field('study-title').value,'My study');
 assert(requests.every(r=>r.path.startsWith('/api/studies')),'Setup must not read test answers or call inference');
 assert(requests.filter(r=>r.method==='POST').every(r=>r.path==='/api/studies'));
 console.log('PASS: setup-only save, immutable split display, prognosis horizon, duplicate/uncertain saves, read-only reopen, failed dataset recovery.');
})().catch(error=>{console.error(error);process.exitCode=1;});
