/* Local Tavily key entry. No saved secret is requested or retained in state. */
"use strict";
(() => {
  const page = document.getElementById("settings-page");
  const field = document.getElementById("search-connection-key");
  const save = document.getElementById("search-connection-save");
  const refresh = document.getElementById("search-connection-refresh");
  const status = document.getElementById("search-connection-status");
  const badge = document.getElementById("search-connection-state");
  if (!page || !field || !save || !refresh || !status || !badge) return;
  let busy = false, ready = false, writable = false, uncertain = false;
  let revision = 0, wasHidden = page.hidden;
  const clear = () => { field.value = ""; };
  function controls() {
    field.disabled = busy || !ready || !writable || uncertain;
    save.disabled = busy || !ready || !writable || uncertain || !field.value.trim();
    refresh.disabled = busy;
  }
  function accept(value) {
    if (!value || value.provider !== "tavily" || typeof value.configured !== "boolean" ||
        typeof value.writable !== "boolean" || value.storage !== "macOS Keychain" ||
        value.search_enabled !== false) throw new Error("Invalid public status");
    ready = true; writable = value.writable; uncertain = false;
    badge.textContent = value.configured ? "Saved" : "Missing";
    badge.className = `settings-key-status ${value.configured ? "configured" : "missing"}`;
    status.textContent = value.configured ? "Saved; search not enabled yet." :
      writable ? "No key saved. Paste it above, then choose Save key locally." :
        "Key entry is available in the local macOS dashboard.";
  }
  async function read() {
    if (busy) return;
    const token = revision; let stale = false;
    clear(); busy = true; controls(); status.textContent = "Reading saved-key status…";
    try {
      const response = await fetch("/api/settings/search", { cache: "no-store" });
      if (!response.ok) throw new Error("Status unavailable");
      const metadata = await response.json();
      stale = token !== revision;
      if (stale) ready = false; else accept(metadata);
    } catch (_) {
      ready = false; stale = token !== revision;
      if (!stale) status.textContent = "Status unavailable. Refresh key status before saving.";
    } finally { busy = false; clear(); controls(); if (stale && !page.hidden) read(); }
  }
  async function store() {
    if (busy || !ready || !writable || uncertain || !field.value.trim()) return;
    const token = revision; let stale = false;
    let body = JSON.stringify({ api_key: field.value.trim() });
    clear(); busy = true; controls(); status.textContent = "Saving to macOS Keychain…";
    try {
      const pending = fetch("/api/settings/search", {
        method: "POST", headers: { "Content-Type": "application/json" }, body, cache: "no-store"
      });
      body = null;
      const response = await pending;
      if (!response.ok) throw new Error("Save not confirmed");
      const metadata = await response.json();
      stale = token !== revision;
      if (stale) { ready = false; uncertain = true; } else accept(metadata);
    } catch (_) {
      uncertain = true; stale = token !== revision;
      if (stale) ready = false;
      else status.textContent = "Save status is uncertain. The field was cleared. Refresh key status before another attempt.";
    } finally { body = null; busy = false; clear(); controls(); if (stale && !page.hidden) read(); }
  }
  function pageChanged() {
    if (page.hidden !== wasHidden) {
      wasHidden = page.hidden;
      if (page.hidden) { revision++; if (busy) ready = false; }
    }
    if (page.hidden) { clear(); controls(); }
    else if (!ready && !busy) read();
  }
  field.addEventListener("input", controls);
  field.addEventListener("keydown", event => {
    if (event.key === "Enter") { event.preventDefault(); event.stopPropagation(); store(); }
  });
  save.addEventListener("click", store);
  refresh.addEventListener("click", read);
  window.addEventListener("pagehide", () => { clear(); controls(); });
  window.addEventListener("hashchange", pageChanged);
  document.addEventListener("visibilitychange", () => { if (document.hidden) { clear(); controls(); } });
  document.getElementById("settings-form")?.addEventListener("submit", () => { clear(); controls(); });
  new MutationObserver(pageChanged).observe(page, { attributes: true, attributeFilter: ["hidden"] });
  controls(); pageChanged();
})();
