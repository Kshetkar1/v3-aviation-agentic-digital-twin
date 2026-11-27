"""Execute actual UI request functions in Node with isolated fake transport/DOM."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Node is required for the actual JavaScript contract checks")
class UIErrorContractTests(unittest.TestCase):
    def execute(self, snippet):
        script = r'''
const fs=require("fs"),vm=require("vm"),assert=require("assert/strict");
const source=fs.readFileSync("web/app.js","utf8");
function actual(name,next){const start=source.indexOf(name),end=source.indexOf(next,start+name.length);assert(start>=0&&end>start);return source.slice(start,end);}
(async()=>{''' + snippet + r'''})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        result = subprocess.run([shutil.which("node"), "-e", script], cwd=ROOT,
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_progress_transport_failure_leaves_run_active_and_never_reposts(self):
        self.execute(r'''
let calls=[],timers=[],dom={textContent:""};
const context={runProgress:{id:"active-run",running:true,controller:null,timer:null},state:{page:"workspace"},
 AbortController,encodeURIComponent,renderRunProgress:()=>{},$:()=>dom,
 fetch:async(url,options)=>{calls.push({url,options});throw new Error("simulated progress-only network failure")},
 setTimeout:(callback,ms)=>{timers.push({callback,ms});return 1;},clearTimeout:()=>{}};
vm.createContext(context);vm.runInContext(actual("async function pollRunProgress(","function startRunProgress("),context);
await context.pollRunProgress("active-run");
assert.equal(calls.length,1);assert.equal(calls[0].url,"/api/progress/active-run");
assert.notEqual(calls[0].options.method,"POST");assert.equal(calls[0].options.signal.aborted,false);
assert.equal(context.runProgress.running,true);assert.equal(context.runProgress.id,"active-run");
assert.equal(timers.length,1);assert.match(dom.textContent,/progress|working|unavailable/i);
''')

    def test_run_transport_error_does_not_automatically_retry(self):
        self.execute(r'''
let calls=0;
const context={fetch:async()=>{calls++;throw new Error("simulated network failure")},stringValue:String,Error};
vm.createContext(context);vm.runInContext(actual("async function api(","function flowNode("),context);
await assert.rejects(context.api("/api/run",{method:"POST",body:"{}"}),/simulated network failure/);
assert.equal(calls,1,"A failed run must wait for an explicit user retry");
''')

    def test_failed_response_preserves_partial_receipt_and_never_retries(self):
        self.execute(r'''
let calls=0;const partial={run_id:"fake-saved-partial",status:"cancelled",events:[{stage:"coordinate",status:"completed"}]};
const context={fetch:async()=>{calls++;return{ok:false,status:409,json:async()=>({error:"Run stopped by user",partial})}},stringValue:String,Error};
vm.createContext(context);vm.runInContext(actual("async function api(","function flowNode("),context);
let caught;try{await context.api("/api/run",{method:"POST",body:"{}"})}catch(error){caught=error;}
assert(caught);assert.equal(caught.partial,partial);assert.equal(caught.message,"Run stopped by user");assert.equal(calls,1);
''')

    def test_stop_is_explicit_idempotent_and_does_not_abort_the_request(self):
        self.execute(r'''
let calls=[],dom=new Map();const node=key=>{if(!dom.has(key))dom.set(key,{textContent:"",disabled:false});return dom.get(key)};
const context={runProgress:{id:"active-run",running:true,stopRequested:false},$:node,encodeURIComponent,
 api:async(url,options)=>{calls.push({url,options});return{status:"stopping"}},renderRunProgress:()=>{}};
vm.createContext(context);vm.runInContext(actual("async function requestRunStop(","function showRunFailure("),context);
assert.equal(calls.length,0);await context.requestRunStop();await context.requestRunStop();
assert.equal(calls.length,1);assert.equal(calls[0].url,"/api/progress/active-run/stop");
assert.equal(calls[0].options.method,"POST");assert.equal(context.runProgress.running,true);
assert.equal(context.runProgress.stopRequested,true);
''')

    def test_retry_restores_input_for_review_without_submitting(self):
        self.execute(r'''
let calls=0,dom=new Map();const node=key=>{if(!dom.has(key))dom.set(key,{value:"",textContent:"",focus:()=>{},replaceChildren:()=>{}});return dom.get(key)};
const context={state:{busy:false,caseBusy:false,historyBusy:false},runProgress:{lastAttempt:{kind:"standalone",payload:{mode:"live",condition:"without_history",narrative:"Synthetic saved draft",historical_reports:[]}}},
 $:node,navigatePage:()=>{},switchWorkflow:()=>{},switchMode:()=>{},addHistory:()=>{},updateHistoryVisibility:()=>{},api:async()=>{calls++;throw Error("Retry must not submit")}};
vm.createContext(context);vm.runInContext(actual("async function reviewRetryInput(","function prepareNewCase("),context);
await context.reviewRetryInput();assert.equal(calls,0);
assert.equal(node("#narrative").value,"Synthetic saved draft");assert.match(node("#run-retry-guidance").textContent,/submit|review/i);
''')

    def test_error_panel_explains_stage_and_keeps_previous_result(self):
        self.execute(r'''
let dom=new Map(),paused=0,highlights=[];const node=key=>{if(!dom.has(key))dom.set(key,{textContent:"",hidden:true,classList:{remove:()=>{},add:()=>{}}});return dom.get(key)};
const previous={run_id:"older-completed-run"};const context={state:{run:previous},runProgress:{lastAttempt:{},last:null,running:true},$:node,listValue:x=>Array.isArray(x)?x:[],humanize:String,
 pauseRunProgress:()=>paused++,highlightLiveFlow:value=>highlights.push(value)};
vm.createContext(context);vm.runInContext(actual("function showRunFailure(","async function reviewRetryInput("),context);
context.showRunFailure({message:"A simulated provider timeout",partial:{status:"failed",events:[{stage:"synthesize",actor:"Astra",status:"failed"}]}});
assert.equal(node("#run-failure-panel").hidden,false);assert.match(node("#run-failure-reason").textContent,/timeout/);
assert.match(node("#run-failure-stage").textContent,/synthesize/);assert.equal(context.state.run,previous);
assert.match(node("#run-failure-preserved").textContent,/previous saved run/);
assert.equal(paused,1);assert.equal(highlights.length,1);assert.equal(highlights[0].status,"failed");
assert.equal(highlights[0].stages[0].stage,"synthesize");assert.equal(context.runProgress.running,false);
''')

    def test_interrupted_post_stays_pending_until_terminal_metadata(self):
        # Run both paths: a positive "still running" report and no usable report.
        self.execute(r'''
for(const scenario of [{metadata:"running",kind:"standalone"},{metadata:"unavailable",kind:"linked"}]){
 let calls=[],timers=[],terminal=false,dom=new Map();
 const node=key=>{if(!dom.has(key))dom.set(key,{textContent:"",hidden:false,disabled:false,style:{},
  classList:{toggle:()=>{},remove:()=>{},add:()=>{}},setAttribute:()=>{},removeAttribute:()=>{}});return dom.get(key)};
 const context={runProgress:{id:"interrupted-run",running:true,pending:true,responsePending:true,serverAcknowledged:false,
  stopRequested:false,lastAttempt:{kind:scenario.kind},timer:null,controller:null},
  state:{page:"workspace",busy:true,caseBusy:true},$:node,document:{querySelectorAll:()=>[]},
  AbortController,encodeURIComponent,humanize:String,highlightLiveFlow:()=>{},updateModeHelp:()=>{},renderCaseControls:()=>{},announce:()=>{},
  clearTimeout:()=>{},setTimeout:(fn,ms)=>{timers.push({fn,ms});return timers.length;},
  fetch:async(url,options)=>{calls.push({url,options});if(!terminal&&scenario.metadata==="unavailable")throw new Error("metadata unavailable");
   return{ok:true,json:async()=>({status:terminal?"cancelled":"running",completed_steps:1,total_steps:5,current_stage:"coordinate",percent:20})};}};
 vm.createContext(context);
 for(const [start,end] of [["function renderRunProgress(","function highlightLiveFlow("],
  ["function pauseRunProgress(","function startRunProgress("],
  ["async function finishRunProgress(","function progressPageChanged("],
  ["function setBusy(","function updateModeHelp("],
  ["function setCaseBusy(","async function caseAction("]])vm.runInContext(actual(start,end),context);
 await context.finishRunProgress(false);await new Promise(setImmediate);
 assert.equal(context.runProgress.pending,true,scenario.metadata);
 assert.equal(context.runProgress.uncertain,true);assert.equal(context.runProgress.running,true);
 assert.equal(context.runProgress.responsePending,false);
 if(scenario.kind==="linked"){context.setCaseBusy(false);assert.equal(context.state.caseBusy,true);}
 else{context.setBusy(false);assert.equal(context.state.busy,true);assert.equal(node("#run-button").disabled,true);}
 assert.equal(node("#retry-same-input").disabled,true);assert.equal(node("#start-new-case").disabled,true);
 assert(calls.every(call=>call.url==="/api/progress/interrupted-run"&&call.options.method!=="POST"));
 terminal=true;await context.pollRunProgress("interrupted-run");
 assert.equal(context.runProgress.pending,false);assert.equal(context.runProgress.running,false);
 assert.equal(context.runProgress.uncertain,false);
 if(scenario.kind==="linked")assert.equal(context.state.caseBusy,false);else assert.equal(context.state.busy,false);
 assert.equal(node("#retry-same-input").disabled,false);assert.equal(node("#start-new-case").disabled,false);
 assert(calls.every(call=>call.options.method!=="POST"),"Neither recovery nor terminal polling may resubmit the run");
}
''')


if __name__ == "__main__":
    unittest.main()
