from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class TraceInspectorUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required for History label checks')
    def test_history_preserves_development_labels_as_text(self):
        script = r'''
const assert=require('assert/strict'),fs=require('fs'),vm=require('vm');
const source=fs.readFileSync('web/app.js','utf8'),context={humanize:x=>x};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('function historyRunTitle('),source.indexOf('function historyExecutionLabel(')),context);
assert.equal(context.historyRunTitle({label:'Development pilot / initial / with_history',mode:'live'}),'Development pilot / initial / with_history');
assert.equal(context.historyRunTitle({label:'<img src=x onerror=alert(1)>',mode:'live'}),'<img src=x onerror=alert(1)>');
assert.equal(context.historyRunTitle({label:' ',mode:'live'}),'Live run');
assert.equal(context.historyRunTitle({label:{},mode:'demo'}),'Invented demo');
assert.equal(context.historyRunTitle({}),'Saved run');
assert.equal(context.historyRunStatus({status:'completed',pilot_check_status:'failed'}),'completed · Pilot check failed');
assert.equal(context.historyRunStatus({status:'failed',partial:true}),'Incomplete');
assert.equal(context.historyRunStatus({status:'completed',pilot_check_status:'<private>'}),'completed');
assert(source.includes('el("strong","",historyRunTitle(metadata))'));
const helper=source.slice(source.indexOf('function el('),source.indexOf('function el(')+450);
assert(helper.includes('textContent'), 'History titles must use the text-safe element helper');
'''
        result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for workspace task checks')
    def test_task_contract_and_restore(self):
        script=r'''
const assert=require('assert/strict'),fs=require('fs'),vm=require('vm');
const values=new Map(['workspace-task-type','workspace-task-question','workspace-task-cutoff','workspace-forecast-event','workspace-forecast-horizon','workspace-prognosis-fields'].map(k=>[k,{value:''}]));
const s=fs.readFileSync('web/app.js','utf8'),context={$:key=>values.get(key.slice(1))};
vm.createContext(context);vm.runInContext(s.slice(s.indexOf('function restoreWorkspaceTask('),s.indexOf('$("#workspace-task-type").addEventListener')),context);
context.restoreWorkspaceTask({task_type:'diagnosis',question:'What caused this?',observation_cutoff:'Only these observations'});
let task=context.workspaceTask();assert.equal(task.forecast_event,null);assert.equal(task.forecast_horizon,null);assert(values.get('workspace-prognosis-fields').hidden);
values.get('workspace-task-type').value='prognosis';assert.throws(()=>context.workspaceTask(),/future event/);
context.restoreWorkspaceTask({task_type:'prognosis',question:'What happens next?',observation_cutoff:'Before stopping',forecast_event:'Stop on runway',forecast_horizon:'Until this landing roll ends'});
task=context.workspaceTask();assert.equal(task.forecast_horizon,'Until this landing roll ends');assert(!values.get('workspace-prognosis-fields').hidden);
'''
        result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for architecture UI tests')
    def test_recorded_architecture_and_tree(self):
        result=subprocess.run([shutil.which('node'),'tests/trace_inspector_contract.cjs'],cwd=ROOT,capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_primary_views_and_task_fields(self):
        html=(ROOT/'web/index.html').read_text()
        self.assertIn('id="workspace-trace-inspector"',html)
        self.assertIn('id="research-trace-inspector"',html)
        self.assertIn('<details class="legacy-trace">',html)
        for key in ('type','question','cutoff'):
            self.assertIn(f'for="workspace-task-{key}"',html)
        css=(ROOT/'web/style.css').read_text()
        self.assertIn('.trace-tree-chosen{fill:none;',css)
        self.assertIn('@media(max-width:820px)',css)
        self.assertIn('.trace-tree-canvas svg{width:100%;max-width:100%;height:auto}',css)
        self.assertIn('.trace-tree-dialog .trace-tree-canvas svg',css)
        self.assertIn('.trace-tree-dialog[open]{display:flex;flex-direction:column}',css)
        self.assertIn('height:calc(100vh - 24px)',css)
        self.assertIn('.trace-tree-dialog .trace-tree-zoom{position:sticky;',css)
        self.assertIn('Reports are ordered by event date',html)
        script=(ROOT/'web/trace-inspector.js').read_text()
        self.assertNotIn('setInterval(',script)
        self.assertNotIn('innerHTML',script)

    def test_workspace_starts_with_one_narrative(self):
        html = (ROOT / 'web/index.html').read_text()
        self.assertIn('<option value="standalone" selected>Standalone narrative</option>', html)
        self.assertIn('<div id="linked-case-controls" inert hidden>', html)
        self.assertIn('<form id="run-form">', html)
        script = (ROOT / 'web/app.js').read_text()
        self.assertIn('workflow:"standalone",caseRecord:', script)
        self.assertIn('historyReturnWorkflow:"standalone"', script)

if __name__=='__main__': unittest.main()
