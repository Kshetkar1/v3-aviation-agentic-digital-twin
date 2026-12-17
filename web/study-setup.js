/* Real study configuration only. Execution and reference answers are not requested here. */
"use strict";
(() => {
  const $ = id => document.getElementById(id);
  if (!$("study-setup-form")) return;
  const state = {datasets: [], studies: [], loaded: false, loading: false, saving: false, uncertain: false, serial: 0};
  const node = (tag, text, className) => { const n = document.createElement(tag); if (text != null) n.textContent = text; if (className) n.className = className; return n; };
  const count = value => Number.isInteger(value) && value >= 0 ? value.toLocaleString() : "Not recorded";
  const fields = ["study-title", "study-dataset", "study-task", "study-question", "study-horizon-kind", "study-horizon-description", "study-horizon-value", "study-horizon-unit"];
  const selectedDataset = () => state.datasets.find(item => item.package_id === $("study-dataset").value);
  const message = text => { $("study-status").textContent = text; };
  function showError(text = "") { $("study-error").textContent = text; $("study-error").hidden = !text; }
  async function request(path, options = {}) {
    const response = await fetch(path, {...options, headers: {"Content-Type": "application/json"}});
    let data;
    try { data = await response.json(); } catch (_) { const e = Error("The server response could not be read."); e.uncertain = true; throw e; }
    if (!response.ok || data.error) { const e = Error(data.error || "The request could not be completed."); e.confirmed = data.save_status !== "unconfirmed"; throw e; }
    return data;
  }
  function validDraft() {
    const dataset = selectedDataset();
    const horizon = Number($("study-horizon-value").value);
    return dataset?.available === true && $("study-title").value.trim() && $("study-question").value.trim()
      && ["diagnosis", "prognosis"].includes($("study-task").value)
      && ($("study-task").value !== "prognosis" || ($("study-horizon-kind").value === "event" ? !!$("study-horizon-description").value.trim() : Number.isFinite(horizon) && horizon > 0));
  }
  function controls() {
    const learningActive = window.StudyLearningUI?.isActive() === true || window.StudyExecutionUI?.isActive?.() === true;
    fields.forEach(id => { $(id).disabled = state.saving; });
    $("study-dataset").disabled = state.saving || state.loading || !state.datasets.some(d => d.available === true);
    $("study-save").disabled = state.saving || state.loading || state.uncertain || learningActive || !validDraft();
    $("study-refresh").disabled = state.loading || state.saving;
    $("study-open").disabled = state.saving || state.loading || learningActive || !state.studies.some(s => s.study_id === $("study-saved").value && s.status === "setup_saved");
    $("study-saved").disabled = state.saving || state.loading || learningActive;
    $("study-start").disabled = true;
    $("study-horizon-fields").hidden = $("study-task").value !== "prognosis";
    const eventHorizon=$("study-horizon-kind").value === "event",prognosis=$("study-task").value === "prognosis";
    $("study-horizon-numeric").hidden=eventHorizon;$("study-horizon-event").hidden=!eventHorizon;
    $("study-horizon-value").disabled = state.saving || !prognosis || eventHorizon;
    $("study-horizon-unit").disabled = state.saving || !prognosis || eventHorizon;
    $("study-horizon-description").disabled = state.saving || !prognosis || !eventHorizon;
    $("study-horizon-value").required = prognosis && !eventHorizon;$("study-horizon-description").required=prognosis && eventHorizon;
  }
  function renderDataset() {
    const target = $("study-dataset-summary"), dataset = selectedDataset();
    target.replaceChildren();
    window.StudyLearningUI?.updateCatalog(state.datasets, $("study-dataset").value);
    if (!dataset) { target.append(node("p", "Choose an available real dataset to see its saved split.", "field-help")); return; }
    const counts = dataset.counts || {}, cards = node("div", null, "study-counts");
    for (const [label, value] of [["Learning events", counts.training_events], ["Shared test events", counts.test_events], ["Complete learning reports", counts.learning_reports]]) {
      const card = node("div", null, "study-count"); card.append(node("strong", count(value)), node("span", label)); cards.append(card);
    }
    target.append(cards);
    const split = dataset.split || {};
    const fraction = value => typeof value === "number" && Number.isFinite(value) ? `${Math.round(value * 100)}%` : "Not recorded";
    target.append(node("p", `Saved split: ${fraction(split.training_fraction)} learning / ${fraction(split.test_fraction)} testing, grouped by event. This split is fixed for this dataset.`, "field-help"));
    const review = Number.isInteger(counts.approved_test_tasks)
      ? `${count(counts.approved_test_tasks)} of ${count(counts.test_aircraft_tasks)} aircraft-level test tasks approved.`
      : "Test evidence review is checked separately from study setup.";
    target.append(node("p", `${review} Preparing reports is not proof that specialists have learned them.`, "field-help"));
    if (dataset.available !== true) target.append(node("p", "This dataset is unavailable. Refresh the list after its source checks are repaired.", "research-admission-error"));
  }
  function renderSavedList() {
    const picker = $("study-saved"), previous = picker.value;
    picker.replaceChildren(); const blank = node("option", "Choose a saved study setup"); blank.value = ""; picker.append(blank);
    state.studies.forEach(study => {
      const available = study.status === "setup_saved";
      const label = available ? (study.task_type === "prognosis" ? "Prognosis" : "Diagnosis") : "Unavailable";
      const item = node("option", `${study.title || "Saved study"} · ${label}`); item.value = study.study_id; item.disabled = !available; picker.append(item);
    });
    picker.value = state.studies.some(s => s.study_id === previous && s.status === "setup_saved") ? previous : "";
  }
  function showSaved(record, connectLearning = true) {
    const target = $("study-saved-detail"); target.replaceChildren(); target.hidden = false;
    target.append(node("h3", record.title || "Saved study setup"));
    target.append(node("p", "Setup saved. Learning is managed separately below; saving this form starts no predictions or evaluation.", "study-saved-state"));
    target.append(node("p", `${record.task_type === "prognosis" ? "Prognosis" : "Diagnosis"}: ${record.question || "Question not recorded"}`));
    if (record.task_type === "prognosis") {
      const h = record.forecast_horizon;
      if(h?.kind!=="event")target.append(node("p","This saved duration draft cannot run yet. Use an event-bounded forecast for the current study workflow.","field-help"));
      target.append(node("p", h?.kind === "event" ? `Forecast horizon: ${h.description}.` : h && Number.isFinite(h.value) ? `Forecast horizon: ${h.value} ${h.unit}.` : "Forecast horizon not recorded."));
    }
    const dataset = record.dataset || {}, split = dataset.split || {};
    target.append(node("p", `Dataset: ${dataset.label || record.package_id || dataset.package_id || "Not recorded"}. The saved dataset and split remain attached to this setup.`, "field-help"));
    const details = node("details", null, "research-details"); details.append(node("summary", "Saved setup identity"));
    details.append(node("p", `Study: ${record.study_id || "Not recorded"}`, "study-identity"), node("p", `Configuration fingerprint: ${record.config_sha256 || "Not recorded"}`, "study-identity"));
    if (split.unit) details.append(node("p", `Split unit: ${split.unit}.`));
    target.append(details);
    window.StudyEvidenceUI?.setStudy(record);
    window.StudyPrognosisUI?.setStudy(record);
    window.LearningReuseUI?.setStudy(record);
    window.StudyQualityControlUI?.setStudy(record);
    if (connectLearning) window.StudyLearningUI?.openStudy(record);
  }
  async function refresh() {
    if (state.loading || state.saving) return;
    state.loading = true; const serial = ++state.serial; controls(); showError(); message("Reading real datasets and saved study setups…");
    const results = await Promise.allSettled([request("/api/studies/datasets"), request("/api/studies")]);
    if (serial !== state.serial) return;
    const previous = $("study-dataset").value;
    if (results[0].status === "fulfilled" && Array.isArray(results[0].value.datasets)) {
      state.datasets = results[0].value.datasets.filter(d => d && typeof d.package_id === "string");
      const picker = $("study-dataset"); picker.replaceChildren(); const blank = node("option", "Choose a real dataset"); blank.value = ""; picker.append(blank);
      state.datasets.forEach(dataset => { const option = node("option", `${dataset.label || "Prepared real dataset"}${dataset.available === true ? "" : " · Unavailable"}`); option.value = dataset.package_id; option.disabled = dataset.available !== true; picker.append(option); });
      const available = state.datasets.filter(d => d.available === true);
      const preferred = available.filter(d => String(d.label || "").startsWith("P2 Part 121 events"));
      picker.value = available.some(d => d.package_id === previous) ? previous : preferred.length === 1 ? preferred[0].package_id : available.length === 1 ? available[0].package_id : "";
    } else {
      state.datasets = []; $("study-dataset").replaceChildren();
      showError("Real datasets could not be read. Your question is unchanged; refresh to try again.");
    }
    if (results[1].status === "fulfilled" && Array.isArray(results[1].value.studies)) {
      state.studies = results[1].value.studies.filter(s => s && typeof s.study_id === "string"); renderSavedList(); state.uncertain = false;
    } else {
      state.studies = []; renderSavedList();
      showError("Saved study setups could not be read. Refresh before saving again if a previous save was interrupted.");
    }
    state.loaded = results.every(r => r.status === "fulfilled"); state.loading = false; renderDataset(); controls();
    message(state.datasets.some(d => d.available === true) ? "Choose a question and save the setup. Saving does not start the study or call models." : "No verified real dataset is available for a new setup. Existing demonstrations remain separate.");
  }
  async function save(event) {
    event.preventDefault(); controls(); if ($("study-save").disabled) return;
    const taskType = $("study-task").value;
    const body = {title: $("study-title").value.trim(), package_id: $("study-dataset").value, task_type: taskType,
      question: $("study-question").value.trim(), forecast_horizon: taskType === "prognosis" ? ($("study-horizon-kind").value === "event" ? {kind:"event",description:$("study-horizon-description").value.trim()} : {value: Number($("study-horizon-value").value), unit: $("study-horizon-unit").value}) : null};
    state.saving = true; controls(); showError(); message("Saving the study setup…");
    try {
      const record = await request("/api/studies", {method: "POST", body: JSON.stringify(body)});
      if (!record || typeof record.study_id !== "string" || record.status !== "setup_saved") { const e = Error("The save response could not be confirmed."); e.uncertain = true; throw e; }
      state.studies = [record, ...state.studies.filter(s => s.study_id !== record.study_id)]; renderSavedList(); $("study-saved").value = record.study_id; showSaved(record);
      message("Study setup saved. No model calls were made. Use Start study above to check the requirements and start explicitly.");
    } catch (error) {
      state.uncertain = !error.confirmed;
      showError(state.uncertain ? "The save could not be confirmed. Refresh saved setups and check the list before trying again; no automatic retry was sent." : error.message);
      message("The study has not started. Your inputs are still here.");
    } finally { state.saving = false; controls(); }
  }
  async function openSaved() {
    const id = $("study-saved").value; if (!id || state.saving || state.loading) return;
    state.loading = true; controls(); showError(); message("Opening the saved setup…");
    try {
      const record = await request(`/api/studies/${encodeURIComponent(id)}`);
      if (record?.status !== "setup_saved" || record.study_id !== id) throw Error("The saved setup could not be verified.");
      showSaved(record); message("Saved setup opened read-only. Your form is unchanged and the study is not running.");
    }
    catch (error) { $("study-saved-detail").hidden = true; showError(error.message); message("The saved setup could not be opened. Your form is unchanged."); }
    finally { state.loading = false; controls(); }
  }
  fields.forEach(id => { $(id).addEventListener("input", controls); $(id).addEventListener("change", controls); });
  $("study-dataset").addEventListener("change", renderDataset);
  $("study-saved").addEventListener("change", controls);
  $("study-refresh").addEventListener("click", refresh);
  $("study-open").addEventListener("click", openSaved);
  $("study-setup-form").addEventListener("submit", save);
  window.StudySetupUI = {onPage() { if (!state.loaded) refresh(); }, refresh, refreshControls: controls,
    replayCatalog: () => ({datasets: state.datasets, selectedId: $("study-dataset").value}),
    selectReplayDataset(id) { $("study-dataset").value = id; renderDataset(); controls(); },
    adoptReplaySetup(record) {
      state.studies = [record, ...state.studies.filter(s => s.study_id !== record.study_id)];
      renderSavedList(); $("study-saved").value = record.study_id; showSaved(record, false);
    }};
  controls(); renderDataset();
  if (window.location.hash === "#research") window.StudySetupUI.onPage();
})();
