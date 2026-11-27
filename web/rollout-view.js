"use strict";

/* Optional deterministic calculation for the explicitly loaded real stage. */
(() => {
  const loader = document.getElementById("real-pilot-loader");
  if (!loader) return;
  let selected = null, serial = 0, loaded = false, busy = false;
  const make = (tag, copy = "", className = "") => {
    const node = document.createElement(tag); node.textContent = copy; node.className = className; return node;
  };
  const section = make("details", "", "real-pilot-limits"); section.id = "real-rollout-view"; section.hidden = true;
  const title = make("summary", "Physical model calculation");
  const status = make("p", "Open to calculate from the loaded observations only.", "field-help");
  status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite");
  const content = make("div"); content.id = "real-rollout-content";
  section.append(title, status, content); loader.append(section);
  const approximate = value => typeof value === "number" && Number.isFinite(value) ? "≈ " + Number(value.toPrecision(3)).toString() : "Unavailable";
  const hash = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
  function fields(record, keys) {
    const safe = {};
    if (!record || typeof record !== "object") return safe;
    for (const key of keys) if (Object.hasOwn(record, key)) safe[key] = record[key];
    return safe;
  }
  function sourceReceipt(packet) {
    const provenance = fields(packet.provenance, ["package_id", "report_id", "cohort_sha256", "source_field_sha256", "contract_sha256", "extraction_manifest_sha256", "selected_span_indices"]);
    if (Array.isArray(packet.provenance?.sample_sources)) provenance.sample_sources = packet.provenance.sample_sources.map(source =>
      fields(source, ["sample_id", "source_span_index", "source_span_id", "source_text_sha256", "speed_token", "distance_token"]));
    return {source: fields(packet.source, ["ev_id", "aircraft_key", "source_archive", "source_sha256"]),
      review: fields(packet.review, ["reviewer", "source_mapping_reviewed", "mapping_note"]), provenance};
  }
  function table(headers, rows, label) {
    const wrapper = make("div", "", "research-table-scroll");
    wrapper.style.maxWidth = "100%"; wrapper.style.overflowX = "auto";
    wrapper.setAttribute("tabindex", "0"); wrapper.setAttribute("role", "region"); wrapper.setAttribute("aria-label", label);
    const node = make("table", "", "research-table"); node.style.width = "100%";
    const head = make("thead"), header = make("tr"), body = make("tbody");
    for (const text of headers) { const cell = make("th", text); cell.setAttribute("scope", "col"); header.append(cell); }
    head.append(header);
    for (const values of rows) { const row = make("tr"); for (const text of values) row.append(make("td", text)); body.append(row); }
    node.append(head, body); wrapper.append(node); return wrapper;
  }
  function projection(projection, label) {
    if (!projection || !["computed_conditional", "already_stopped", "no_finite_stop_under_model"].includes(projection.status)) {
      return make("p", `${label}: a supported stopping projection is unavailable for this stage.`, "field-help");
    }
    if (projection.status === "no_finite_stop_under_model") {
      return make("p", `${label}: no finite stopping distance under this constant-deceleration assumption.`, "field-help");
    }
    return make("p", `${label}: projected stopping distance ${approximate(projection.stopping_distance_feet)} ft; remaining-distance margin ${approximate(projection.margin_feet)} ft.`, "field-help");
  }
  function render(packet) {
    const result = packet.calculation;
    if (!result || result.status !== "computed_deterministic" || !Array.isArray(result.measurements) || !Array.isArray(result.segments)) {
      throw Error("No supported physical calculation was returned for this stage.");
    }
    content.replaceChildren();
    content.append(make("p", "Real approximate FDR observations · controlled retrospective release", "real-pilot-badge"));
    content.append(make("p", "This estimates average deceleration from speed and runway distance. It does not identify a mechanical cause or calculate Bayesian probabilities. The same physical calculation applies in both history conditions.", "field-help"));
    content.append(table(["Sample", "Groundspeed (kt)", "Runway remaining (ft)"],
      result.measurements.map((point, i) => [String(i + 1), approximate(point.speed_knots), approximate(point.remaining_feet)]), "Loaded stage measurements"));
    content.append(make("h4", "Estimated deceleration by segment"));
    content.append(table(["Segment", "Deceleration (m/s²)", "Speed trend"],
      result.segments.map((segment, i) => [`${i + 1} → ${i + 2}`, approximate(segment.effective_deceleration_m_s2),
        String(segment.speed_trend || "not recorded").replaceAll("_", " ")]), "Segment deceleration estimates"));
    content.append(make("h4", "Conditional stopping projection"), projection(result.latest_stopping_projection, "Using the latest segment"));
    content.append(make("p", "A positive margin means this calculation projects a stop before the runway end; a negative margin means the required distance exceeds what remains. This assumes the latest deceleration continues. It is not certified stopping performance or flight guidance.", "field-help"));
    if (result.comparison) {
      const earlier = result.comparison.initial_model_at_current_state, updated = result.comparison.updated_model_at_current_state;
      content.append(make("h4", "Same position, different model estimate"));
      content.append(make("p", "Both rows use the latest observed speed and position. Only the estimated deceleration changes. This is not a comparison of forecasts made at different earlier times.", "field-help"));
      content.append(table(["Model estimate", "Deceleration (m/s²)", "Stopping margin (ft)"], [
        ["First segment estimate at current position", approximate(earlier?.deceleration_m_s2), approximate(earlier?.margin_feet)],
        ["Latest segment estimate at current position", approximate(updated?.deceleration_m_s2), approximate(updated?.margin_feet)]], "Same-current-state model comparison"));
    }
    if (result.boundary_forecast) {
      const forecast = result.boundary_forecast;
      content.append(make("h4", "Explicit distance-boundary forecast"), make("p",
        forecast.stops_before_boundary ? "The conditional model projects a stop before reaching the selected boundary. It does not claim the aircraft reached that boundary." :
          `At the selected boundary (${approximate(forecast.boundary_remaining_feet)} ft remaining), the conditional model projects ${approximate(forecast.speed_at_boundary_knots)} kt.`, "field-help"));
    }
    content.append(make("h4", "How it is calculated"),
      make("p", "Effective deceleration = (earlier speed² − later speed²) ÷ (2 × distance travelled). Stopping distance = current speed² ÷ (2 × positive deceleration). Convert knots to metres/second and feet to metres first.", "field-help"),
      make("p", result.uncertainty_status || "Actual measurement uncertainty is not quantified here. Rounded display values do not imply measurement precision.", "field-help"));
    const limits = make("details", "", "real-pilot-limits"); limits.append(make("summary", "Assumptions and limits"));
    const list = make("ul");
    for (const value of [...(result.assumptions || []), ...(packet.limitations || [])]) list.append(make("li", value));
    limits.append(list); content.append(limits);
    const arithmetic = make("details", "", "inspect-records"); arithmetic.append(make("summary", "Full calculation and source references"));
    arithmetic.append(make("pre", JSON.stringify({calculation: result, ...sourceReceipt(packet)}, null, 2))); content.append(arithmetic);
  }
  async function readCalculation() {
    if (!section.open || !selected || loaded || busy) return;
    const current = {...selected}, requestSerial = serial; busy = true;
    status.textContent = "Calculating from the loaded stage…";
    try {
      if (!hash(current.contract_sha256) || !hash(current.source_field_sha256)) {
        throw Error("The loaded observations have no complete source fingerprint. Reload the reviewed stage before calculating.");
      }
      const response = await fetch(`/api/real-pilot/cases/${encodeURIComponent(current.case_id)}/stages/${encodeURIComponent(current.stage_id)}/rollout`,
        {method: "GET", headers: {Accept: "application/json"}});
      const packet = await response.json();
      if (requestSerial !== serial) return;
      if (!packet || typeof packet !== "object") throw Error("The physical calculation returned an unreadable record.");
      if (!response.ok) throw Error(typeof packet.error === "string" ? packet.error : "The physical calculation is unavailable.");
      if (packet.case_id !== current.case_id || packet.stage_id !== current.stage_id || packet.provider_calls !== 0) {
        throw Error("The physical calculation does not match the loaded stage.");
      }
      if (packet.provenance?.contract_sha256 !== current.contract_sha256 || packet.provenance?.source_field_sha256 !== current.source_field_sha256) {
        throw Error("The reviewed source changed after these observations were loaded. Reload the stage before calculating.");
      }
      render(packet); loaded = true;
      status.textContent = `${current.stage_label || "Loaded stage"}: calculated from these observations only. No model provider was called.`;
    } catch (error) {
      if (requestSerial === serial) { content.replaceChildren(); status.textContent = `${error.message} Close and reopen this section to try again.`; }
    } finally { if (requestSerial === serial) busy = false; }
  }
  section.addEventListener("toggle", readCalculation);
  document.addEventListener("realpilot:loaded", event => {
    serial++; busy = false; loaded = false; section.open = false; content.replaceChildren();
    title.textContent = "Physical model calculation";
    selected = event.detail && typeof event.detail.case_id === "string" && typeof event.detail.stage_id === "string" ?
      {case_id: event.detail.case_id, stage_id: event.detail.stage_id, stage_label: event.detail.stage_label,
        contract_sha256: event.detail.provenance?.contract_sha256, source_field_sha256: event.detail.provenance?.source_field_sha256} : null;
    section.hidden = !selected;
    status.textContent = "Open to calculate from the loaded observations only. No provider call is needed.";
  });
  document.addEventListener("realpilot:cleared", () => {
    serial++; selected = null; busy = false; loaded = false; section.hidden = true; section.open = false; content.replaceChildren();
    title.textContent = "Physical model calculation";
  });
  document.addEventListener("realpilot:saved-calculation", event => {
    serial++; selected = null; busy = false; loaded = true; section.open = false; content.replaceChildren();
    const packet = event.detail?.packet;
    try {
      if (!packet || !hash(packet.provenance?.contract_sha256) || !hash(packet.provenance?.source_field_sha256)) {
        throw Error("The saved calculation has no complete source fingerprint.");
      }
      render(packet);
      section.hidden = false;
      title.textContent = "Physical model calculation · saved";
      const runId = typeof event.detail.run_id === "string" && event.detail.run_id.length <= 200 ? event.detail.run_id : "saved run";
      const partial = event.detail.status && event.detail.status !== "completed" ? " · retained from an incomplete run" : "";
      status.textContent = `Saved calculation · ${runId}${partial} · no recalculation. These numbers and source references come from the saved result.`;
    } catch (error) {
      content.replaceChildren(); section.hidden = false;
      status.textContent = `Saved calculation unavailable. ${error.message} No new calculation was attempted.`;
    }
  });
})();
