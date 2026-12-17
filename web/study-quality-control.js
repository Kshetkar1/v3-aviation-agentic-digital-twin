/* Independent review imports are local bookkeeping, never model calls. */
"use strict";
(() => {
  const host = document.getElementById("study-quality-control");
  if (!host) return;
  const make = (tag, text, id) => {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    if (id) el.id = id;
    return el;
  };
  const add = el => { host.append(el); return el; };
  add(make("summary", "Independently review saved scores"));
  add(make("p", "Open a locked, evaluated diagnosis or forecast pair, export its blinded review packet, then import a separate review. Exporting and saving here make no model call. Original answers and scores remain saved. Reviewer identity is recorded; this does not by itself verify independence."));
  const status = add(make("p", "Open a saved study first.", "qc-status"));
  status.className = "field-help"; status.setAttribute("role", "status");
  const label = (text, id) => { const e = add(make("label", text)); e.htmlFor = id; e.className = "field-label"; };
  const button = (text, id) => { const e = add(make("button", text, id)); e.type = "button"; e.className = "secondary-button"; return e; };
  label("Saved evaluated pair", "qc-pair");
  const pairs = add(make("select", null, "qc-pair")); pairs.className = "case-select";
  const refresh = button("Refresh saved pairs", "qc-refresh");
  const open = button("Open blinded review packet", "qc-open");
  const download = button("Download review packet", "qc-download");
  label("Reviewer type", "qc-reviewer-kind");
  const kind = add(make("select", null, "qc-reviewer-kind")); kind.className = "case-select";
  for (const value of ["human", "model"]) { const option = make("option", value === "human" ? "Human reviewer" : "Model reviewer"); option.value = value; kind.append(option); }
  label("Reviewer identity", "qc-reviewer");
  const reviewer = add(make("input", null, "qc-reviewer")); reviewer.className = "case-input"; reviewer.type = "text";
  reviewer.placeholder = "Name, or model and review-run identity";
  label("Independent review JSON", "qc-response");
  const response = add(make("textarea", null, "qc-response")); response.className = "case-input"; response.rows = 6;
  response.placeholder = "Import reference_assessment and scores for the opaque answer IDs.";
  const file = add(make("input", null, "qc-file")); file.type = "file"; file.accept = ".json,application/json";
  const confirmLabel = add(make("label"));
  const confirm = make("input", null, "qc-confirm"); confirm.type = "checkbox";
  confirmLabel.append(confirm, make("span", " I checked this review against the exported packet and its exact quotations."));
  const save = button("Save independent review", "qc-save");
  label("Saved independent review to cite", "qc-review");
  const reviews = add(make("select", null, "qc-review")); reviews.className = "case-select";
  label("Reason for the whole-pair decision", "qc-reason");
  const reason = add(make("textarea", null, "qc-reason")); reason.className = "case-input"; reason.rows = 2;
  const applyLabel = add(make("label"));
  const applyConfirm = make("input", null, "qc-apply-confirm"); applyConfirm.type = "checkbox";
  applyLabel.append(applyConfirm, make("span", " Apply this reviewed decision to both answers; retain the original scores."));
  const apply = button("Save whole-pair decision", "qc-apply");
  const detail = add(make("div", null, "qc-details"));
  const S = {study:null, packet:null, records:[], busy:false, uncertain:false, serial:0, fileSerial:0};
  const hash = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
  const root = () => `/api/studies/${encodeURIComponent(S.study.study_id)}/runs`;
  const recordRoot = () => `${root()}/${encodeURIComponent(S.packet.pair_id)}`;
  function message(text) { status.textContent = text; }
  function controls() {
    const active = S.busy || window.StudyExecutionUI?.isActive?.() || window.StudyLearningUI?.isActive?.();
    pairs.disabled = active || !S.study; refresh.disabled = active || !S.study;
    open.disabled = active || !pairs.value; download.disabled = active || !S.packet;
    for (const e of [kind, reviewer, response, file, confirm, reviews, reason, applyConfirm]) e.disabled = active || !S.packet;
    const valid = !active && !S.uncertain && S.packet && reviewer.value.trim() && response.value.trim() && confirm.checked;
    save.disabled = !valid;
    apply.disabled = !valid || !reviews.value || !reason.value.trim() || !applyConfirm.checked;
  }
  async function request(url, options = {}) {
    let raw;
    try { raw = await fetch(url, {...options, headers:{"Content-Type":"application/json"}}); }
    catch (_) { const e = Error("The request could not be confirmed. Refresh before saving again."); e.uncertain = true; throw e; }
    let result;
    try { result = await raw.json(); }
    catch (_) { const e = Error("The saved response could not be read. Refresh before saving again."); e.uncertain = true; throw e; }
    if (!result || typeof result!=="object" || Array.isArray(result)) { const e = Error("The review response is malformed. Refresh before saving again."); e.uncertain = true; throw e; }
    if (!raw.ok || result.error) { const e = Error(result.error || "The review request failed."); e.uncertain = raw.status >= 500 || result.save_status === "unconfirmed"; throw e; }
    return result;
  }
  function clearPacket() {
    S.packet = null; S.records = []; detail.replaceChildren(); response.value = "";
    S.fileSerial++; file.value = "";
    confirm.checked = false; applyConfirm.checked = false; reason.value = "";
    reviews.replaceChildren(make("option", "Choose a saved independent review")); reviews.firstChild.value = "";
  }
  function showRecords() {
    reviews.replaceChildren(); const blank = make("option", "Choose a saved independent review"); blank.value = ""; reviews.append(blank);
    for (const record of S.records) if (record.kind === "independent_qc_review") {
      const option = make("option", `${record.reviewer?.identity || "Reviewer not recorded"} · ${record.created_at || ""}`);
      option.value = record.qc_sha256; reviews.append(option);
    }
    detail.replaceChildren(make("p", `${S.records.filter(r=>r.kind === "independent_qc_review").length} independent reviews and ${S.records.filter(r=>r.kind === "whole_pair_qc_adjudication").length} whole-pair decisions saved. A candidate review alone does not change the effective scores.`));
    if(S.packet?.kind==="blinded_prognosis_qc_packet"){
      const task=S.packet.evaluation_context?.task||{};
      detail.append(make("h3","Forecast review"),make("p",task.question||"Question not recorded"),
        make("p",`Cutoff: ${task.observation_cutoff||"not recorded"}. Event: ${task.forecast_event||"not recorded"}. Horizon: ${task.forecast_horizon||"not recorded"}.`),
        make("p","Check categorical event claims separately from probabilities. Probability-only wording stays pending for right/wrong classification; no threshold is invented."));
    }
  }
  async function loadRecords() {
    const record = await request(`${recordRoot()}/qc-reviews`);
    if (record.pair_id !== S.packet.pair_id || record.packet_sha256 !== S.packet.packet_sha256 || !Array.isArray(record.quality_control)) throw Error("The saved pair could not be verified.");
    S.records = record.quality_control;
    showRecords();
  }
  async function refreshPairs() {
    if (!S.study || S.busy) return;
    const serial = S.serial; S.busy = true; controls();
    try {
      const result = await request(`/api/studies/${encodeURIComponent(S.study.study_id)}/qc-pairs`); if (serial !== S.serial) return;
      const prior = pairs.value; pairs.replaceChildren(); const blank = make("option", "Choose a locked evaluated pair"); blank.value = ""; pairs.append(blank);
      for (const row of result.runs || []) if (row.locked && row.evaluated && ["diagnosis","prognosis"].includes(row.task_type)) {
        const supported=row.qc_supported===true||(row.qc_supported===undefined&&row.task_type==="diagnosis");
        const option = make("option", `${row.task_type==="prognosis"?"Forecast":"Diagnosis"} · ${row.case_id || row.pair_id} · ${row.analysis_group || "legacy"}${supported?"":" · separate QC protocol unavailable"}`); option.value = row.pair_id; option.disabled=!supported;pairs.append(option);
      }
      if (Array.from(pairs.options).some(o=>o.value===prior)) pairs.value = prior;
      if (S.packet && S.packet.pair_id === pairs.value) await loadRecords();
      else if (S.packet) clearPacket();
      S.uncertain = false; message("Saved-pair metadata refreshed. V3 packet checks still apply; no reference was opened by this list.");
    } catch (e) { if (serial === S.serial) message(e.message); }
    finally { S.busy = false; controls(); }
  }
  async function openPacket() {
    if (!S.study || !pairs.value || S.busy) return;
    const serial = S.serial, selected = pairs.value; S.busy = true; clearPacket(); controls();
    try {
      const packet = await request(`${root()}/${encodeURIComponent(selected)}/qc-packet`); if (serial !== S.serial) return;
      if (!["blinded_diagnosis_qc_packet","blinded_prognosis_qc_packet"].includes(packet.kind) || packet.pair_id !== selected || !hash(packet.packet_sha256) || packet.kind==="blinded_prognosis_qc_packet"&&packet.evaluation_protocol?.prompt_version!=="paired_prognosis_semantic_v1") throw Error("Invalid review-packet identity.");
      S.packet = packet; await loadRecords(); S.uncertain = false;
      message("Blinded review packet opened after the prediction lock. It excludes condition labels and prior scores. Answer wording may still reveal its origin.");
    } catch (e) { if (serial === S.serial) { clearPacket(); message(e.message); } }
    finally { S.busy = false; controls(); }
  }
  async function saveReview(adjudication = false) {
    controls(); if ((adjudication ? apply : save).disabled) return;
    const serial = S.serial; S.busy = true; controls();
    try {
      const parsed = JSON.parse(response.value);
      const body = {packet_sha256:S.packet.packet_sha256, reviewer:{kind:kind.value,identity:reviewer.value.trim()}, response:parsed};
      if (adjudication) { body.review_ids = [reviews.value]; body.reason = reason.value.trim(); }
      const result = await request(`${recordRoot()}/${adjudication ? "qc-adjudications" : "qc-reviews"}`, {method:"POST",body:JSON.stringify(body)});
      if (serial !== S.serial) return;
      if (!hash(result.qc_sha256) || result.packet_sha256 !== S.packet.packet_sha256 || result.kind !== (adjudication ? "whole_pair_qc_adjudication" : "independent_qc_review")) {
        const error = Error("The saved review could not be verified. Refresh before retrying."); error.uncertain = true; throw error;
      }
      await loadRecords(); confirm.checked = false; applyConfirm.checked = false;
      message(adjudication ? "Whole-pair decision saved. Original answers and scores remain intact." : "Independent review saved. Effective scores have not changed.");
    } catch (e) { if (serial === S.serial) { S.uncertain = !!e.uncertain; message(e.message); } }
    finally { S.busy = false; controls(); }
  }
  refresh.addEventListener("click", refreshPairs); open.addEventListener("click", openPacket);
  pairs.addEventListener("change", ()=>{ S.serial++; S.uncertain = false; clearPacket(); controls(); });
  reviews.addEventListener("change", ()=>{ const selected = S.records.find(r=>r.qc_sha256===reviews.value); if (selected) response.value = JSON.stringify(selected.response, null, 2); confirm.checked = false; applyConfirm.checked = false; controls(); });
  for (const el of [reviewer,response,reason]) el.addEventListener("input", controls);
  response.addEventListener("input",()=>{S.fileSerial++;});
  for (const el of [kind,confirm,applyConfirm]) el.addEventListener("change", controls);
  save.addEventListener("click", ()=>saveReview(false)); apply.addEventListener("click", ()=>saveReview(true));
  file.addEventListener("change", async()=>{
    const selected = file.files?.[0], serial = S.serial, fileSerial = ++S.fileSerial; if (!selected) return;
    try { if (selected.size > 2000000) throw Error("Review JSON exceeds the 2 MB import limit."); const parsed = JSON.parse(await selected.text()); if (serial !== S.serial || fileSerial !== S.fileSerial) return; response.value = JSON.stringify(parsed,null,2); confirm.checked = false; applyConfirm.checked = false; message("Review file loaded for inspection only; nothing saved or run."); }
    catch (e) { if (serial === S.serial) message(e.message); }
    controls();
  });
  download.addEventListener("click", ()=>{
    if (!S.packet) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(S.packet,null,2)],{type:"application/json"}));
    const link = make("a"); link.href = url; link.download = `blinded-review-${S.packet.pair_id}.json`; link.click(); URL.revokeObjectURL(url);
  });
  window.StudyQualityControlUI = {setStudy(study) {
    if (study?.study_id === S.study?.study_id) return;
    S.serial++; S.study = study; S.uncertain = false; clearPacket(); pairs.replaceChildren();
    message(study ? "Refresh saved pairs to begin an independent review." : "Open a saved study first."); controls();
  }, refresh:refreshPairs};
  controls();
})();
