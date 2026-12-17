from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class SearchConnectionUITests(unittest.TestCase):
    def test_masked_field_and_dedicated_buttons(self):
        html = (ROOT / 'web/index.html').read_text()
        field = re.search(r'<input\s+id="search-connection-key"[^>]*>', html).group()
        self.assertIn('type="password"', field)
        self.assertIn('autocomplete="new-password"', field)
        self.assertRegex(html, r'id="search-connection-save"[^>]*type="button"')
        self.assertIn('/search-connection.js', html)
        script = (ROOT / 'web/search-connection.js').read_text()
        for forbidden in ('localStorage', 'sessionStorage', 'console.', 'clipboard', '/api/settings/key'):
            self.assertNotIn(forbidden, script)

    @unittest.skipUnless(shutil.which('node'), 'Node required for UI behavior checks')
    def test_save_clears_secrets_uncertain_save_requires_refresh_and_navigation_clears(self):
        harness = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
class E {constructor(){this.events={};this.value='';this.disabled=false;this.hidden=false;this.textContent='';} addEventListener(k,f){this.events[k]=f;} fire(k,event={}){return this.events[k]?.(event);}}
const names=['settings-page','settings-form','search-connection-key','search-connection-save','search-connection-refresh','search-connection-status','search-connection-state'];
const els=Object.fromEntries(names.map(n=>[n,new E()]));
const winEvents={},docEvents={},observers=[],calls=[];
let pending=null,postMode='uncertain';
const publicStatus=()=>({provider:'tavily',configured:true,writable:true,storage:'macOS Keychain',search_enabled:false});
const context={document:{hidden:false,getElementById:id=>els[id],addEventListener:(k,f)=>docEvents[k]=f},window:{addEventListener:(k,f)=>winEvents[k]=f},MutationObserver:class {constructor(cb){observers.push(cb);}observe(){}},fetch:async(url,options={})=>{
 calls.push({url,options});
 assert.equal(url,'/api/settings/search');assert.equal(options.cache,'no-store');
 if(options.method==='POST'){
  assert.equal(els['search-connection-key'].value,'','clear before network');
  assert.deepEqual(JSON.parse(options.body),{api_key:'tvly-invented-fixture-only'});
  if(postMode==='uncertain')throw Error('tvly-invented-fixture-only');
  if(postMode==='deferred')return new Promise(resolve=>{pending=resolve});
 }
 return {ok:true,json:async()=>publicStatus()};
}};
vm.createContext(context);vm.runInContext(fs.readFileSync('web/search-connection.js','utf8'),context);
const flush=()=>new Promise(setImmediate),field=els['search-connection-key'],save=els['search-connection-save'];
const enter=()=>{field.value='tvly-invented-fixture-only';field.fire('input');};
(async()=>{
 await flush();assert.equal(calls.length,1);assert.equal(field.disabled,false);
 enter();assert.equal(save.disabled,false);await save.fire('click');
 assert.equal(field.value,'');assert.equal(save.disabled,true);assert.equal(field.disabled,true);
 assert(!els['search-connection-status'].textContent.includes('tvly-'));
 enter();await save.fire('click');assert.equal(calls.filter(c=>c.options.method==='POST').length,1,'no uncertain retry');
 await els['search-connection-refresh'].fire('click');assert.equal(field.disabled,false);assert.equal(field.value,'');
 postMode='success';enter();let prevented=false,stopped=false;
 field.fire('keydown',{key:'Enter',preventDefault(){prevented=true},stopPropagation(){stopped=true}});
 await flush();assert(prevented&&stopped);assert.equal(field.value,'');
 assert.match(els['search-connection-status'].textContent,/Saved; search not enabled/);
 enter();els['settings-page'].hidden=true;observers[0]();assert.equal(field.value,'');
 els['settings-page'].hidden=false;observers[0]();enter();winEvents.pagehide();assert.equal(field.value,'');
 enter();context.document.hidden=true;docEvents.visibilitychange();assert.equal(field.value,'');
 context.document.hidden=false;
 postMode='deferred';enter();const saving=save.fire('click');await flush();
 els['settings-page'].hidden=true;observers[0]();
 pending({ok:true,json:async()=>publicStatus()});await saving;
 els['settings-page'].hidden=false;observers[0]();await flush();
 assert.equal(field.value,'');assert.equal(field.disabled,false);
 assert(calls.filter(c=>c.options.method==='POST').length===3);
 console.log('PASS: masked key entry, clearing, safe status, uncertain-save refresh, stale navigation response.');
})().catch(e=>{console.error(e);process.exitCode=1});
'''
        result = subprocess.run([shutil.which('node'), '-e', harness], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == '__main__':
    unittest.main()
