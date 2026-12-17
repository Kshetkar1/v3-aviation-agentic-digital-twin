from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class UsageTrackerUITests(unittest.TestCase):
    def test_read_only_no_secret_or_provider_call(self):
        source = (ROOT / 'web/usage-tracker.js').read_text()
        self.assertEqual(source.count('fetch('), 1)
        self.assertIn('fetch("/api/usage-tracker", {cache: "no-store"})', source)
        for forbidden in ('localStorage', 'sessionStorage', 'innerHTML', 'console.', 'api_key', 'method: "POST"'):
            self.assertNotIn(forbidden, source)
        self.assertIn('separate Codex log below is not combined', source)
        self.assertIn('these are not confirmed charges', source)

    @unittest.skipUnless(shutil.which('node'), 'Node required for UI behavior checks')
    def test_selected_union_totals_render_safely_and_failed_refresh_clears(self):
        harness = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class Element {
 constructor(tag){this.tag=tag;this.children=[];this.events={};this.textContent='';this.hidden=false;this.selected=false;}
 append(...items){this.children.push(...items)}
 replaceChildren(...items){this.children=items}
 setAttribute(k,v){this[k]=v}
 addEventListener(k,f){this.events[k]=f}
 get options(){return this.children}
 fire(k){return this.events[k]?.()}
}
const panel=new Element('section'),page=new Element('page');
const all=()=>{const out=[];const walk=n=>{out.push(n);for(const c of n.children)walk(c)};walk(panel);return out};
const find=text=>all().find(n=>n.textContent===text);
const metrics=(cost,input=10)=>({call_count:1,settled_calls:1,held_calls:0,input_tokens:input,output_tokens:2,total_tokens:input+2,unknown_token_calls:0,estimated_cost_usd:String(cost),unresolved_hold_usd:'0',search_credits:0,search_credits_held:0});
const calls=[{...metrics(1),call_id:'1',run_ids:['a'],model:'<img src=x>',stage:'Analysis'}, {...metrics(2),call_id:'2',run_ids:['a','b'],model:'Sol',stage:'Synthesis'}, {...metrics(4),call_id:'3',run_ids:['c'],model:'Sol',stage:'Synthesis'}];
const totals={...metrics(7,30),call_count:3,output_tokens:6};
let fail=false,requests=0;
const context={document:{createElement:tag=>new Element(tag),getElementById:id=>id==='usage-tracker-panel'?panel:page},MutationObserver:class{observe(){}},fetch:async(url,opts)=>{requests++;assert.equal(url,'/api/usage-tracker');assert.equal(opts.cache,'no-store');assert.equal(opts.method,undefined);if(fail)throw Error('sensitive backend error');return{ok:true,json:async()=>({schema_version:1,status:'complete',totals,calls,run_labels:{a:'2026-11-29 · no history'}})}}};
vm.createContext(context);vm.runInContext(fs.readFileSync('web/usage-tracker.js','utf8'),context);
const flush=()=>new Promise(setImmediate);
(async()=>{
 await flush();assert.equal(requests,1);
 const select=all().find(n=>n.tag==='select');assert.equal(select.options.length,3);assert.equal(select.options[0].textContent,'2026-11-29 · no history');assert.equal(select.options[0].value,'a');assert.equal(select.options[1].textContent,'Saved run 2');
 assert(all().some(n=>n.textContent==='<img src=x>'),'untrusted name rendered as text');
 select.options[0].selected=true;select.options[1].selected=true;select.fire('change');
 assert(all().some(n=>n.textContent.includes('2 selected run(s): 2 calls')),'shared call counted once');
 assert(all().some(n=>n.textContent.includes('$3.0000 known estimated subtotal')));
 assert.equal(requests,1,'selecting tests is local');
 find('Use all recorded calls').fire('click');assert(all().some(n=>n.textContent.includes('All recorded calls: 3 calls')));
 fail=true;await find('Refresh usage').fire('click');
 assert(all().some(n=>n.textContent.includes('Usage records could not be read')));
 assert(!all().some(n=>n.textContent.includes('$7.0000')),'stale totals removed');
 assert(!all().some(n=>n.textContent.includes('sensitive backend error')));
 console.log('PASS');
})().catch(error=>{console.error(error);process.exitCode=1});
'''
        result = subprocess.run([shutil.which('node'), '-e', harness], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
