"""The real-case picker loads reviewed evidence only after an explicit action."""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Node is required for the real-case UI behavior checks")
class RealPilotUITests(unittest.TestCase):
    def test_picker_preserves_drafts_and_never_starts_inference(self):
        script = r'''
const assert=require('assert'),fs=require('fs'),vm=require('vm');
const ids=new Map();
class Element {
  constructor(tag='div'){this.tagName=tag;this.children=[];this.events={};this.value='';this.hidden=false;this.disabled=false;this.textContent='';}
  set id(value){this._id=value;ids.set(value,this);} get id(){return this._id;}
  append(...items){this.children.push(...items);}
  before(node){this.insertedBefore=node;}
  setAttribute(key,value){this[key]=value;}
  replaceChildren(...items){this.children=[...items];}
  addEventListener(name,fn){this.events[name]=fn;}
  focus(){this.focused=true;}
  scrollIntoView(){}
  async click(){if(!this.disabled)return this.events.click?.({target:this});}
}
for(const [,id] of fs.readFileSync('web/index.html','utf8').matchAll(/id="([^"]+)"/g))ids.set(id,new Element());
const documentEvents={},requests=[],loads=[],navigation=[];
let ready=true,draft='Existing unsaved narrative',failStage=false,failLearning=false,failInspection=false;
const version={version_id:'b'.repeat(64),label:'Stored learning from separate reports',source_report_count:2,roles_with_notes:1,
  role_changes:[{role:'electrical',before_note_count:0,after_note_count:3},{role:'general',before_note_count:0,after_note_count:0}]};
const knowledge={knowledge_version:version.version_id,role_states:{electrical:{before:{note_count:0},after:{note_count:3,notes:[
  {text:'Historical interpretation only',quote:'SOURCE_QUOTATION_ONLY',report_id:'prepared-source'}]},limitations:['Not current case evidence']},
  general:{before:{note_count:0},after:{note_count:0,notes:[]},limitations:[]}}};
const metadata={case_id:'reviewed-case',label:'Reviewed development case',event_date:'2024-01-01',development_only:true,
  source:{ev_id:'source-event'},review:{release_basis:'Controlled retrospective release; not live telemetry'},
  stages:[{id:'early',label:'First observations',note:'Earlier observations only'},{id:'later',label:'More observations',note:'Adds reviewed evidence'}],
  limitations:['Development case only','No causal probability model supplied']};
const packet={...metadata,stage_id:'early',stage_label:'First observations',narrative:'SOURCE_EXACT_CURRENT_OBSERVATION',
  numerical_model_status:'unavailable',causal_model_status:'unavailable',provenance:{contract_sha256:'a'.repeat(64)}};
const context={document:{getElementById:id=>ids.get(id),createElement:tag=>new Element(tag),addEventListener:(name,fn)=>documentEvents[name]=fn},
  window:{canLoadReviewedPilotInput:()=>ready,loadReviewedPilotInput:async p=>{if(!ready)throw Error('Active run');draft=p.narrative;loads.push(p);},HelpUI:{describe(){}}},
  navigatePage:page=>navigation.push(page),encodeURIComponent,
  fetch:async(path,options)=>{requests.push([path,options.method]);assert.equal(options.method,'GET');let value;
    if(path==='/api/real-pilot/cases')value={cases:[{case_id:'reviewed-case',label:'Reviewed development case'}]};
    else if(path==='/api/real-pilot/cases/reviewed-case')value=metadata;
    else if(path==='/api/real-pilot/cases/reviewed-case/learning'){
      if(failLearning)return{ok:false,json:async()=>({error:'Learning integrity check failed'})};
      value={versions:[version,{version_id:'c'.repeat(64),label:'No supported notes',notes_count:0,source_count:2,role_count:3},
        {version_id:'d'.repeat(64),status:'unavailable',label:'Broken saved version',notes_count:99}]};
    }
    else if(path==='/api/real-pilot/cases/reviewed-case/learning/'+version.version_id){
      if(failInspection)return{ok:false,json:async()=>({error:'Version source changed'})};
      value={summary:version,knowledge};
    }
    else if(path==='/api/real-pilot/cases/reviewed-case/stages/early'){
      if(failStage)return{ok:false,json:async()=>({error:'Source integrity check failed'})};value=packet;
    }else throw Error('Unexpected request '+path);
    return{ok:true,json:async()=>JSON.parse(JSON.stringify(value))};
  }};
vm.createContext(context);vm.runInContext(fs.readFileSync('web/real-pilot.js','utf8'),context);
const settle=()=>new Promise(setImmediate),field=id=>ids.get(id),text=n=>[n.textContent,...n.children.map(text)].join('\n');
(async()=>{
  await settle();assert.equal(draft,'Existing unsaved narrative');assert.equal(loads.length,0);
  assert.deepEqual(requests.map(x=>x[0]),['/api/real-pilot/cases']);
  field('real-pilot-case').value='reviewed-case';await field('real-pilot-case').events.change();
  assert.equal(draft,'Existing unsaved narrative');assert.equal(loads.length,0);
  assert.equal(requests.length,3);assert(!text(field('real-pilot-details')).includes(packet.narrative));
  assert.equal(field('real-pilot-learning').value,'');
  assert.equal(field('real-pilot-learning').disabled,false);
  assert.match(field('real-pilot-learning-status').textContent,/without-history/);
  assert.match(field('real-pilot-learning-status').textContent,/1 unavailable/);
  assert(!field('real-pilot-learning').children.some(item=>item.value==='d'.repeat(64)));
  assert.match(text(field('real-pilot-details')),/retrospective/);
  assert(!text(field('real-pilot-details')).includes('HIDDEN_FUTURE_OBSERVATION'));
  field('real-pilot-stage').value='later';field('real-pilot-stage').events.change();
  assert.equal(requests.length,3);assert.equal(draft,'Existing unsaved narrative');
  field('real-pilot-stage').value='early';field('real-pilot-stage').events.change();
  ready=false;await field('real-pilot-load').click();assert.equal(requests.length,3);assert.equal(loads.length,0);
  ready=true;await field('real-pilot-load').click();assert.equal(loads.length,1);assert.equal(draft,packet.narrative);
  assert.equal(loads[0].stage_id,'early');assert.equal(field('real-pilot-preview').hidden,false);
  assert.equal(loads[0].knowledge_version,null);
  assert.match(field('real-pilot-status').textContent,/No model call has started/);
  const previousRequests=requests.length;
  field('real-pilot-learning').value=version.version_id;field('real-pilot-learning').events.change();
  assert.equal(requests.length,previousRequests);assert.equal(loads.length,1);
  assert.match(field('real-pilot-learning-status').textContent,/3 notes/);
  assert.match(field('real-pilot-learning-status').textContent,/2 source reports/);
  assert.match(field('real-pilot-learning-status').textContent,/2 specialist perspectives \(1 with notes\)/);
  assert.equal(field('real-pilot-learning-inspection').hidden,false);
  field('real-pilot-learning-inspection').open=true;await field('real-pilot-learning-inspection').events.toggle();
  assert.equal(requests.length,previousRequests+1);
  assert.match(text(field('real-pilot-learning-content')),/electrical: 0 → 3 notes/);
  assert.match(text(field('real-pilot-learning-content')),/SOURCE_QUOTATION_ONLY/);
  assert.match(text(field('real-pilot-learning-content')),/No supported notes/);
  assert.equal(loads.length,1);
  failInspection=true;await field('real-pilot-learning-inspection').events.toggle();
  assert.match(text(field('real-pilot-learning-content')),/Version source changed/);
  assert(!text(field('real-pilot-learning-content')).includes('SOURCE_QUOTATION_ONLY'));
  await field('real-pilot-load').click();assert.equal(loads.length,2);
  assert.equal(loads[1].knowledge_version,version.version_id);
  assert.equal(loads[1].learning_summary.source_count,2);
  assert.match(field('real-pilot-status').textContent,/with saved historical learning/);
  field('real-pilot-learning').value='c'.repeat(64);field('real-pilot-learning').events.change();
  assert.match(field('real-pilot-learning-status').textContent,/No supported notes/);
  assert.equal(field('real-pilot-learning-inspection').open,false);
  documentEvents['realpilot:cleared']();assert.equal(field('real-pilot-preview').hidden,true);
  assert.match(field('real-pilot-status').textContent,/custom draft/);
  draft='Another unsaved draft';failStage=true;await field('real-pilot-load').click();
  assert.equal(loads.length,2);assert.equal(draft,'Another unsaved draft');
  assert.match(field('real-pilot-status').textContent,/Source integrity check failed/);
  await field('real-pilot-refresh').click();assert.equal(draft,'Another unsaved draft');assert.equal(loads.length,2);
  failLearning=true;field('real-pilot-case').value='reviewed-case';await field('real-pilot-case').events.change();
  assert.equal(field('real-pilot-learning').value,'');assert.equal(field('real-pilot-learning').disabled,true);
  assert.match(field('real-pilot-learning-status').textContent,/Learning integrity check failed/);
  assert.equal(field('real-pilot-load').disabled,false);assert.equal(draft,'Another unsaved draft');
  failStage=false;await field('real-pilot-load').click();assert.equal(loads.length,3);
  assert.equal(loads[2].knowledge_version,null);
  await field('research-open-real-pilot').click();assert.deepEqual(navigation,['workspace']);assert.equal(field('real-pilot-loader').open,true);
  assert(requests.every(([path,method])=>method==='GET'&&path.startsWith('/api/real-pilot/cases')));
})().catch(e=>{console.error(e);process.exitCode=1});
'''
        result = subprocess.run([shutil.which("node"), "-e", script], cwd=ROOT,
                                capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_loader_has_one_entrypoint_before_the_existing_workflow(self):
        html = (ROOT / "web" / "index.html").read_text()
        self.assertEqual(html.count('id="real-pilot-loader"'), 1)
        self.assertLess(html.index('id="real-pilot-loader"'), html.index('id="workflow-mode"'))
        self.assertGreater(html.index('src="/real-pilot.js"'), html.index('src="/app.js"'))
        self.assertIn('id="real-pilot-load" class="secondary-button" type="button"', html)
        self.assertIn('id="research-open-real-pilot"', html)


if __name__ == "__main__":
    unittest.main()
