"""Side-by-side UI keeps inputs, progress, and outputs isolated."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "Node.js is required for the batch UI contract")
class BatchUIContractTests(unittest.TestCase):
    def test_side_by_side_streams_and_explicit_actions(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([shutil.which("node"), str(root / "tests" / "batch_ui_contract.cjs")],
                                cwd=root, capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


    def test_header_navigation_and_add_control_placement(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "web" / "index.html").read_text()
        header = html[html.index('<header class="topbar">'):html.index('</header>')]
        self.assertIn('id="open-multiple-runs"', header)
        self.assertIn('>Multiple runs</button>', header)
        self.assertLess(html.index('id="batch-inputs"'), html.index('id="batch-add-run"'))
        self.assertLess(html.index('id="batch-add-run"'), html.index('id="batch-model"'))
        script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('web/app.js','utf8');
const line=source.split('\n').find(line=>line.startsWith('$("#open-multiple-runs").addEventListener'));
assert(line);let page=null;const button={addEventListener:(event,handler)=>{assert.equal(event,'click');button.click=handler;}};
vm.runInNewContext(line,{$:selector=>{assert.equal(selector,'#open-multiple-runs');return button;},navigatePage:value=>{page=value;},closeViewMenu(){}});
button.click();assert.equal(page,'batch');
"""
        result = subprocess.run([shutil.which("node"), "-e", script], cwd=root,
                                capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


    def test_workspace_navigation_current_state(self):
        root = Path(__file__).resolve().parents[1]
        script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('web/app.js','utf8');
const nodes=new Map();const $=id=>{if(!nodes.has(id))nodes.set(id,{attrs:{},setAttribute(k,v){this.attrs[k]=v;}});return nodes.get(id);};
const context={$,state:{page:'research',ready:false},window:{HelpUI:{hide(){}},ResearchUI:{onPage(){}},SettingsUI:{onPage(){}},BatchUI:{onPage(){}}},progressPageChanged(){}};
vm.createContext(context);vm.runInContext(source.slice(source.indexOf('function setPage(page)'),source.indexOf('function navigatePage(page)')),context);
context.setPage('workspace');assert.equal($('#open-workspace').attrs['aria-current'],'page');assert.equal($('#open-multiple-runs').attrs['aria-current'],'false');assert.equal($('#workspace-page').hidden,false);assert.equal($('#research-page').hidden,true);
context.setPage('batch');assert.equal($('#open-workspace').attrs['aria-current'],'false');assert.equal($('#open-multiple-runs').attrs['aria-current'],'page');
let target=null;const button={addEventListener(event,fn){assert.equal(event,'click');this.click=fn;}};const line=source.split('\n').find(line=>line.startsWith('$("#open-workspace").addEventListener'));
vm.runInNewContext(line,{$:()=>button,navigatePage:page=>{target=page;},closeViewMenu(){}});button.click();assert.equal(target,'workspace');
const html=fs.readFileSync('web/index.html','utf8'),header=html.slice(html.indexOf('<header'),html.indexOf('</header>'));assert(header.includes('id="open-workspace"'));assert(header.includes('>Workspace</button>'));assert(!/id="open-workspace"[^>]*disabled/.test(header));
"""
        result = subprocess.run([shutil.which("node"), "-e", script], cwd=root,
                                capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
