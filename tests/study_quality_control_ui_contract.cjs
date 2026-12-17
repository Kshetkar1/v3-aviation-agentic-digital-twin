/* Invented browser-state test: no provider, reference service, or live browser. */
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const ids=new Map();
class E {
  constructor(tag='div'){this.tagName=tag;this.children=[];this.events={};this.value='';this.textContent='';this.disabled=false;this.checked=false;}
  set id(v){this._id=v;ids.set(v,this)} get id(){return this._id}
  get firstChild(){return this.children[0]} get options(){return this.children}
  append(...v){this.children.push(...v)} replaceChildren(...v){this.children=v}
  addEventListener(k,fn){this.events[k]=fn} setAttribute(k,v){this[k]=v}
  fire(k='click'){if(!this.disabled)return this.events[k]?.({preventDefault(){}})}
  click(){this.clicked=true;downloads.push(this)}
}
const host=new E();host.id='study-quality-control';
const f=id=>ids.get(id),calls=[],downloads=[],blobs=[],hash='a'.repeat(64),pair='b'.repeat(32),otherPair='c'.repeat(32);
const forecast=process.argv.includes('--forecast');
const packet={schema_version:1,kind:forecast?'blinded_prognosis_qc_packet':'blinded_diagnosis_qc_packet',pair_id:pair,packet_sha256:hash,
 evaluation_protocol:{prompt_version:forecast?'paired_prognosis_semantic_v1':'paired_semantic_review_v3_rubric_bound'},
 evaluation_context:{observation_text:'Invented approved clue.',task:{question:'Will the aircraft drift?',observation_cutoff:'At the start of landing',forecast_event:'Drift',forecast_horizon:'Until stop'}},reference:{text:'Invented reference.'},
 predictions:{answer_1:{text:'Invented answer A',status:'completed'},answer_2:{text:'Invented answer B',status:'completed'}}};
const response={reference_assessment:{status:'scorable',reason:'Invented comparison',evidence_quotes:[],core_causes:[]},
 scores:{answer_1:{category:'correct'},answer_2:{category:'partly_correct'}}};
let records=[],failSave=false,active=false;
const ctx={document:{getElementById:id=>ids.get(id),createElement:tag=>new E(tag)},
 window:{StudyExecutionUI:{isActive:()=>active},StudyLearningUI:{isActive:()=>false}},
 Blob:class {constructor(parts,options){this.parts=parts;this.options=options;blobs.push(this)}},
 URL:{createObjectURL:()=> 'blob:invented',revokeObjectURL:()=>{}},
 fetch:async(url,options={})=>{
   const method=options.method||'GET',body=options.body&&JSON.parse(options.body);calls.push({url,method,body});
   if(method==='POST'&&failSave)throw Error('Invented lost reply');
   let data;
   if(method==='POST'){
     data={kind:url.endsWith('/qc-adjudications')?'whole_pair_qc_adjudication':'independent_qc_review',
       qc_sha256:(records.length?'e':'d').repeat(64),packet_sha256:hash,reviewer:body.reviewer,response:body.response,created_at:'2000-01-01T00:00:00Z'};
     records.push(data);
   } else if(url.endsWith('/qc-packet'))data={...packet,pair_id:url.includes(otherPair)?otherPair:pair};
   else if(url.endsWith('/qc-reviews'))data={pair_id:url.includes(otherPair)?otherPair:pair,packet_sha256:hash,quality_control:records};
   else if(url.endsWith('/qc-pairs'))data={runs:[{pair_id:pair,locked:true,evaluated:true,task_type:forecast?'prognosis':'diagnosis',case_id:'invented-case'},
     {pair_id:otherPair,locked:true,evaluated:true,task_type:forecast?'prognosis':'diagnosis',case_id:'other-invented-case'},
     {pair_id:'unlocked',locked:false,evaluated:false,task_type:'diagnosis'}]};
   else { // Trap the old full-result request: this content must never be fetched by blinded review UI.
     data={pair:{pair_id:pair},locked:true,evaluated:true,evaluation:{quality_control:records,
       scores:{without_history:{category:'incorrect'},with_history:{category:'correct'}}},predictions:{without_history:{text:'PRIVATE_LABELLED_OUTPUT'}}};
   }
   return {ok:true,status:200,json:async()=>structuredClone(data)};
 }};
vm.createContext(ctx);vm.runInContext(fs.readFileSync('web/study-quality-control.js','utf8'),ctx);
const tick=()=>new Promise(setImmediate),click=async id=>{await f(id).fire();await tick()};
function enterReview(){
 f('qc-reviewer-kind').value='human';f('qc-reviewer').value='Invented Reviewer';f('qc-reviewer').fire('input');
 f('qc-response').value=JSON.stringify(response);f('qc-response').fire('input');
 f('qc-confirm').checked=true;f('qc-confirm').fire('change');
}
(async()=>{
 assert.equal(calls.length,0);ctx.window.StudyQualityControlUI.setStudy({study_id:'study'});await tick();
 assert.equal(calls.length,0,'Selecting study does not open any reference');
 await click('qc-refresh');assert.equal(calls.length,1);assert(calls[0].url.endsWith('/qc-pairs'));
 assert(!calls.some(c=>c.url.includes('/qc-packet')));assert(f('qc-save').disabled);
 assert.equal(f('qc-pair').options.length,3,'Only locked evaluated diagnosis pairs listed');
 f('qc-pair').value=pair;f('qc-pair').fire('change');await click('qc-open');
 assert(calls.some(c=>c.url.endsWith('/qc-packet')));
 assert(!calls.some(c=>c.url.endsWith('/runs')||c.url.endsWith('/'+pair)||c.url.endsWith('/'+otherPair)),
   'Blinded review must never fetch a full condition-labelled result or original scores');
 await click('qc-download');assert.equal(blobs.length,1);
 const exported=JSON.parse(blobs[0].parts[0]);assert.deepEqual(exported,packet);
 assert(!JSON.stringify(exported).includes('without_history'));assert.equal(downloads[0].download,`blinded-review-${pair}.json`);
 enterReview();assert(!f('qc-save').disabled);assert(f('qc-apply').disabled);
 await click('qc-save');let posts=calls.filter(c=>c.method==='POST');assert.equal(posts.length,1);
 assert(posts[0].url.endsWith('/qc-reviews'));assert.deepEqual(posts[0].body,{packet_sha256:hash,reviewer:{kind:'human',identity:'Invented Reviewer'},response});
 assert.equal(records[0].kind,'independent_qc_review');assert.match(f('qc-status').textContent,/Effective scores have not changed/);
 assert(!f('qc-confirm').checked);assert(!f('qc-apply-confirm').checked);
 f('qc-review').value=records[0].qc_sha256;f('qc-review').fire('change');
 f('qc-confirm').checked=true;f('qc-confirm').fire('change');assert(f('qc-apply').disabled);
 f('qc-reason').value='Compared both answers with the same reference.';f('qc-reason').fire('input');assert(f('qc-apply').disabled);
 f('qc-apply-confirm').checked=true;f('qc-apply-confirm').fire('change');await click('qc-apply');
 posts=calls.filter(c=>c.method==='POST');assert.equal(posts.length,2);assert(posts[1].url.endsWith('/qc-adjudications'));
 assert.deepEqual(posts[1].body.review_ids,[records[0].qc_sha256]);assert.equal(posts[1].body.reason,'Compared both answers with the same reference.');
 // A lost save reply must not silently enable another save before read reconciliation.
 enterReview();failSave=true;await click('qc-save');assert(f('qc-save').disabled);assert(f('qc-apply').disabled);
 const failedPostCount=calls.filter(c=>c.method==='POST').length;await click('qc-save');assert.equal(calls.filter(c=>c.method==='POST').length,failedPostCount);
 failSave=false;await click('qc-refresh');enterReview();assert(!f('qc-save').disabled,'Refresh reconciles saved receipts before allowing another explicit action');
 f('qc-pair').value=otherPair;f('qc-pair').fire('change');assert.equal(f('qc-response').value,'');assert.equal(f('qc-reason').value,'');assert(!f('qc-confirm').checked);assert(f('qc-save').disabled);
 await click('qc-open');enterReview();ctx.window.StudyQualityControlUI.setStudy({study_id:'different-study'});
 assert.equal(f('qc-response').value,'');assert(f('qc-save').disabled);assert(f('qc-download').disabled);
 assert(calls.every(c=>!c.url.includes('/start')&&!c.url.includes('/provider')&&!c.url.includes('/evaluate')));
 console.log('PASS: blinded metadata/packet, candidate-only review, explicit whole-pair decision, unknown-save reconciliation and stale-input clearing; no execution.');
})().catch(e=>{console.error(e);process.exitCode=1});
