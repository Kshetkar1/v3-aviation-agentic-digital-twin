/* Local credential settings. Only public metadata is retained in UI state. */
"use strict";
(() => {
  const S = { metadata: null, busy: false, loaded: false, active: false, revision: 0, modelOptions: null, pricing: null };
  const revealTimers = new Map();
  const ids = ["openai", "anthropic", "jev"];
  const roles = ["astra", "fable", "jev"];
  const $s = id => document.getElementById(id);
  const make = (tag, cls, value) => { const item = document.createElement(tag); if (cls) item.className = cls; if (value != null) item.textContent = value; return item; };
  function hideSavedKey(id) { const revealed=$s(`settings-saved-key-${id}`), button=$s(`settings-reveal-${id}`);if(revealed){revealed.value="";revealed.hidden=true;}if(button){button.setAttribute("aria-expanded","false");button.setAttribute("aria-label",`Show saved ${id} key`);button.textContent="◉  Show saved key";}if(revealTimers.has(id)){clearTimeout(revealTimers.get(id));revealTimers.delete(id);} }
  function clearKeys() { S.revision++; ids.forEach(id => { const input = $s(`settings-key-${id}`); if (input) input.value = ""; hideSavedKey(id); const notice = $s(`settings-key-notice-${id}`); if (notice) notice.textContent = ""; }); }
  function setError(message = "") { $s("settings-error").hidden = !message; $s("settings-error").textContent = message; }
  function sourceLabel(source) {
    if (typeof source !== "string") return "Source not recorded";
    if (source.startsWith("environment:")) return "Environment override · change it outside this page";
    return { v3_keychain: "V3 local Keychain", shared_keychain: "Shared project Keychain", missing: "No key configured", local_settings: "Saved local settings", project_default: "Project default" }[source] || "Configured source";
  }
  function writable(item) { return S.metadata?.storage?.editable !== false && item?.writable !== false; }
  function setBusy(value) {
    S.busy = value;
    $s("settings-save").disabled = value || !S.loaded || S.metadata?.storage?.editable === false;
    $s("settings-refresh").disabled = value;
    $s("settings-refresh-models").disabled = value;
    for (const id of ids) { const input = $s(`settings-key-${id}`); if (input) input.disabled = value || !writable(S.metadata?.providers?.find(p => p.id === id)); }
    for (const id of ids) for(const action of ["reveal","copy"]){const button=$s(`settings-${action}-${id}`);if(button)button.disabled=value || !S.metadata?.providers?.find(p=>p.id===id)?.configured;}
    for (const role of roles) { const input = $s(`settings-model-${role}`); if (input) input.disabled = value || role === "jev" || !writable(S.metadata?.models?.[role]); }
  }
  function render(metadata) {
    clearKeys(); S.metadata = metadata; S.loaded = true;
    $s("settings-storage").textContent = `Key storage: ${metadata.storage?.key_storage || "local credential store"}. ${metadata.storage?.editable === false ? "This environment is read only." : "Blank key fields keep their existing values."}`;
    const providerHost = $s("settings-providers"); providerHost.replaceChildren();
    for (const id of ids) {
      const provider = metadata.providers?.find(p => p.id === id) || { id, configured: false, writable: false };
      const card = make("section", "settings-provider"), heading = make("div", "settings-provider-heading");
      heading.append(make("h3", "", provider.label || ({ openai: "OpenAI", anthropic: "Anthropic", jev: "Jev" })[id]), make("span", `settings-key-status ${provider.configured ? "configured" : "missing"}`, provider.configured ? "Configured" : "Missing"));
      const label = make("label", "field-label", "Replacement API key"), input = make("input", "case-input"); input.id = `settings-key-${id}`; label.htmlFor = input.id;
      input.type = "password"; input.autocomplete = "new-password"; input.spellcheck = false; input.autocapitalize = "none"; input.value = ""; input.placeholder = writable(provider) ? "Leave empty to keep current key" : "Managed outside this page"; input.disabled = !writable(provider);
      card.append(heading, make("p", "field-help", sourceLabel(provider.source)));
      const controls=make("div","settings-secret-actions"), show=make("button","secondary-button","◉  Show saved key"),copy=make("button","secondary-button","▣  Copy saved key"),revealed=make("input","case-input settings-revealed-key"),notice=make("p","field-help");
      show.type=copy.type="button";show.id=`settings-reveal-${id}`;copy.id=`settings-copy-${id}`;show.setAttribute("aria-expanded","false");show.setAttribute("aria-label",`Show saved ${id} key`);copy.setAttribute("aria-label",`Copy saved ${id} key`);show.disabled=copy.disabled=!provider.configured;
      revealed.id=`settings-saved-key-${id}`;revealed.type="text";revealed.readOnly=true;revealed.autocomplete="off";revealed.spellcheck=false;revealed.hidden=true;revealed.setAttribute("aria-label",`Temporarily revealed saved ${id} key`);notice.id=`settings-key-notice-${id}`;notice.setAttribute("role","status");
      show.addEventListener("click",()=>useSavedKey(id,"reveal"));copy.addEventListener("click",()=>useSavedKey(id,"copy"));controls.append(show,copy);card.append(controls,revealed,notice,label,input);
      if (!writable(provider)) card.append(make("p", "field-help", "This connection is read only here. Its existing source remains in use."));
      providerHost.append(card);
    }
    const modelHost = $s("settings-models"); modelHost.replaceChildren();
    for (const role of roles) {
      const model = metadata.models?.[role] || {}, card = make("section", "settings-model"), label = make("label", "field-label", `${role[0].toUpperCase() + role.slice(1)} model ID`), input = make("select", "case-select");
      input.id = `settings-model-${role}`; label.htmlFor = input.id; populateModelOptions(input, role, typeof model.model_id === "string" ? model.model_id : ""); window.HelpUI?.describe(input,role==="jev"?"Jev uses the pinned model shown here.":"Choose a model name available through this provider. Provider-listed means the name was reported, not that this workflow has tested it."); input.disabled = role === "jev" || !writable(model);
      card.append(label, input, make("p", "field-help", `${model.provider || "Provider not recorded"} · ${role === "jev" ? "Pinned model; read only" : sourceLabel(model.source)}`));
      if (role !== "jev" && !writable(model)) card.append(make("p", "field-help", "This model is managed outside this page."));
      modelHost.append(card);
    }
    setBusy(S.busy);
  }
  function populateModelOptions(select, role, selected) {
    const info=S.modelOptions?.models?.[role], options=Array.isArray(info?.options)?[...info.options]:[];
    const configured=S.metadata?.models?.[role]?.model_id;
    for(const id of [selected,configured])if(id&&!options.some(option=>option.id===id))options.unshift({id,label:id,availability:"configured_unverified"});
    select.replaceChildren();
    for(const option of options){const item=make("option","",`${option.label||option.id}${option.availability==="provider_listed"?" · provider listed (not tested)":role==="jev"?" · pinned":" · configured, unverified"}`);item.value=option.id;select.append(item);}
    select.value=selected || configured || options[0]?.id || "";
  }
  async function loadModelOptions(refresh=false) {
    const button=$s("settings-refresh-models");button.disabled=true;
    $s("settings-model-options-status").textContent=refresh?"Fetching provider model metadata…":"Reading cached model options…";
    try{const response=await fetch("/api/settings/models",{method:refresh?"POST":"GET",...(refresh?{headers:{"Content-Type":"application/json"},body:"{}"}:{}),cache:"no-store"});if(!response.ok)throw new Error();S.modelOptions=await response.json();for(const role of roles){const select=$s(`settings-model-${role}`);if(select)populateModelOptions(select,role,select.value);}const warnings=Array.isArray(S.modelOptions.warnings)?S.modelOptions.warnings:[];$s("settings-model-options-status").textContent=(refresh?"Provider metadata refreshed. ":"Cached choices loaded. ")+"A listed model is not a guarantee of inference compatibility."+(warnings.length?" "+warnings.join(" "):"");}
    catch(_){$s("settings-model-options-status").textContent="Model list unavailable. Current configured choices remain available and unverified.";}
    finally{button.disabled=S.busy;}
  }
  async function useSavedKey(id, action) {
    if(S.busy || !S.active)return;
    const revealed=$s(`settings-saved-key-${id}`),button=$s(`settings-${action}-${id}`),notice=$s(`settings-key-notice-${id}`);
    if(action==="reveal" && revealed.value){hideSavedKey(id);notice.textContent="Saved key hidden.";return;}
    const revision=S.revision;button.disabled=true;notice.textContent=action==="copy"?"Copying saved key…":"Reading saved key…";
    let key="";
    try {
      const response=await fetch("/api/settings/key",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({provider:id,action}),cache:"no-store"});
      if(!response.ok)throw new Error();let payload=await response.json();key=typeof payload.key==="string"?payload.key:"";payload=null;if(!key)throw new Error();
      if(!S.active || S.revision!==revision || $s(`settings-saved-key-${id}`)!==revealed)return;
      if(action==="copy"){if(!navigator.clipboard?.writeText)throw new Error();await navigator.clipboard.writeText(key);if(S.active && S.revision===revision)notice.textContent="Saved key copied to your clipboard.";}
      else{revealed.value=key;revealed.hidden=false;button.textContent="◉  Hide saved key";button.setAttribute("aria-expanded","true");button.setAttribute("aria-label",`Hide saved ${id} key`);notice.textContent="Visible for 30 seconds. Keep your screen private.";if(revealTimers.has(id))clearTimeout(revealTimers.get(id));revealTimers.set(id,setTimeout(()=>{hideSavedKey(id);if(S.active && S.revision===revision)notice.textContent="Saved key hidden.";},30000));}
    }catch(_){if(S.active && S.revision===revision)notice.textContent=action==="copy"?"The saved key could not be copied. Check clipboard permission and try again.":"The saved key could not be shown. Refresh status and try again.";}
    finally{key="";if($s(`settings-${action}-${id}`)===button)button.disabled=S.busy || !S.metadata?.providers?.find(p=>p.id===id)?.configured;}
  }
  async function readSettings() {
    if (S.busy) return; setBusy(true); setError(); $s("settings-status").textContent = "Reading public connection status…";
    try { const response = await fetch("/api/settings", { cache: "no-store" }); if (!response.ok) throw new Error(); const metadata = await response.json(); render(metadata); await loadModelOptions(); $s("settings-status").textContent = "Status loaded. Stored API key values are not shown."; }
    catch (_) { setError("Settings could not be read. Check that the local server is running, then refresh status."); $s("settings-status").textContent = "Connection status is unavailable."; }
    finally { setBusy(false); }
  }
  async function saveSettings(event) {
    event.preventDefault(); if (S.busy || !S.loaded) { clearKeys(); return; }
    let payload = { keys: {}, models: {} };
    for (const id of ids) { const input = $s(`settings-key-${id}`); if (input && !input.disabled && input.value.trim()) payload.keys[id] = input.value.trim(); }
    for (const role of ["astra", "fable"]) { const input = $s(`settings-model-${role}`), value = input?.value.trim(); if (input && !input.disabled && value && value !== S.metadata.models?.[role]?.model_id) payload.models[role] = value; }
    clearKeys(); setError();
    if (!Object.keys(payload.keys).length && !Object.keys(payload.models).length) { payload = null; $s("settings-status").textContent = "No replacement keys or model changes entered. Existing settings were kept."; return; }
    setBusy(true); $s("settings-status").textContent = "Saving local settings…";
    try {
      const response = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload), cache: "no-store" }); payload = null;
      if (!response.ok) throw new Error();
      const metadata = await response.json(); render(metadata);
      $s("settings-status").textContent = "Saved locally. Replacement key fields were cleared. No connection test or paid model call was made.";
      try { await window.refreshProviderConfiguration?.(); } catch (_) { setError("Settings were saved. Workspace connection status could not refresh; reload the page before a live run."); }
    } catch (_) { setError("Settings could not be fully saved. Key fields were cleared. Some changes may have been saved; refresh status before trying again."); $s("settings-status").textContent = "No connection test was made."; }
    finally { payload = null; clearKeys(); setBusy(false); }
  }
  function usd(value) {
    if(typeof value!=="string" && typeof value!=="number")return "unavailable";
    const raw=String(value);if(!/^\d+(?:\.\d+)?$/.test(raw))return "unavailable";
    const [whole,fraction=""]=raw.split(".");return `$${whole}.${fraction.padEnd(6,"0")}`;
  }
  function costLabel(summary) {
    if(!summary)return "Cost unavailable · usage or pricing not recorded";
    if(summary.status==="complete" && summary.estimated_cost_usd!=null)return `Estimated cost: ${usd(summary.estimated_cost_usd)} USD`;
    if(summary.status==="partial")return `Known subtotal: ${usd(summary.known_subtotal_usd)} USD · total unavailable`;
    return "Cost unavailable · no complete priced usage record";
  }
  function renderCost(target, summary) {
    target.replaceChildren(make("p","settings-cost-total",costLabel(summary)),make("p","field-help","Estimate from recorded usage and the saved rate catalog. The provider invoice may differ."));
    if(summary?.zero_reason)target.append(make("p","field-help",summary.zero_reason));
    const reasons=Array.isArray(summary?.missing_reasons)?summary.missing_reasons:[];for(const reason of reasons)target.append(make("p","field-help",typeof reason==="string"?reason:JSON.stringify(reason)));
    if(summary){const detail=make("details","research-details");detail.append(make("summary","","Usage, price sources, and cost breakdown"));for(const item of summary.items || []){const card=make("section","settings-cost-item");card.append(make("h4","",`${item.stage || "Recorded call"} · ${item.provider || "provider unavailable"} / ${item.model_id || "model unavailable"}`),make("p","",costLabel(item)));for(const component of item.components || [])card.append(make("p","field-help",`${component.name}: ${component.tokens ?? "unknown"} tokens × ${component.rate_per_million ?? "unknown"} USD per million = ${usd(component.cost_usd)} USD`));for(const reason of item.missing_reasons || [])card.append(make("p","field-help",typeof reason==="string"?reason:JSON.stringify(reason)));detail.append(card);}const raw=make("pre","",JSON.stringify(summary,null,2));detail.append(raw);target.append(detail);}
  }
  window.CostUI={usd,label:costLabel,render:renderCost};
  let priceRows=[],priceBusy=false,pricesLoaded=false,runsLoaded=false;
  const rateNames={input:"Input",output:"Output",cached_input:"Cached input / cache read",cache_write_5m:"Cache write · 5 minutes",cache_write_1h:"Cache write · 1 hour",cache_write_30m:"Cache write · 30 minutes",cache_write_12h:"Cache write · 12 hours"};
  function field(parent,labelText,value,type="text") {const label=make("label","settings-price-field"),input=make("input","case-input");label.append(make("span","field-label",labelText),input);input.type=type;input.value=value??"";input.autocomplete="off";if(type==="number"){input.step="any";input.min="0";}parent.append(label);if(/cached input/i.test(labelText))window.HelpUI?.describe(input,"Cached input means tokens reused from an existing provider cache. Its price can differ from new input and cache creation.");else if(/cache write/i.test(labelText))window.HelpUI?.describe(input,"Cache-write prices apply when creating a cache for this duration. They are separate from the cached-read price; leave unknown rates empty.");else if(/USD \/ 1M/.test(labelText))window.HelpUI?.describe(input,"Price in US dollars per one million tokens. An empty field is unknown; enter zero only when the source explicitly states it is free.");return input;}
  function appendPriceRow(original={}) {
    const card=make("section","settings-price-row"),heading=make("div","settings-provider-heading"),remove=make("button","text-button","Remove model price");remove.type="button";heading.append(make("h3","","Model pricing"),remove);card.append(heading);
    const identity=make("div","settings-price-grid"),providerLabel=make("label","settings-price-field"),provider=make("select","case-select");providerLabel.append(make("span","field-label","Provider"),provider);for(const id of ids){const option=make("option","",id);option.value=id;provider.append(option);}provider.value=original.provider||"openai";identity.append(providerLabel);const model=field(identity,"Exact model ID",original.model_id||"");card.append(identity);
    const inputs=make("div","settings-price-grid"),rateInputs={};for(const key of ["input","output","cached_input"])rateInputs[key]=field(inputs,`${rateNames[key]} · USD / 1M`,original.rates?.[key]??"","number");card.append(inputs);
    const cache=make("details","research-details"),cacheInputs=make("div","settings-price-grid");cache.append(make("summary","","Cache-write prices, if applicable"));for(const key of ["cache_write_5m","cache_write_1h","cache_write_30m","cache_write_12h"])rateInputs[key]=field(cacheInputs,`${rateNames[key]} · USD / 1M`,original.rates?.[key]??"","number");cache.append(make("p","field-help","A cache-write price is separate from the cached-read price. Leave unknown prices empty."),cacheInputs);card.append(cache);
    for(const key of Object.keys(original.rates||{}))if(!rateInputs[key])rateInputs[key]=field(inputs,`${key} · USD / 1M`,original.rates[key],"number");
    const provenance=make("div","settings-price-grid"),source=field(provenance,"Price source / reference",original.source||""),date=field(provenance,"Price checked date",original.checked_at||"","date"),kindLabel=make("label","settings-price-field"),kind=make("select","case-select");kindLabel.append(make("span","field-label","Source type"),kind);for(const value of ["user_provided","official"]){const option=make("option","",value==="official"?"Official source":"User-provided price");option.value=value;kind.append(option);}kind.value=original.source_kind||"user_provided";provenance.append(kindLabel);card.append(provenance,make("p","field-help","Empty rate = unknown, not free. Editing an official price saves it as user-provided. Saving these prices replaces the local catalog and does not fetch or test models."));
    const row={original,card,provider,model,rateInputs,source,date,kind};priceRows.push(row);remove.addEventListener("click",()=>{if(priceBusy)return;priceRows=priceRows.filter(item=>item!==row);card.remove();});$s("settings-price-rows").append(card);
  }
  async function loadPrices() {
    if(priceBusy)return;priceBusy=true;$s("settings-pricing-status").textContent="Reading saved price catalog…";
    try{const response=await fetch("/api/settings/pricing",{cache:"no-store"});if(!response.ok)throw new Error();S.pricing=await response.json();priceRows=[];$s("settings-price-rows").replaceChildren();for(const row of S.pricing.rates||[])appendPriceRow(row);pricesLoaded=true;$s("settings-pricing-status").textContent=priceRows.length?"Saved catalog loaded. Prices remain estimates; check their source and date.":"No prices recorded. Add sourced prices to estimate costs; missing prices remain unknown.";}
    catch(_){$s("settings-pricing-status").textContent="Saved prices could not be read. No prices have been assumed.";}finally{priceBusy=false;}
  }
  async function savePrices(event) {
    event.preventDefault();if(priceBusy)return;
    try{const rates=priceRows.map(row=>{const entered={};for(const [name,input] of Object.entries(row.rateInputs)){const value=input.value.trim();if(value){if(!/^\d+(?:\.\d+)?$/.test(value))throw new Error("validation");entered[name]=value;}}if(!row.model.value.trim())throw new Error("validation");const candidate={...row.original,provider:row.provider.value,model_id:row.model.value.trim(),currency:"USD",billing_tier:row.original.billing_tier||"standard",source_kind:row.kind.value,source:row.source.value.trim(),checked_at:row.date.value,rates:entered};const sameRates=JSON.stringify(Object.entries(entered).sort())===JSON.stringify(Object.entries(row.original.rates||{}).sort());if(candidate.source_kind==="official"&&(!sameRates||candidate.provider!==row.original.provider||candidate.model_id!==row.original.model_id||candidate.source!==row.original.source||candidate.checked_at!==row.original.checked_at))candidate.source_kind="user_provided";return candidate;});priceBusy=true;$s("settings-save-pricing").disabled=true;const response=await fetch("/api/settings/pricing",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({version:1,rates}),cache:"no-store"});if(!response.ok)throw new Error("save");S.pricing=await response.json();$s("settings-pricing-status").textContent="Price catalog saved. Use Calculate only to update a saved-run estimate.";}
    catch(error){$s("settings-pricing-status").textContent=error.message==="validation"?"Enter exact model IDs and nonnegative decimal prices. Empty rates remain unknown.":"Price catalog could not be saved. Check the source, date, model, and rates, then try again.";}finally{priceBusy=false;$s("settings-save-pricing").disabled=false;}
  }
  async function loadCostRuns() {
    try{const response=await fetch("/api/history",{cache:"no-store"});if(!response.ok)throw new Error();const history=await response.json(),select=$s("settings-cost-run"),old=select.value;select.replaceChildren();const blank=make("option","","Choose a saved run");blank.value="";select.append(blank);for(const run of history.runs||[]){const option=make("option","",`${run.narrative_preview||run.run_id} · ${run.created_at||"date unavailable"}`);option.value=run.run_id;select.append(option);}select.value=old;runsLoaded=true;$s("settings-calculate-cost").disabled=!select.value;}
    catch(_){$s("settings-cost-result").textContent="Saved runs could not be listed. Open History to inspect available work.";}
  }
  async function calculateCost() {
    const id=$s("settings-cost-run").value;if(!id)return;const button=$s("settings-calculate-cost");button.disabled=true;$s("settings-cost-result").textContent="Calculating from saved usage…";
    try{const response=await fetch(`/api/runs/${encodeURIComponent(id)}/cost`,{cache:"no-store"});if(!response.ok)throw new Error();const result=await response.json();renderCost($s("settings-cost-result"),result.cost_summary||result);}
    catch(_){$s("settings-cost-result").textContent="Cost unavailable. The saved usage or price catalog could not be read. No run was repeated.";}finally{button.disabled=!$s("settings-cost-run").value;}
  }
  $s("settings-pricing-form").addEventListener("submit",savePrices);$s("settings-add-price").addEventListener("click",()=>{if(!priceBusy)appendPriceRow();});$s("settings-refresh-pricing").addEventListener("click",loadPrices);$s("settings-refresh-cost-runs").addEventListener("click",loadCostRuns);$s("settings-cost-run").addEventListener("change",()=>{$s("settings-calculate-cost").disabled=!$s("settings-cost-run").value;});$s("settings-calculate-cost").addEventListener("click",calculateCost);
  $s("settings-refresh-models").addEventListener("click",()=>loadModelOptions(true));
  $s("settings-form").addEventListener("submit", saveSettings);
  $s("settings-refresh").addEventListener("click", () => { clearKeys(); readSettings(); });
  window.SettingsUI = { onPage(page) { S.active=page === "settings"; if (page === "settings") { if (!S.loaded && !S.busy) readSettings(); if(!pricesLoaded)loadPrices(); if(!runsLoaded)loadCostRuns(); } else clearKeys(); } };
  if (window.location.hash === "#settings") { S.active=true; $s("workspace-page").hidden = true; $s("settings-page").hidden = false; readSettings();loadPrices();loadCostRuns(); }
})();
