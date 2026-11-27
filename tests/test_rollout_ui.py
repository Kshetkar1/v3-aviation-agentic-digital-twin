"""The optional rollout panel uses only the explicitly loaded source stage."""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Node is required for the rollout UI behavior check")
class RolloutUITests(unittest.TestCase):
    def test_explicit_calculation_source_changes_and_missing_values(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const ids=new Map(),events={},requests=[];
class Element{
 constructor(tag='div'){this.tagName=tag;this.children=[];this.events={};this.attrs={};this.textContent='';this.style={};this.hidden=false;this.open=false;}
 set id(value){this._id=value;ids.set(value,this);}get id(){return this._id;}
 set innerHTML(value){throw Error('Untrusted HTML must not be inserted');}
 append(...items){this.children.push(...items);}replaceChildren(...items){this.children=[...items];}
 setAttribute(name,value){this.attrs[name]=value;}addEventListener(name,fn){this.events[name]=fn;}
}
const loader=new Element();loader.id='real-pilot-loader';
const document={getElementById:id=>ids.get(id),createElement:tag=>new Element(tag),addEventListener:(name,fn)=>events[name]=fn};
const calc={status:'computed_deterministic',measurements:[{id:'a',speed_knots:40,remaining_feet:1000},{id:'b',speed_knots:30,remaining_feet:900}],
 segments:[{effective_deceleration_m_s2:1.30432598,speed_trend:'slowing'}],
 latest_stopping_projection:{status:'computed_conditional',stopping_distance_feet:128.5714,margin_feet:771.4286},
 comparison:{initial_model_at_current_state:{deceleration_m_s2:1.30432598,margin_feet:771.4286},updated_model_at_current_state:{deceleration_m_s2:1.30432598,margin_feet:771.4286}},
 uncertainty_status:'Measurement uncertainty is unquantified.',assumptions:['Constant deceleration only.'],source_quote:'<script>not executable</script>'};
const provenance={contract_sha256:'a'.repeat(64),source_field_sha256:'b'.repeat(64),report_id:'reviewed-report',
 selected_span_indices:[0,1],sample_sources:[{sample_id:'a',source_span_index:0,speed_token:'40',distance_token:'1000',private_note:'HIDDEN_RAW_METADATA'}]};
const first={case_id:'pilot-a',stage_id:'initial',stage_label:'Initial observations',provider_calls:0,calculation:calc,limitations:['Development only.'],
 provenance,source:{ev_id:'reviewed-event',aircraft_key:'1',source_archive:'reviewed-archive',private_note:'HIDDEN_RAW_METADATA'},
 review:{reviewer:'prepared-source-review',source_mapping_reviewed:true,mapping_note:'Paired source tokens checked',private_note:'HIDDEN_RAW_METADATA'}};
let mode='ok',pending=null;
const context={document,encodeURIComponent,fetch:async(path,options)=>{
 requests.push([path,options.method]);assert.equal(options.method,'GET');
 if(mode==='delay')return new Promise(resolve=>pending=resolve);
 if(mode==='error')return{ok:false,json:async()=>({error:'Reviewed sample mapping unavailable'})};
 if(mode==='changed')return{ok:true,json:async()=>({...first,provenance:{...provenance,contract_sha256:'c'.repeat(64)}})};
 if(mode==='changed-field')return{ok:true,json:async()=>({...first,provenance:{...provenance,source_field_sha256:'c'.repeat(64)}})};
 if(mode==='missing-projection')return{ok:true,json:async()=>({...first,calculation:{...calc,latest_stopping_projection:null}})};
 return{ok:true,json:async()=>JSON.parse(JSON.stringify(first))};
}};
vm.createContext(context);vm.runInContext(fs.readFileSync('web/rollout-view.js','utf8'),context);
const panel=ids.get('real-rollout-view'),content=ids.get('real-rollout-content');
const text=n=>[n.textContent,...n.children.map(text)].join('\n');
const loaded=stage=>'realpilot:loaded' in events&&events['realpilot:loaded']({detail:{case_id:'pilot-a',stage_id:stage,stage_label:'Loaded observations',provenance}});
(async()=>{
 assert.equal(panel.hidden,true);assert.equal(requests.length,0);
 loaded('initial');
 assert.equal(panel.hidden,false);assert.equal(panel.open,false);assert.equal(requests.length,0);
 panel.open=true;await panel.events.toggle();assert.equal(requests.length,1);
 assert.match(text(content),/same|Both rows/);assert.match(text(content),/not.*Bayesian|does not.*Bayesian/i);
 assert.match(text(content),/Measurement uncertainty is unquantified/);
 const tables=content.children.filter(n=>n.children.some(c=>c.tagName==='table'));
 assert(tables.length>=3);assert(tables.every(n=>n.style.overflowX==='auto'));
 assert.match(text(tables[1]),/≈ 1.3/);assert(!text(tables[1]).includes('1.30432598'));
 assert.match(text(content),/<script>not executable<\/script>/);
 assert.match(text(content),/reviewed-event/);assert.match(text(content),/Paired source tokens checked/);
 assert.match(text(content),/reviewed-report/);assert(!text(content).includes('HIDDEN_RAW_METADATA'));
 await panel.events.toggle();assert.equal(requests.length,1);
 events['realpilot:cleared']();assert.equal(panel.hidden,true);assert.equal(content.children.length,0);
 panel.open=true;await panel.events.toggle();assert.equal(requests.length,1);
 loaded('initial');
 mode='delay';panel.open=true;const oldRequest=panel.events.toggle();assert.equal(requests.length,2);
 loaded('later');
 pending({ok:true,json:async()=>first});await oldRequest;
 assert.equal(content.children.length,0);assert.equal(panel.open,false);
 loaded('initial');
 mode='error';panel.open=true;await panel.events.toggle();
 assert.match(text(panel),/Reviewed sample mapping unavailable/);assert.equal(content.children.length,0);
 loaded('initial');mode='changed';panel.open=true;await panel.events.toggle();
 assert.match(text(panel),/source changed/);assert.equal(content.children.length,0);
 loaded('initial');mode='changed-field';panel.open=true;await panel.events.toggle();
 assert.match(text(panel),/source changed/);assert.equal(content.children.length,0);
 loaded('initial');mode='missing-projection';panel.open=true;await panel.events.toggle();
 assert.match(text(content),/supported stopping projection is unavailable/);
 assert(!text(content).includes('no finite stopping distance'));
 events['realpilot:cleared']();const beforeSaved=requests.length;
 events['realpilot:saved-calculation']({detail:{packet:first,run_id:'saved-fixture-run',status:'completed'}});
 assert.equal(panel.hidden,false);assert.equal(panel.open,false);
 assert.match(text(panel),/Saved calculation · saved-fixture-run · no recalculation/);
 assert.match(text(content),/1.30432598/);assert.match(text(content),/reviewed-event/);
 panel.open=true;await panel.events.toggle();assert.equal(requests.length,beforeSaved);
 events['realpilot:saved-calculation']({detail:{packet:first,run_id:'failed-fixture-run',status:'failed'}});
 assert.match(text(panel),/retained from an incomplete run/);assert.equal(requests.length,beforeSaved);
 assert(requests.every(([path,method])=>method==='GET'&&path.endsWith('/rollout')));
})().catch(error=>{console.error(error);process.exitCode=1});
'''
        result = subprocess.run([shutil.which("node"), "-e", script], cwd=ROOT,
                                capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_script_is_deferred_after_real_case_loader(self):
        html = (ROOT / "web/index.html").read_text()
        self.assertIn('<script src="/rollout-view.js" defer></script>', html)
        self.assertLess(html.index('src="/real-pilot.js"'), html.index('src="/rollout-view.js"'))


if __name__ == "__main__": unittest.main()
