"""The ranking view must not hide candidates or rewrite saved handoffs."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "Node.js is required for the ranking UI contract")
class CandidateHandoffUITests(unittest.TestCase):
    def test_all_rankings_visible_and_historical_selection_preserved(self):
        root = Path(__file__).resolve().parents[1]
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('web/app.js','utf8');
const start=source.indexOf('function renderMainJevScores()');
const end=source.indexOf('function causeLikelihoods(',start);
class Element {constructor(tag,cls,text){this.className=cls;this.textContent=text||'';this.children=[];}append(...items){this.children.push(...items);}}
const flatten=node=>[node.textContent,...node.children.flatMap(flatten)].join('\n');
const rankings=Array.from({length:10},(_,i)=>({id:'h'+i,statement:'Candidate '+i,score:i/10}));
const context={state:{run:null},runProgress:{partial:null},listValue:v=>Array.isArray(v)?v:[],el:(...a)=>new Element(...a),scoreText:v=>typeof v==='number'?v.toFixed(3):'Unavailable'};
vm.createContext(context);vm.runInContext(source.slice(start,end),context);
context.state.run={rankings,selected:[...rankings],candidate_handoff:{mode:'all_ranked_candidates',ranked_count:10,forwarded_count:10,forwarded_ids:rankings.map(c=>c.id)}};
let result=context.renderMainJevScores(),rows=result.children.filter(n=>n.className==='main-jev-result');
assert.equal(rows.length,10);assert(flatten(rows[0]).includes('Candidate 9'));assert(flatten(rows[9]).includes('0.000'));assert(flatten(result).includes('10 ranked / 10 forwarded'));assert.equal(flatten(result).match(/\nForwarded\n/g).length,10);
context.state.run={rankings,selected:[rankings[9],rankings[8]]};result=context.renderMainJevScores();assert.equal(result.children.filter(n=>n.className==='main-jev-result').length,10);assert(flatten(result).includes('10 ranked / 2 selected in this saved record'));assert(!flatten(result).includes('Every ranked candidate is forwarded'));assert.equal(flatten(result).match(/Retained in ranking only/g).length,8);
context.runProgress.partial=context.state.run;context.state.run=null;result=context.renderMainJevScores();assert(flatten(result).includes('INCOMPLETE ATTEMPT'));assert.equal(context.state.run,null);
'''
        result = subprocess.run([shutil.which("node"), "-e", script], cwd=root,
                                capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
