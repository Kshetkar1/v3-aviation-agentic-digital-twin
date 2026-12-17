/* Local accounting only: this panel never starts a provider request. */
"use strict";
(() => {
  const panel = document.getElementById("usage-tracker-panel");
  if (!panel) return;
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const title = el("h3", "Test usage and cost");
  const help = el("p", "Compare one test or several saved tests. Costs below are recorded estimates, not a provider invoice.", "field-help");
  const refresh = el("button", "Refresh usage", "secondary-button");
  refresh.type = "button";
  const status = el("p", "Open Settings to read local usage records.", "field-help");
  status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite");
  const label = el("label", "Saved runs to include (select several to combine)", "field-label");
  const select = el("select"); select.id = "usage-tracker-tests"; select.multiple = true;
  select.size = 5; select.className = "case-input";
  label.htmlFor = select.id;
  const all = el("button", "Use all recorded calls", "text-button"); all.type = "button";
  const summary = el("p", "", "field-help");
  const tables = el("div");
  const limits = el("p", "App API receipts are shown here. The separate Codex log below is not combined with these totals. Unlinked calls remain in the all-calls view. Tavily search credits are separate from model tokens and dollar estimates. Token totals do not identify which passages were reread.", "field-help");
  panel.append(title, help, refresh, status, label, select, all, summary, tables, limits);
  let report = null, busy = false;
  const number = value => {
    const parsed = typeof value === "number" || (typeof value === "string" && value.trim()) ? Number(value) : NaN;
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0;
  };
  const count = value => number(value).toLocaleString("en-US");
  const money = value => "$" + number(value).toFixed(4);
  const fields = ["call_count", "settled_calls", "held_calls", "input_tokens", "output_tokens", "total_tokens", "unknown_token_calls", "estimated_cost_usd", "unresolved_hold_usd", "search_credits", "search_credits_held"];
  function aggregate(calls) {
    const result = Object.fromEntries(fields.map(key => [key, 0]));
    for (const call of calls) for (const key of fields) result[key] += number(call[key]);
    return result;
  }
  function table(caption, calls, field) {
    const wrap = el("div", undefined, "research-table-scroll");
    const table = el("table", undefined, "research-table");
    table.append(el("caption", caption));
    const head = el("thead"), row = el("tr");
    for (const text of ["Name", "Calls", "Input tokens", "Output tokens", "Known estimated cost", "Unknown-token calls", "Unresolved hold"]){
      const th = el("th", text); th.scope = "col"; row.append(th);
    }
    head.append(row); table.append(head);
    const groups = new Map();
    for (const call of calls) {
      const key = typeof call[field] === "string" && call[field] ? call[field] : "Unspecified";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(call);
    }
    const body = el("tbody");
    for (const [key, records] of [...groups].sort((a,b) => aggregate(b[1]).estimated_cost_usd - aggregate(a[1]).estimated_cost_usd)) {
      const metrics = aggregate(records), row = el("tr");
      for (const text of [key, count(metrics.call_count), count(metrics.input_tokens), count(metrics.output_tokens), money(metrics.estimated_cost_usd), count(metrics.unknown_token_calls), money(metrics.unresolved_hold_usd)]) row.append(el("td", text));
      body.append(row);
    }
    table.append(body); wrap.append(table); return wrap;
  }
  function render() {
    if (!report) return;
    const selected = new Set([...select.options].filter(option => option.selected).map(option => option.value));
    const calls = report.calls.filter(call => selected.size === 0 || (call.run_ids || []).some(id => selected.has(id)));
    const total = selected.size ? aggregate(calls) : report.totals;
    const cache = calls.reduce((sum, call) => {
      sum.cached += number(call.tokens?.cached_input);
      sum.written += ["cache_write_30m", "cache_write_12h", "cache_write_5m", "cache_write_1h"].reduce((n, key) => n + number(call.tokens?.[key]), 0);
      return sum;
    }, {cached: 0, written: 0});
    summary.textContent = `${selected.size ? selected.size + " selected run(s)" : "All recorded calls"}: ${count(total.call_count)} calls · ${count(total.input_tokens)} input tokens · ${count(total.output_tokens)} output tokens · ${money(total.estimated_cost_usd)} known estimated subtotal. Unresolved holds: ${money(total.unresolved_hold_usd)} across ${count(total.held_calls)} calls; these are not confirmed charges. ${count(total.unknown_token_calls)} calls have unknown token usage. Tavily: ${count(total.search_credits)} recorded credits, ${count(total.search_credits_held)} held credits. Cache detail: ${count(cache.cached)} cached input tokens and ${count(cache.written)} cache-write tokens.`;
    tables.replaceChildren(table("Cost by model", calls, "model"), table("Cost by step", calls, "stage"));
    const details = el('details'), caption = el('summary', `Per-call details (${calls.length} recorded calls)`);
    const grid = el('table', undefined, 'research-table'), head = el('tr');
    ['Call','Model','Step','Input','Output','Known estimate','Held amount','Status'].forEach(x => head.append(el('th',x)));
    grid.append(head);
    calls.forEach((call,index) => {
      const row=el('tr');
      const values=[String(index+1),call.model,call.stage,
        call.tokens_known ? count(call.input_tokens) : 'Unknown',
        call.tokens_known ? count(call.output_tokens) : 'Unknown',
        call.estimated_cost_usd === null ? 'Unknown' : money(call.estimated_cost_usd),
        money(call.unresolved_hold_usd),call.status];
      values.forEach(x=>row.append(el('td',x))); grid.append(row);
    });
    const scroll=el('div',undefined,'research-table-scroll'); scroll.append(grid);
    details.append(caption,scroll);tables.append(details);
    status.textContent = report.status === "complete" ? "Local usage records loaded." : "Partial usage records loaded; missing usage is not zero cost.";
    if (!calls.length) status.textContent += " No calls match this selection.";
  }
  async function load() {
    if (busy) return;
    busy = true; refresh.disabled = true; status.textContent = "Reading local usage records…";
    const selected = new Set([...select.options].filter(option => option.selected).map(option => option.value));
    try {
      const response = await fetch("/api/usage-tracker", {cache: "no-store"});
      if (!response.ok) throw Error("Unavailable");
      const next = await response.json();
      if (next.schema_version !== 1 || !next.totals || !Array.isArray(next.calls) || !["complete", "partial", "unavailable"].includes(next.status)) throw Error("Invalid usage metadata");
      report = next;
      const ids = [...new Set(next.calls.flatMap(call => Array.isArray(call.run_ids) ? call.run_ids : []))].sort();
      select.replaceChildren(...ids.map((id, index) => {const label = next.run_labels?.[id]; const option = el("option", typeof label === "string" && label ? label : `Saved run ${index + 1}`); option.value = id; option.selected = selected.has(id); return option;}));
      render();
      if (next.status === "unavailable") {
        summary.textContent = ""; tables.replaceChildren();
        status.textContent = "Usage records are unavailable. No totals can be confirmed.";
      }
    } catch (_) {
      report = null; select.replaceChildren(); tables.replaceChildren(); summary.textContent = "";
      status.textContent = "Usage records could not be read. Refresh to try again; no provider call was made.";
    } finally {busy = false; refresh.disabled = false;}
  }
  refresh.addEventListener("click", load);
  select.addEventListener("change", render);
  all.addEventListener("click", () => {for (const option of select.options) option.selected = false; render();});
  const page = document.getElementById("settings-page");
  const opened = () => {if (!page?.hidden && !report) load();};
  if (page) new MutationObserver(opened).observe(page, {attributes: true, attributeFilter: ["hidden"]});
  opened();
})();
