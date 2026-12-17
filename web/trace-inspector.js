/* Read-only architecture views. Status and contents come from saved or live receipts. */
"use strict";
(() => {
  const instances = new Map();
  const roles = ["mechanical","electrical","avionics","weather","aerodynamics","structures","operations","airports_atc","maintenance","general"];
  const human = value => String(value || "").replaceAll("_", " ");
  const array = value => Array.isArray(value) ? value : [];
  const element = (tag, cls, text) => { const el = document.createElement(tag); if (cls) el.className = cls; if (text != null) el.textContent = String(text); return el; };
  const clean = value => {
    if (Array.isArray(value)) return value.map(clean);
    if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).filter(([key]) => !/^(api_key|authorization|secret|access_token|chain_of_thought|internal_reasoning|private_reasoning|reference_answer|evaluator_reference)$/i.test(key)).map(([key,v])=>[key,clean(v)]));
    return value;
  };
  const shown = value => typeof value === "string" ? value : JSON.stringify(clean(value), null, 2);
  const statusOf = status => ({running:"active",started:"active",stopping:"active",completed:"finished",computed:"finished",accepted:"finished",loaded:"finished",saved:"finished",failed:"failed",error:"failed",rejected:"failed",unavailable:"unavailable",skipped:"not_selected",cancelled:"stopped",interrupted:"stopped"}[status] || "waiting");
  const specs = [
    ["report","Assigned report","Load a complete assigned historical report."], ["learn","Specialists learn","Update the relevant specialists from the report."], ["notebook","Saved notebooks","Keep source-backed lessons and unchanged states."], ["parameters","Jev and table updates","Inspect separately elicited parameters and supported table changes."], ["checkpoint","Checkpoint","Save a restartable learning position."],
    ["input","Current observations","Use only the observations admitted for this question."], ["fable","Fable routes","Retain Fable’s specialist choices."], ["astra","Astra routes","Retain Astra’s specialist choices."], ["source_plan","Source planning","Inspect recorded research planning requests and responses."], ["source_screen","Screened references","Inspect allowed, blocked and withheld source receipts."], ["specialists","Specialist findings","Inspect all selected perspectives and General."],
    ["synthesis","Astra synthesis","Combine findings without counting repeated evidence twice."], ["jev","Jev candidates","Keep every candidate estimate; ranking is not verification."], ["encode","Astra encodes","Map reported observations to defined states."], ["bayes","Bayesian calculation","Calculate from explicit tables and unique evidence."], ["english","Astra explains","Explain the saved result without changing its numbers."], ["review","Fable reviews","Check the answer against the task, evidence and uncertainty."], ["save","Saved prediction","Preserve the result before reference evaluation."], ["compare","Paired comparison","Compare locked predictions against separate references."]
  ];
  function normalize(data = {}) {
    const run = data.run || {}, progress = data.progress || {}, events = [...array(run.events), ...array(data.events)];
    const stages = array(progress.stages);
    const nodes = Object.fromEntries(specs.map(([id,label,purpose]) => [id,{id,label,purpose,status:"waiting",input:null,output:null,sources:[],reason:null}]));
    const eventFor = predicate => [...events].reverse().find(predicate);
    const assign = (id,event) => {
      if (!event) return;
      nodes[id] = {...nodes[id],status:statusOf(event.status),input:event.input ?? event.request ?? null,
        output:event.output?.result ?? event.output ?? null,sources:event.sources ?? event.source_receipts ?? [],
        reason:event.rationale ?? event.reason ?? event.output?.reason ?? event.output?.error ?? null,receipt:event.id || event.event_id || null};
    };
    const mapping = {historical_report:"report",historical_learning:"learn",learning_report:"report",learning_notes:"learn",knowledge_saved:"notebook",learning_checkpoint:"checkpoint",parameter_estimation:"parameters",table_update:"parameters",synthesize:"synthesis",score:"jev",encode:"encode",bayesian:"bayes",decode:"english",decode_revision:"english",final_review:"review",final_review_recheck:"review",prediction_lock:"save",evaluate:"compare"};
    for (const [stage,id] of Object.entries(mapping)) { assign(id,eventFor(e=>e.stage===stage)); const item=[...stages].reverse().find(e=>e.stage===stage); if (item && !eventFor(e=>e.stage===stage)) nodes[id].status=statusOf(item.status); }
    for(const [stage,id]of [["source_research_plan","source_plan"],["source_research","source_screen"]]){const receipts=events.filter(e=>e.stage===stage);assign(id,receipts.at(-1));if(receipts.length){nodes[id].output=receipts;nodes[id].sources=receipts.flatMap(e=>array(e.output?.receipts));}else{const live=[...stages].reverse().find(e=>e.stage===stage);if(live)nodes[id].status=statusOf(live.status);}}
    if(run.mode==="demo"&&run.status==="completed")for(const id of ["source_plan","source_screen"])if(nodes[id].status==="waiting"){nodes[id].status="unavailable";nodes[id].reason="This invented demonstration did not run source research. No research result is being claimed.";}
    const routing = array(run.routing?.decisions);
    ["fable","astra"].forEach((id,i) => {
      const event=eventFor(e=>e.stage==="coordinate" && new RegExp(id,"i").test(e.actor || "")); assign(id,event);
      if (routing[i]) nodes[id]={...nodes[id],status:"finished",output:routing[i]};
      const stage=[...stages].reverse().find(e=>e.stage==="coordinate" && new RegExp(id,"i").test(e.actor || ""));if(stage&&!event)nodes[id].status=statusOf(stage.status);
    });
    if (run.narrative) nodes.input={...nodes.input,status:"finished",input:run.task || run.task_contract || null,output:run.narrative,sources:run.input_provenance || []};
    const actual = {synthesis:run.synthesis,jev:run.rankings,encode:run.encoding,bayes:run.bayesian,english:run.final_explanation || run.after,review:run.final_review};
    for(const [id,output]of Object.entries(actual))if(output && (Array.isArray(output)?output.length:Object.keys(output).length)) {
      nodes[id].output=output;
      if(nodes[id].status==="waiting" && (id==="bayes" && output.status || run.status==="completed"))nodes[id].status=id==="bayes"?statusOf(output.status):"finished";
    }
    if (run.bayesian?.status === "unavailable") nodes.bayes.status="unavailable";
    const assessments=array(run.assessments),selected=new Set(array(run.routing?.selected_roles));
    nodes.specialists.output=assessments.length?assessments:null;
    for(const role of roles){
      const assessment=assessments.find(a=>a.role===role); const event=eventFor(e=>e.stage===`specialist:${role}`);
      const stage=[...stages].reverse().find(e=>e.stage===`specialist:${role}`);
      nodes[`role:${role}`]={id:`role:${role}`,label:role==="general"?"General":human(role),purpose:"Inspect this specialist’s original findings and sources.",
        status:event?statusOf(event.status):stage?statusOf(stage.status):assessment?"finished":run.routing?.selected_roles&&!selected.has(role)?"not_selected":"waiting",
        input:event?.input ?? null,output:assessment || event?.output?.result || event?.output || null,sources:assessment?.sources || [],reason:assessment?.limitations || null,
        historicalPacking:run.historical_context_packing?.[role] ?? event?.historical_context_packing ?? null,
        historicalUsage:run.historical_note_usage?.[role] ?? null};
    }
    if (roles.some(r=>nodes[`role:${r}`].status==="active"))nodes.specialists.status="active";
    else if (roles.some(r=>nodes[`role:${r}`].status==="failed"))nodes.specialists.status="failed";
    else if (selected.size && [...selected].every(r=>nodes[`role:${r}`]?.status==="finished"))nodes.specialists.status="finished";
    if (data.learning) {
      const p=data.learning.progress || progress,k=data.learning.knowledge;
      const learningActive=data.learning.execution?.active===true || ["running","stopping"].includes(p.status);
      nodes.report.output={current_report:p.current_report_id || null,completed_reports:p.completed_reports,total_reports:p.total_reports};
      nodes.report.sources=data.learning.plan?.reports || [];
      if(p.current_report_id&&learningActive)nodes.report.status="active";
      else if(Number(p.completed_reports)>0)nodes.report.status="finished";
      if(Number(p.completed_reports)>0){nodes.notebook={...nodes.notebook,status:"finished",output:k || {version_id:p.latest_version_id}};nodes.checkpoint={...nodes.checkpoint,status:"finished",output:{completed_reports:p.completed_reports,version:p.latest_version_id}};}
      if(p.current_role&&learningActive)nodes.learn={...nodes.learn,status:"active",output:{current_role:p.current_role}};
      else if(k?.role_states)nodes.learn.status="finished";
      if(k?.role_states)nodes.learn.output=k.role_states;
      if(["failed","cancelled","interrupted"].includes(p.status))nodes.learn.status=statusOf(p.status);
      if(p.status==="learning_complete") {nodes.report.status="finished";nodes.learn.status="finished";}
    }
    const parameters=data.parameter_update||run.parameter_update||run.parameter_snapshot;
    if(parameters)nodes.parameters={...nodes.parameters,status:statusOf(parameters.status),output:parameters};
    if(data.saved===true && run.run_id && run.status==="completed")nodes.save={...nodes.save,status:"finished",output:{run_id:run.run_id,status:run.status}};
    if(data.evaluation && data.predictions_locked===true)nodes.compare={...nodes.compare,status:statusOf(data.evaluation.status),output:data.evaluation};
    return {nodes,run,progress,graph:run.bayesian?.graph || run.inference?.graph || null};
  }
  function create(host,mode) {
    const view={host,mode,data:{},selected:mode==="study"?"report":"input",tab:"summary",tree:"diagnosis",zoom:{inline:100,expanded:100},follow:true,buttons:new Map(),model:null};
    host.classList.add("trace-architecture");
    const heading=element("div","trace-arch-heading");heading.append(element("h2","",mode==="study"?"Research architecture":"Inspect the complete analysis"));
    const follow=element("label","trace-follow"),check=element("input");check.type="checkbox";check.checked=true;follow.append(check,document.createTextNode(" Follow active step"));check.addEventListener("change",()=>view.follow=check.checked);heading.append(follow);
    view.status=element("p","trace-arch-status");host.append(heading,view.status);
    const legend=element("p","trace-legend","○ Waiting · ◉ Active · ✓ Finished · ! Failed · — Unavailable / not selected");host.append(legend);
    view.layout=element("div","trace-arch-layout");view.board=element("div","trace-arch-board");view.inspector=element("aside","trace-step-inspector");view.inspector.setAttribute("aria-label","Selected step details");view.layout.append(view.board,view.inspector);host.append(view.layout);
    const row=(ids,title)=>{if(title)view.board.append(element("h3","trace-lane-title",title));const r=element("div",`trace-arch-row trace-cols-${Math.min(ids.length,5)}`);for(const id of ids){const s=specs.find(v=>v[0]===id);const button=element("button","trace-step");button.type="button";button.dataset.node=id;button.append(element("strong","",s?.[1]||human(id.slice(5))),element("small","","Waiting"));button.addEventListener("click",()=>{view.selected=id;view.follow=false;check.checked=false;if(id==="bayes")view.tab="tree";inspect(view);});view.buttons.set(id,button);r.append(button);}view.board.append(r);return r;};
    if(mode==="study")row(["report","learn","notebook","parameters","checkpoint"],"Assigned historical learning");
    row(["input"],"Current case");row(["fable","astra"]);row(["source_plan","source_screen"]);row(["specialists"]);row(roles.map(r=>`role:${r}`));row(["synthesis","jev","encode"]);row(["bayes","english","review"]);row(mode==="study"?["save","compare"]:["save"]);
    view.align=()=>{const button=view.buttons.get(view.selected);if(!button||!view.host.isConnected)return;const row=button.parentElement;
      if(window.matchMedia?.("(max-width: 820px)").matches){if(row.nextElementSibling!==view.inspector)row.after(view.inspector);view.inspector.style.marginTop="0px";}
      else {if(view.inspector.parentElement!==view.layout)view.layout.append(view.inspector);view.inspector.style.marginTop=`${Math.max(0,button.getBoundingClientRect().top-view.board.getBoundingClientRect().top)}px`;}};
    window.addEventListener("resize",()=>{view.align();view.treeResize?.();});instances.set(host,view);return view;
  }
  function readable(target,value,depth=0) {
    if(value==null||depth>5)return false;
    if(typeof value!=="object"){target.append(element("p","trace-readable-text",String(value)));return true;}
    if(Array.isArray(value)){
      if(!value.length)return false;
      if(value.every(item=>typeof item==="string"||typeof item==="number")){const list=element("ul","trace-readable-list");for(const item of value)list.append(element("li","",String(item)));target.append(list);return true;}
      let found=false;for(const item of value){const article=element("article","trace-readable-item");if(readable(article,item,depth+1)){target.append(article);found=true;}}return found;
    }
    let found=false;const used=new Set();
    const line=(key,label,format=false)=>{if(value[key]===undefined||value[key]===null||typeof value[key]==="object")return;const p=element("p","trace-readable-field");p.append(element("strong","",label+": "),document.createTextNode(format?human(value[key]):String(value[key])));target.append(p);used.add(key);found=true;};
    for(const [key,label,format]of [["role","Specialist",true],["actor","Recorded actor"],["source_id","Source"],["model_id","Model"],["task_type","Question type",true],["question","Question"],["observation_cutoff","Evidence available through"],["forecast_event","Future event"],["forecast_horizon","Prediction horizon"],["narrative","Current observations"],["current_narrative","Current observations"],["statement","Candidate"],["text","Saved finding"],["answer","Saved answer"],["status","Recorded status",true],["decision","Source decision",true],["reason","Recorded reason"],["score","Jev estimate (not a Bayesian probability)"],["probability","Saved probability"],["posterior_probability","Saved joint probability"],["node","Model variable"],["node_id","Model variable"],["state","State"],["quote","Source quote"],["report_id","Historical source"],["note_count","Saved lessons"],["completed_reports","Reports completed"],["total_reports","Reports in plan"]])line(key,label,format);
    const blocks={observations:"Reported observations",hypotheses:"Possible explanations — not verified",missing_information:"Missing information",limitations:"Recorded limits",assumptions:"Recorded assumptions",candidates:"Synthesized candidates",rankings:"All candidate estimates",selected_roles:"Selected specialists",roles:"Specialist choices",evidence:"Evidence used",mapping:"Observation-to-model mapping",notes:"Saved lessons",receipts:"Source decisions",references:"Permitted references",sources:"Recorded sources",prior:"Before the evidence",posterior:"After the evidence",marginals:"Saved marginal probabilities",posteriors:"Saved posterior probabilities"};
    for(const [key,label]of Object.entries(blocks))if(value[key]!=null){const section=element("section","trace-readable-section");let content;if(["prior","posterior","marginals","posteriors","evidence"].includes(key)&&typeof value[key]==="object"&&!Array.isArray(value[key])){content=probabilityFields(section,value[key]);}else content=readable(section,value[key],depth+1);if(content){target.append(element("h5","",label),section);found=true;used.add(key);}}
    for(const key of ["context","result","data","task","input","output","provider","request","response","before","after"]){if(value[key]&&typeof value[key]==="object"){const section=element("section","trace-readable-section");if(readable(section,value[key],depth+1)){if(["before","after"].includes(key))target.append(element("h5","",human(key)));target.append(section);found=true;}}}
    return found;
  }
  function probabilityFields(target,value){let found=false;for(const [name,item]of Object.entries(value)){if(item!=null&&typeof item!=="object"){const p=element("p","trace-readable-field");p.append(element("strong","",human(name)+": "),document.createTextNode(String(item)));target.append(p);found=true;}else if(item&&typeof item==="object"&&!Array.isArray(item)){const group=element("div","trace-readable-section");if(probabilityFields(group,item)){target.append(element("h5","",human(name)),group);found=true;}}}return found;}
  function detailsBlock(target,label,value) {
    target.append(element("h4","",label));if(value===null||value===undefined||(Array.isArray(value)&&!value.length)){target.append(element("p","trace-empty","No saved record for this item."));return;}
    const safe=clean(value);if(!readable(target,safe))target.append(element("p","trace-empty","This record has additional structured details. Open the saved record to inspect them."));
    const raw=element("details","trace-saved-record");raw.append(element("summary","","Show saved record"),element("pre","trace-receipt",shown(safe)));target.append(raw);
  }
  function historicalNotesBlock(target, node) {
    const section=element("section","trace-readable-section");section.append(element("h4","","Historical notes for this specialist"));target.append(section);
    const packing=clean(node.historicalPacking),usage=clean(node.historicalUsage);
    const ids=value=>Array.isArray(value)&&value.every(id=>typeof id==="string")?[...new Set(value)]:null;
    const provided=ids(packing?.included_note_ids),omitted=ids(packing?.omitted_note_ids);
    if(provided===null||omitted===null){section.append(element("p","trace-empty","Historical-note delivery was not recorded for this saved step."));}
    else {
      section.append(element("p","",`Included in the recorded specialist request: ${provided.length} ${provided.length===1?"note":"notes"}.`));
      section.append(element("p","",`${packing.method==="whole_note_actual_wire_v1"?"Not sent due to capacity":"Not included"}: ${omitted.length} ${omitted.length===1?"note":"notes"}.`));
      if(!packing.request_body_sha256)section.append(element("p","trace-empty","Packing has no final request receipt; these counts do not confirm that a request was sent."));
      if(packing.full_notebook_preserved===true)section.append(element("p","trace-empty","The full notebook is preserved; omitted notes were not deleted."));
    }
    const used=ids(usage?.note_ids);
    if(usage?.status==="model_reported"&&used!==null&&provided!==null&&used.every(id=>provided.includes(id))){
      section.append(element("p","",`Model reported using: ${used.length} supplied ${used.length===1?"note ID":"note IDs"}.`));
      section.append(element("p","",`Supplied note IDs not named in that report: ${provided.length-used.length}. This does not show they were unused.`));
    }else if(usage?.status==="not_reported")section.append(element("p","trace-empty","The model did not report which notes it used. That does not mean it used none."));
    else section.append(element("p","trace-empty","No matching model-reported note usage is recorded."));
    section.append(element("p","trace-empty","Request contents and model self-reports do not reveal or verify internal reasoning."));
    if(packing||usage){const details=element("details","trace-saved-record");details.append(element("summary","","Historical note IDs and receipt"),element("pre","trace-receipt",shown({packing,usage})));section.append(details);}
  }
  function eligibilityBlock(target,receipt) {
    const section=element("section","trace-readable-section");section.append(element("h4","","How this clue was used"));target.append(section);
    if(!receipt||typeof receipt!=="object"||Array.isArray(receipt)){section.append(element("p","trace-empty","Eligibility was not recorded for this saved output. Its original encoding is unchanged."));return;}
    const saved=clean(receipt),decisions=array(saved.decisions);
    if(!decisions.length){section.append(element("p","trace-empty","No per-observation eligibility decision was recorded."));return;}
    if(saved.stage_id!=null)section.append(element("p","trace-readable-field",`Evidence stage: ${saved.stage_id}`));
    for(const decision of decisions){
      if(!decision||typeof decision!=="object")continue;
      const item=element("article","trace-readable-item"),disposition=decision.disposition;
      item.append(element("h5","",decision.node==null?"Observation":human(decision.node)),element("p","trace-readable-field",`Recorded: ${decision.state==null?"not recorded":decision.state}. Used in calculation: ${disposition==="included"?"yes":disposition==="excluded"?"no":"not recorded"}.`));
      const reason=decision.reason==="eligible_reviewed_span"?"Included under the reviewed evidence rule.":decision.reason==="excluded_by_reviewed_policy"?"Excluded under the reviewed evidence rule.":decision.reason==null?"No reason was recorded.":String(decision.reason);
      item.append(element("p","trace-readable-field",`Reason: ${reason}`));
      const source=element("details","trace-saved-record");source.append(element("summary","","Source and rule"));
      if(decision.source_quote!=null)source.append(element("blockquote","",decision.source_quote));
      for(const [key,label]of [["span_id","Source span"],["quote_start","Quote start"],["quote_end","Quote end"],["evidence_type","Evidence type"],["component_id","Component"]])if(decision[key]!=null)source.append(element("p","trace-readable-field",`${label}: ${decision[key]}`));
      for(const [key,label]of [["policy_sha256","Rule identity"],["model_contract_sha256","Model identity"],["sha256","Eligibility receipt"]])if(saved[key]!=null)source.append(element("p","study-identity",`${label}: ${saved[key]}`));
      item.append(source);section.append(item);
    }
  }
  function tree(view,target,expanded=false) {
    const switches=element("div","trace-tree-switch");for(const kind of ["diagnosis","prognosis"]){const b=element("button","",human(kind));b.type="button";b.setAttribute("aria-pressed",String(view.tree===kind));b.addEventListener("click",()=>{view.tree=kind;if(expanded){target.replaceChildren();tree(view,target,true);}else inspect(view);});switches.append(b);}target.append(switches);
    const graph=view.model.graph,nodes=array(graph?.nodes);
    const visible=nodes.filter(n=>view.tree==="diagnosis"?n.kind!=="outcome":true);
    if(!visible.length || view.tree==="prognosis"&&!nodes.some(n=>n.kind==="outcome")){target.append(element("p","trace-empty",`No saved ${view.tree} graph is available. No branches or probabilities have been invented.`));return;}
    if(!expanded)target.append(element("p","trace-empty","Arrows show Bayesian dependencies, not the chronological sequence of an accident. Only configured model alternatives are shown."));
    const scenario=graph.most_likely_scenario;
    const supported=scenario?.status==="computed"&&Number.isFinite(scenario.posterior_probability)&&scenario.posterior_probability>=0&&scenario.posterior_probability<=1&&nodes.every(n=>array(n.states).includes(scenario.states?.[n.id]));
    target.append(element("p","trace-joint",supported?`Most likely complete modeled scenario: ${scenario.posterior_probability.toPrecision(6)}${scenario.tie_count>1?` · one of ${scenario.tie_count} tied scenarios`:""}.` : "No supported joint scenario is recorded. Marginal maxima are not combined into a path."));
    if(!expanded){const open=element("button","secondary-button trace-tree-expand","Full-screen tree");open.type="button";open.setAttribute("aria-haspopup","dialog");open.addEventListener("click",()=>{
      const dialog=element("dialog","trace-tree-dialog"),title=element("h2","","Saved Bayesian tree"),close=element("button","secondary-button","Close expanded tree"),body=element("div","trace-tree-dialog-body");
      const resize=()=>body.treeFit?.();
      title.id=`${view.host.id}-expanded-tree-title`;dialog.setAttribute("aria-labelledby",title.id);close.type="button";close.addEventListener("click",()=>{if(dialog.close)dialog.close();else{dialog.remove();open.focus();}});dialog.addEventListener("close",()=>{window.removeEventListener?.("resize",resize);dialog.remove();open.focus();});const header=element("div","trace-tree-dialog-header");header.append(title,close);dialog.append(header,body);view.host.append(dialog);view.zoom.expanded=100;tree(view,body,true);if(dialog.showModal)dialog.showModal();else dialog.setAttribute("open","");body.treeFit?.();window.addEventListener("resize",resize);close.focus();
    });target.append(open);}
    const zoomKey=expanded?"expanded":"inline";view.zoom||={inline:100,expanded:100};
    const toolbar=element("div","trace-tree-zoom"),out=element("button","secondary-button","−"),zoomLabel=element("output","trace-tree-zoom-value"),inside=element("button","secondary-button","+"),fit=element("button","secondary-button","Fit tree");
    out.type=inside.type=fit.type="button";out.setAttribute("aria-label","Zoom out");inside.setAttribute("aria-label","Zoom in");fit.setAttribute("aria-label","Fit tree and reset zoom");zoomLabel.setAttribute("aria-label","Tree zoom percentage");zoomLabel.setAttribute("aria-live","polite");toolbar.setAttribute("role","group");toolbar.setAttribute("aria-label","Tree zoom controls");toolbar.append(out,zoomLabel,inside,fit);target.append(toolbar);
    const canvas=element("div","trace-tree-canvas");canvas.tabIndex=0;canvas.setAttribute("role","region");canvas.setAttribute("aria-label","Bayesian tree; use arrow keys to pan, plus or minus to zoom, zero to fit");
    target.append(element("p","trace-empty trace-tree-hint",expanded?"100% shows the full tree. Zoom to inspect; scroll sideways or vertically to pan. + / − zoom · 0 fit.":"100% fits the full tree. Zoom to inspect details; scroll or use arrow keys to pan. + / − zoom · 0 fit."));
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
    const levels=new Map(),ids=new Set(visible.map(n=>n.id));let unresolved=[...visible];
    for(let loop=0;loop<visible.length&&unresolved.length;loop++)unresolved=unresolved.filter(n=>{const parents=array(n.parents).filter(p=>ids.has(p));if(parents.some(p=>!levels.has(p)))return true;levels.set(n.id,parents.length?Math.max(...parents.map(p=>levels.get(p)))+1:0);return false;});
    const max=Math.max(0,...levels.values()),columns=Math.max(1,...Array.from({length:max+1},(_,level)=>visible.filter(n=>levels.get(n.id)===level).length)),width=Math.max(660,columns*260);
    const wrap=(value,limit)=>{const lines=[];let line="";for(const word of String(value).split(/\s+/)){if(word.length>limit){if(line){lines.push(line);line="";}for(let i=0;i<word.length;i+=limit)lines.push(word.slice(i,i+limit));}else if(!line)line=word;else if(line.length+word.length+1<=limit)line+=" "+word;else{lines.push(line);line=word;}}if(line)lines.push(line);return lines.length?lines:[""];};
    const positions=new Map();let y=20;
    for(let level=0;level<=max;level++){
      const group=visible.filter(n=>levels.get(n.id)===level),w=Math.min(240,width/group.length-24);let maxHeight=0;
      group.forEach((n,i)=>{const labels=wrap(n.label||n.id,Math.floor((w-22)/6)),states=array(n.states).map(state=>{const prob=n.posterior?.[state];return {state,lines:wrap(`${n.state_labels?.[state]||human(state)}: ${Number.isFinite(prob)?prob.toPrecision(5):"unavailable"}`,Math.floor((w-22)/6))};}),height=28+labels.length*15+states.reduce((sum,state)=>sum+state.lines.length*15+10,0);
        positions.set(n.id,{x:(i+.5)*width/group.length,y,w,height,labels,states});maxHeight=Math.max(maxHeight,height);});y+=maxHeight+46;
    }
    svg.setAttribute("viewBox",`0 0 ${width} ${y}`);svg.setAttribute("width",width);svg.setAttribute("height",y);svg.setAttribute("preserveAspectRatio","xMidYMin meet");svg.setAttribute("role","img");svg.setAttribute("aria-label",`${view.tree} Bayesian graph from saved model`);
    const layout=()=>{const availableWidth=canvas.clientWidth||target.clientWidth||width,availableHeight=canvas.clientHeight||(expanded?Math.max(200,(window.innerHeight||700)-230):420);const baseline=Math.min(1,Math.max(1,availableWidth-2)/width,Math.max(1,availableHeight-2)/y),scale=baseline*view.zoom[zoomKey]/100;svg.style.width=`${width*scale}px`;svg.style.height=`${y*scale}px`;svg.style.maxWidth="none";svg.style.minWidth="0";};
    const zoom=value=>{view.zoom[zoomKey]=Math.max(25,Math.min(300,value));const valueNow=view.zoom[zoomKey];layout();zoomLabel.textContent=`${valueNow}%`;out.disabled=valueNow===25;inside.disabled=valueNow===300;};
    out.addEventListener("click",()=>zoom(view.zoom[zoomKey]-25));inside.addEventListener("click",()=>zoom(view.zoom[zoomKey]+25));fit.addEventListener("click",()=>{zoom(100);canvas.scrollLeft=0;canvas.scrollTop=0;});
    canvas.addEventListener("keydown",event=>{if(["+","=","-","−","0"].includes(event.key)){event.preventDefault();if(event.key==="0"){zoom(100);canvas.scrollLeft=0;canvas.scrollTop=0;}else zoom(view.zoom[zoomKey]+(["+","="].includes(event.key)?25:-25));}});zoom(view.zoom[zoomKey]);
    const shape=(tag,attrs,text)=>{const e=document.createElementNS("http://www.w3.org/2000/svg",tag);for(const[k,v]of Object.entries(attrs))e.setAttribute(k,String(v));if(text!=null)e.textContent=text;svg.append(e);return e;};
    const lines=(textLines,x,y,cls)=>textLines.forEach((line,i)=>shape("text",{x,y:y+i*15,class:cls},line));
    for(const edge of array(graph.edges)){const a=positions.get(edge.source),b=positions.get(edge.target);if(a&&b)shape("path",{d:`M${a.x} ${a.y+a.height} V${b.y-18} H${b.x} V${b.y}`,class:"trace-tree-edge"});}
    for(const n of visible){const p=positions.get(n.id);if(!p)continue;shape("rect",{x:p.x-p.w/2,y:p.y,width:p.w,height:p.height,rx:12,class:"trace-tree-node"});lines(p.labels,p.x,p.y+20,"trace-tree-label");let sy=p.y+30+p.labels.length*15;
      p.states.forEach(item=>{lines(item.lines,p.x,sy,"trace-tree-state");if(supported&&scenario.states[n.id]===item.state)shape("ellipse",{cx:p.x,cy:sy+(item.lines.length-1)*7.5-4,rx:p.w/2+3,ry:item.lines.length*7.5+6,class:"trace-tree-chosen"});sy+=item.lines.length*15+10;});
      const hit=shape("rect",{x:p.x-p.w/2,y:p.y,width:p.w,height:p.height,rx:12,class:"trace-tree-hit",tabindex:0,role:"button","aria-label":`Inspect ${n.label||n.id}`});const open=()=>{const d=element("details","trace-node-detail");d.open=true;d.append(element("summary","",n.label||n.id));detailsBlock(d,"Saved states and conditional table",n);target.append(d);layout();};hit.addEventListener("click",open);hit.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();open();}});
    }
    canvas.append(svg);target.append(canvas);const identity=element("details","trace-tree-identity");identity.append(element("summary","","Model identity"));detailsBlock(identity,"Saved identity",{model_id:graph.model_id,parameters_source:graph.parameters_source});target.append(identity);target.treeFit=layout;if(!expanded)view.treeResize=layout;layout();
  }
  function inspect(view) {
    const n=view.model?.nodes[view.selected];if(!n)return;view.treeResize=null;const host=view.inspector;host.replaceChildren();
    for(const [id,b]of view.buttons)b.setAttribute("aria-pressed",String(id===view.selected));
    host.append(element("p","trace-inspector-eyebrow","STEP INSPECTOR"),element("h3","",n.label),element("p","trace-state-label",human(n.status)),element("p","",n.purpose));
    const tabs=element("div","trace-inspector-tabs");tabs.setAttribute("role","tablist");const names=["summary","inputs","findings","sources","why",...(view.selected==="bayes"?["tree"]:[])];if(!names.includes(view.tab))view.tab="summary";
    const prefix=view.host.id || `trace-${view.mode}`;
    for(const tab of names){const b=element("button","",human(tab));b.type="button";b.id=`${prefix}-tab-${tab}`;b.setAttribute("role","tab");b.setAttribute("aria-controls",`${prefix}-panel`);b.setAttribute("aria-selected",String(tab===view.tab));b.tabIndex=tab===view.tab?0:-1;b.addEventListener("click",()=>{view.tab=tab;inspect(view);});b.addEventListener("keydown",event=>{if(["ArrowLeft","ArrowRight"].includes(event.key)){event.preventDefault();view.tab=names[(names.indexOf(tab)+(event.key==="ArrowRight"?1:names.length-1))%names.length];inspect(view);host.querySelector('[aria-selected="true"]')?.focus();}});tabs.append(b);}host.append(tabs);const body=element("div","trace-inspector-body");body.id=`${prefix}-panel`;body.setAttribute("role","tabpanel");body.setAttribute("aria-labelledby",`${prefix}-tab-${view.tab}`);host.append(body);
    if(view.selected==="encode"&&["summary","findings"].includes(view.tab))eligibilityBlock(body,n.output?.eligibility);
    if(view.selected.startsWith("role:")&&n.status!=="not_selected"&&["summary","inputs","findings"].includes(view.tab))historicalNotesBlock(body,n);
    if(view.tab==="summary"){body.append(element("p","",n.status==="waiting"?"This step has no recorded output yet.":n.status==="not_selected"?"This specialist was not selected for this case.":`Recorded status: ${human(n.status)}.`));if(n.reason)detailsBlock(body,"Recorded explanation",n.reason);if(n.receipt)detailsBlock(body,"Receipt",n.receipt);}
    else if(view.tab==="inputs")detailsBlock(body,"Recorded inputs",n.input);
    else if(view.tab==="findings")detailsBlock(body,"Original saved output",n.output);
    else if(view.tab==="sources"){
      detailsBlock(body,"Source receipts",n.sources);
      if(n.output?.evidence||n.output?.observations)detailsBlock(body,"Quoted current observations",n.output.evidence||n.output.observations);
    }
    else if(view.tab==="why"){body.append(element("p","",n.purpose));if(n.reason)detailsBlock(body,"Recorded rationale and limitations",n.reason);else body.append(element("p","trace-empty","No additional reason was recorded for this step."));body.append(element("p","trace-empty","This view shows recorded explanations, not private internal reasoning."));}
    else tree(view,body);
    view.align();
  }
  function update(host,data,mode="case") {
    if(!host)return;const view=instances.get(host)||create(host,mode);view.data=data;view.model=normalize(data);
    for(const [id,button]of view.buttons){const n=view.model.nodes[id];button.dataset.state=n.status;button.lastElementChild.textContent=human(n.status);}
    const active=Object.values(view.model.nodes).find(n=>n.status==="active"&&view.buttons.has(n.id));if(active&&view.follow)view.selected=active.id;
    view.status.textContent=`${data.run?.mode==="demo"?"Invented demonstration · ":""}${data.run?.condition?human(data.run.condition)+" · ":""}${active?active.label+" is active":"Showing recorded status; no simulated playback"}`;
    inspect(view);return view;
  }
  window.TraceInspector={normalize,update,updateCase(run,progress,saved=false){return update(document.getElementById("workspace-trace-inspector"),{run,progress,saved},"case");},updateStudy(record){return update(document.getElementById("research-trace-inspector"),{learning:record,progress:record.progress,events:record.events,run:record.current_case_run||record.run,parameter_update:record.parameter_update,evaluation:record.evaluation,predictions_locked:record.predictions_locked},"study");}};
})();
