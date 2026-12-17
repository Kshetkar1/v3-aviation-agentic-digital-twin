"use strict";
(() => {
  const $=id=>document.getElementById(id);if(!$("execution-budget-form"))return;
  let busy=false,loaded=false,touched=false;
  function controls(){for(const id of ["budget-usd","budget-calls","budget-seconds","budget-save","budget-refresh"])$(id).disabled=busy;}
  function message(text){$("execution-budget-status").textContent=text;}
  async function request(method,body){const response=await fetch("/api/execution-budget",{method,headers:{"Content-Type":"application/json"},...(body?{body:JSON.stringify(body)}:{})});const data=await response.json();if(!response.ok||data.error)throw Error(data.error||"Execution budget is unavailable.");return data;}
  function show(data){
    loaded=true;const detail=$("execution-budget-details");detail.replaceChildren();
    if(data.configured===false){message(data.reason||"No execution budget is configured. Paid model calls remain blocked.");$("research-budget-status").textContent="No saved execution budget. Set one in Settings before paid calls.";return;}
    if(!touched){$("budget-usd").value=data.max_usd??"";$("budget-calls").value=data.max_calls??"";$("budget-seconds").value=data.max_seconds??"";}
    message("Saved execution budget loaded. These limits do not prove model or data readiness.");
    const p=document.createElement("p");p.className="field-help";
    const a=data.accounting,amount=v=>typeof v==="string"&&/^\d+(?:\.\d+)?$/.test(v);
    if(a&&[a.committed_usd,a.remaining_usd,a.settled_usage_estimate_usd,a.unsettled_reserved_usd].every(amount)){
      p.textContent=`Tracked against the USD ${data.max_usd} cap: USD ${a.committed_usd}. Available within this local cap: USD ${a.remaining_usd}. This includes USD ${a.settled_usage_estimate_usd} from recorded usage and USD ${a.unsettled_reserved_usd} held for unsettled calls. Usage estimates are not a provider invoice or account balance.`;
      detail.append(p);
      const history=document.createElement("p");history.className="field-help";history.textContent=`Original reservation history retained: USD ${data.reserved_usd}; ${data.reserved_calls} of ${data.max_calls} call slots used. ${a.settled_calls??"Unknown"} calls reconciled; ${a.held_calls??"unknown"} still held. Original reservations are not added again to reconciled usage.`;detail.append(history);
      $("research-budget-status").textContent=`Local budget: USD ${a.remaining_usd} available within the USD ${data.max_usd} cap. Recorded usage and unsettled holds are shown in Settings; provider balance is not verified.`;
    }else{
      p.textContent=`Conservative reservation history: USD ${data.reserved_usd??"not recorded"} of ${data.max_usd??"not recorded"}; ${data.reserved_calls??"not recorded"} of ${data.max_calls??"not recorded"} call slots used. Usage reconciliation is unavailable; this is not an actual billing total.`;detail.append(p);
      $("research-budget-status").textContent=`Execution budget: USD ${data.max_usd??"not recorded"} allowance and ${data.max_calls??"not recorded"} calls. Reconciled available funds are not verified.`;
    }
  }
  async function refresh(){if(busy)return;busy=true;controls();try{show(await request("GET"));}catch(e){message(e.message);$("research-budget-status").textContent="Execution budget could not be checked. Paid run readiness is unknown.";}finally{busy=false;controls();}}
  $("execution-budget-form").addEventListener("submit",async event=>{event.preventDefault();if(busy)return;const dollars=$("budget-usd").value.trim(),calls=Number($("budget-calls").value),seconds=Number($("budget-seconds").value);
    if(!/^\d+(?:\.\d+)?$/.test(dollars)||!Number.isFinite(Number(dollars))||Number(dollars)<=0||!Number.isSafeInteger(calls)||calls<1||!Number.isSafeInteger(seconds)||seconds<1){message("Enter a positive dollar cap, whole call limit, and whole second limit.");return;}
    busy=true;controls();try{show(await request("POST",{max_usd:dollars,max_calls:calls,max_seconds:seconds}));message("Execution budget saved. No model call was made and existing reservations were retained.");window.StudyLearningUI?.refreshReadiness?.();}
    catch(e){message(`Budget save could not be confirmed: ${e.message} Refresh the saved budget before retrying.`);}finally{busy=false;controls();}
  });
  for(const id of ["budget-usd","budget-calls","budget-seconds"])$(id).addEventListener("input",()=>touched=true);
  $("budget-refresh").addEventListener("click",()=>{touched=false;refresh();});$("research-open-budget").addEventListener("click",()=>{window.navigatePage?.("settings");$("execution-budget").open=true;refresh();});
  window.ExecutionBudgetUI={onPage(page){if(["research","settings"].includes(page)&&!loaded)refresh();},refresh};
  if(["#research","#settings"].includes(window.location.hash))refresh();
})();
