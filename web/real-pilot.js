"use strict";

/* Read-only preparation: selection never runs a model or admits later evidence. */
(() => {
  const byId = id => document.getElementById(id);
  const panel = byId("real-pilot-loader");
  if (!panel) return;
  const view = {serial: 0, busy: false, selected: null, versions: [], unavailableVersions: 0, inspectionSerial: 0};
  const pickCase = byId("real-pilot-case");
  const pickStage = byId("real-pilot-stage");
  const loadButton = byId("real-pilot-load");
  const refreshButton = byId("real-pilot-refresh");
  const status = byId("real-pilot-status");
  const details = byId("real-pilot-details");
  const preview = byId("real-pilot-preview");
  const message = copy => { status.textContent = copy; };
  const make = (tag, copy, className = "") => {
    const node = document.createElement(tag);
    node.textContent = copy;
    node.className = className;
    return node;
  };
  function option(value, label) {
    const node = make("option", label); node.value = value; return node;
  }
  const learningSection = make("div", "", "real-pilot-learning");
  const learningLabel = make("label", "Saved historical learning", "field-label");
  const pickLearning = make("select", "", "case-select");
  pickLearning.id = "real-pilot-learning"; learningLabel.htmlFor = pickLearning.id;
  const learningStatus = make("p", "Choose a case to see its saved learning versions.", "field-help");
  learningStatus.id = "real-pilot-learning-status"; learningStatus.setAttribute("aria-live", "polite");
  pickLearning.setAttribute("aria-describedby", learningStatus.id);
  const learningInspection = make("details", "", "real-pilot-limits");
  learningInspection.id = "real-pilot-learning-inspection";
  const learningContent = make("div", ""); learningContent.id = "real-pilot-learning-content";
  learningInspection.append(make("summary", "Inspect saved learning"), learningContent);
  learningInspection.hidden = true;
  learningSection.append(learningLabel, pickLearning, learningStatus,
    make("p", "Saved learning contains source-backed, model-generated notes for specialist perspectives. It does not change model weights or supply calculated probabilities.", "field-help"), learningInspection);
  details.before(learningSection);
  function clearLearning() {
    view.versions = [];
    view.unavailableVersions = 0;
    view.inspectionSerial += 1;
    learningInspection.hidden = true; learningInspection.open = false; learningContent.replaceChildren();
    pickLearning.replaceChildren(option("", "No saved learning · without history"));
    pickLearning.value = "";
  }
  function describeLearning() {
    const selected = view.versions.find(item => item.version_id === pickLearning.value);
    view.inspectionSerial += 1;
    learningInspection.hidden = !selected; learningInspection.open = false; learningContent.replaceChildren();
    if (!selected) {
      learningStatus.textContent = (view.versions.length ? "No saved learning selected. Load observations will use the without-history condition." : "No saved learning version is available for this case. Load observations will use the without-history condition.") +
        (view.unavailableVersions ? ` ${view.unavailableVersions} unavailable saved version(s) cannot be selected.` : "");
      return;
    }
    const count = value => Number.isInteger(value) && value >= 0 ? String(value) : "not recorded";
    const activeRoles = Number.isInteger(selected.roles_with_notes) ? ` (${selected.roles_with_notes} with notes)` : "";
    learningStatus.textContent = `Saved version selected: ${count(selected.notes_count)} notes · ${count(selected.role_count)} specialist perspectives${activeRoles} · ${count(selected.source_count)} source reports. ${selected.notes_count === 0 ? "No supported notes were saved; an improvement is not claimed. " : ""}This changes the draft only when you choose Load observations.`;
  }
  async function loadLearning(id, serial) {
    clearLearning(); learningStatus.textContent = "Reading saved historical learning…";
    try {
      const data = await get(`/api/real-pilot/cases/${encodeURIComponent(id)}/learning`);
      if (serial !== view.serial) return;
      if (!Array.isArray(data.versions)) throw Error("The saved-learning list is unavailable.");
      const seen = new Set();
      view.unavailableVersions = data.versions.filter(record => record?.status === "unavailable").length;
      view.versions = data.versions.filter(record => record?.status !== "unavailable").map((record, index) => {
        if (!record || typeof record.version_id !== "string" || !/^[a-f0-9]{64}$/.test(record.version_id) || seen.has(record.version_id)) {
          throw Error("The saved-learning list contains an invalid version.");
        }
        seen.add(record.version_id);
        const nonnegative = value => Number.isInteger(value) && value >= 0 ? value : null;
        const changes = Array.isArray(record.role_changes) ? record.role_changes : null;
        const totalNotes = changes && changes.every(row => Number.isInteger(row.after_note_count) && row.after_note_count >= 0)
          ? changes.reduce((sum, row) => sum + row.after_note_count, 0) : null;
        return {version_id: record.version_id,
          label: typeof record.label === "string" && record.label.trim() ? record.label : `Saved historical learning ${index + 1}`,
          notes_count: nonnegative(record.notes_count ?? record.note_count ?? totalNotes),
          source_count: nonnegative(record.source_count ?? record.report_count ?? record.source_report_count),
          role_count: nonnegative(record.role_count ?? record.roles_count ?? changes?.length ?? record.roles_with_notes ?? (Array.isArray(record.roles) ? record.roles.length : null)),
          roles_with_notes: nonnegative(record.roles_with_notes)};
      });
      for (const record of view.versions) pickLearning.append(option(record.version_id, record.label));
      describeLearning();
    } catch (error) {
      if (serial !== view.serial) return;
      clearLearning();
      learningStatus.textContent = `Saved learning could not be read. ${error.message} No learning version is selected; you can still load the case without history.`;
    }
  }
  async function inspectLearning() {
    if (!learningInspection.open || !view.selected || !pickLearning.value) return;
    const caseId = view.selected.case_id, versionId = pickLearning.value;
    const serial = ++view.inspectionSerial;
    learningContent.replaceChildren(make("p", "Reading the saved specialist notes…", "field-help"));
    try {
      const data = await get(`/api/real-pilot/cases/${encodeURIComponent(caseId)}/learning/${encodeURIComponent(versionId)}`);
      if (serial !== view.inspectionSerial || pickLearning.value !== versionId || view.selected?.case_id !== caseId) return;
      const knowledge = data.knowledge;
      if (!knowledge || (knowledge.knowledge_version || knowledge.version_id) !== versionId ||
          !knowledge.role_states || typeof knowledge.role_states !== "object" || Array.isArray(knowledge.role_states)) {
        throw Error("The saved learning details do not match the selected version.");
      }
      learningContent.replaceChildren(make("p", "These are historical interpretations with source quotations. They are not observations of the current case, trained model weights, or verified probabilities.", "field-help"));
      for (const [role, state] of Object.entries(knowledge.role_states)) {
        const before = state.before?.note_count, after = state.after?.note_count;
        const count = value => Number.isInteger(value) && value >= 0 ? String(value) : "not recorded";
        const item = make("details", "", "real-pilot-limits");
        item.append(make("summary", `${role.replaceAll("_", " ")}: ${count(before)} → ${count(after)} notes`));
        const notes = Array.isArray(state.after?.notes) ? state.after.notes : [];
        if (!notes.length) item.append(make("p", "No supported notes were added for this perspective.", "field-help"));
        for (const note of notes) {
          item.append(make("p", typeof note.text === "string" ? note.text : "Historical note text unavailable."));
          item.append(make("p", "Historical source quotation", "field-label"));
          item.append(make("blockquote", typeof note.quote === "string" ? note.quote : "Quotation unavailable."));
          item.append(make("p", `Source report: ${typeof note.report_id === "string" ? note.report_id : "not recorded"}`, "field-help"));
        }
        for (const limit of Array.isArray(state.limitations) ? state.limitations : []) item.append(make("p", String(limit), "field-help"));
        learningContent.append(item);
      }
    } catch (error) {
      if (serial === view.inspectionSerial) learningContent.replaceChildren(make("p", `Saved learning could not be inspected. ${error.message}`, "field-help"));
    }
  }
  function controls() {
    pickCase.disabled = view.busy;
    pickStage.disabled = view.busy || !view.selected;
    refreshButton.disabled = view.busy;
    loadButton.disabled = view.busy || !view.selected || !pickStage.value;
    pickLearning.disabled = view.busy || !view.selected || !view.versions.length;
  }
  async function get(path) {
    const response = await fetch(path, {method: "GET", headers: {Accept: "application/json"}});
    const data = await response.json();
    if (!response.ok) throw Error(typeof data.error === "string" ? data.error : "The prepared case could not be read.");
    return data;
  }
  function clearSelection() {
    view.selected = null;
    clearLearning(); learningStatus.textContent = "Choose a case to see its saved learning versions.";
    pickStage.replaceChildren(option("", "Choose an evidence stage"));
    details.replaceChildren(); preview.replaceChildren(); preview.hidden = true;
  }
  function stageId(stage) { return stage.stage_id || stage.id; }
  function renderDetails() {
    const record = view.selected;
    details.replaceChildren();
    if (!record) return;
    const stage = record.stages.find(item => stageId(item) === pickStage.value);
    details.append(make("p", "Real development case · excluded from the held-out test set", "real-pilot-badge"));
    const source = record.source || {};
    details.append(make("p", `Source: NTSB ${source.ev_id || "event not recorded"}${record.event_date ? ` · ${record.event_date}` : ""}. ${stage?.note || "Choose the observations available at one stage."}`, "field-help"));
    details.append(make("p", record.review?.release_basis || "Retrospective source evidence is released in controlled stages; this is not a live aircraft feed.", "field-help"));
    const limits = make("details", "", "real-pilot-limits");
    limits.append(make("summary", "Scope and limitations"));
    const list = make("ul", "");
    for (const text of record.limitations || []) list.append(make("li", text));
    limits.append(list);
    limits.append(make("p", "Loading observations does not compute a prognosis or validate a causal model. Numerical results remain unavailable until an applicable model is supplied.", "field-help"));
    details.append(limits);
  }
  async function refresh() {
    const serial = ++view.serial;
    view.busy = true; controls(); message("Reading prepared real cases…");
    try {
      const data = await get("/api/real-pilot/cases");
      if (serial !== view.serial) return;
      if (!Array.isArray(data.cases)) throw Error("The prepared case list is unavailable.");
      clearSelection();
      pickCase.replaceChildren(option("", "Choose a reviewed development case"));
      for (const record of data.cases) {
        if (typeof record.case_id !== "string" || typeof record.label !== "string") continue;
        pickCase.append(option(record.case_id, record.label));
      }
      message(data.cases.length ? "Choose a case and evidence stage. Nothing is loaded into your draft until you choose Load observations." : "No reviewed development cases are available yet. Your current draft is unchanged.");
    } catch (error) {
      if (serial === view.serial) message(`Real cases could not be loaded. ${error.message} Your current draft is unchanged.`);
    } finally { if (serial === view.serial) { view.busy = false; controls(); } }
  }
  async function selectCase() {
    const id = pickCase.value, serial = ++view.serial;
    clearSelection();
    if (!id) { message("Choose a reviewed development case. Your current draft is unchanged."); controls(); return; }
    view.busy = true; controls(); message("Reading the case description and available stages…");
    try {
      const record = await get(`/api/real-pilot/cases/${encodeURIComponent(id)}`);
      if (serial !== view.serial) return;
      if (record.case_id !== id || !Array.isArray(record.stages)) throw Error("The selected case description is unavailable.");
      view.selected = record;
      pickStage.replaceChildren(option("", "Choose an evidence stage"));
      for (const stage of record.stages) pickStage.append(option(stageId(stage), stage.label || stage.stage_label || "Evidence stage"));
      if (record.stages.length) pickStage.value = stageId(record.stages[0]);
      renderDetails();
      await loadLearning(id, serial);
      if (serial !== view.serial) return;
      message("Case selected. Load observations replaces the current narrative only; it does not start a run.");
    } catch (error) { if (serial === view.serial) message(`Case description could not be loaded. ${error.message}`); }
    finally { if (serial === view.serial) { view.busy = false; controls(); } }
  }
  async function load() {
    if (view.busy || !view.selected || !pickStage.value) return;
    if (typeof window.loadReviewedPilotInput !== "function" || !window.canLoadReviewedPilotInput?.()) {
      message("Wait for the workspace to be ready and any active run to finish before loading observations."); return;
    }
    const id = view.selected.case_id, stage = pickStage.value, serial = ++view.serial;
    const selectedLearning = view.versions.find(item => item.version_id === pickLearning.value);
    if (pickLearning.value && !selectedLearning) {
      message("The selected learning version is unavailable. Choose a listed version or no saved learning."); return;
    }
    view.busy = true; controls(); message("Reading only the selected stage’s observations…");
    try {
      const record = await get(`/api/real-pilot/cases/${encodeURIComponent(id)}/stages/${encodeURIComponent(stage)}`);
      if (serial !== view.serial) return;
      if (record.case_id !== id || record.stage_id !== stage || typeof record.narrative !== "string" || !record.narrative.trim()) {
        throw Error("The selected stage returned an invalid observation record.");
      }
      await window.loadReviewedPilotInput({...record, knowledge_version: selectedLearning?.version_id || null,
        learning_summary: selectedLearning ? {...selectedLearning} : null});
      preview.replaceChildren(make("h4", "Loaded observations"), make("p", record.narrative, "real-pilot-observations"));
      preview.hidden = false;
      message(`${record.stage_label || "Selected stage"} loaded into Standalone narrative · Live models · ${selectedLearning ? "with saved historical learning" : "without historical learning"}. No model call has started. Review the input before choosing Trace this narrative.`);
    } catch (error) { if (serial === view.serial) message(`Observations were not loaded. ${error.message}`); }
    finally { if (serial === view.serial) { view.busy = false; controls(); } }
  }
  pickCase.addEventListener("change", selectCase);
  pickLearning.addEventListener("change", describeLearning);
  learningInspection.addEventListener("toggle", inspectLearning);
  pickStage.addEventListener("change", () => { renderDetails(); controls(); message("Evidence stage selected. Choose Load observations to replace the current narrative."); });
  refreshButton.addEventListener("click", refresh);
  loadButton.addEventListener("click", load);
  byId("research-open-real-pilot")?.addEventListener("click", () => {
    if (typeof navigatePage === "function") navigatePage("workspace");
    panel.open = true; panel.scrollIntoView({behavior: "smooth", block: "start"});
    pickCase.focus();
  });
  document.addEventListener("realpilot:cleared", () => {
    preview.hidden = true;
    message("The narrative was edited. It is now a custom draft rather than the exact reviewed stage. Reload a stage to restore its source link.");
  });
  window.HelpUI?.describe(loadButton, "Loads only the selected reviewed observations into a live narrative draft. It replaces the current narrative, never starts a model call, and does not reveal later evidence or reference answers.");
  window.HelpUI?.describe(pickLearning, "Optionally reuse a saved, source-verified specialist learning version for this case. Selecting a version does not load it or run models; choose Load observations to apply it to the draft.");
  clearLearning(); controls(); refresh();
})();
