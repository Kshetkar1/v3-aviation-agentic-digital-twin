/* Numeric-only local Codex log view; separate from project API billing. */
(() => {
  const root = document.getElementById('session-usage-panel');
  if (!root) return;
  const make = (tag, text) => { const n = document.createElement(tag); n.textContent = text; return n; };
  const number = value => Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString() : 'Unavailable';
  const title = make('h3', 'Codex conversation usage');
  const explanation = make('p', 'These are numeric events from the selected local conversation log. They are separate from the app’s API receipts and are not a dollar bill. Child agents and other chats are not included.');
  explanation.className = 'field-help';
  const refresh = make('button', 'Refresh conversation usage'); refresh.type = 'button'; refresh.className = 'text-button';
  const status = make('p', 'Not loaded'); status.setAttribute('role', 'status');
  const content = document.createElement('div');
  root.append(title, explanation, refresh, status, content);
  let loaded = false;
  async function load() {
    if (refresh.disabled) return;
    refresh.disabled = true; content.replaceChildren(); status.textContent = 'Reading numeric usage…';
    try {
      const response = await fetch('/api/session-usage');
      if (!response.ok) throw new Error('unavailable');
      const data = await response.json();
      loaded = true;
      const session = data.sessions?.[0];
      if (!session) { status.textContent = 'Conversation usage is unavailable. No missing value is counted as zero.'; return; }
      status.textContent = `Selected conversation log · last recorded ${session.updated_at || 'time unavailable'}`;
      const total = session.cumulative_tokens;
      content.append(make('p', `Logged cumulative tokens: ${number(total?.total_tokens)}. Input: ${number(total?.input_tokens)}; output: ${number(total?.output_tokens)}.`));
      content.append(make('p', `Cached input: ${number(total?.cached_input_tokens)} (already included in input). Reasoning: ${number(total?.reasoning_output_tokens)} (already included in output).`));
      const table = document.createElement('table'); table.className = 'data-table';
      const head = document.createElement('thead'); const row = document.createElement('tr');
      ['Recent logged interval', 'Input tokens', 'Output tokens', 'Total tokens'].forEach(t => row.append(make('th', t)));
      head.append(row); table.append(head);
      const body = document.createElement('tbody');
      (session.recent_intervals || []).slice(-5).forEach(item => {
        const tr = document.createElement('tr');
        [item.timestamp, number(item.tokens?.input_tokens), number(item.tokens?.output_tokens), number(item.tokens?.total_tokens)].forEach(t => tr.append(make('td', t)));
        body.append(tr);
      });
      table.append(body); content.append(table);
      content.append(make('p', 'Intervals are log updates, not verified individual tests. Dollar cost and billing origin are unavailable from this log.'));
    } catch (_) { status.textContent = 'Could not read conversation usage. Previous totals have been cleared.'; }
    finally { refresh.disabled = false; }
  }
  refresh.addEventListener('click', load);
  const page = document.getElementById('settings-page');
  const opened = () => { if (page && !page.hidden && !loaded && !refresh.disabled) load(); };
  if (page) new MutationObserver(opened).observe(page, {attributes:true, attributeFilter:['hidden']});
  opened();
  window.addEventListener('hashchange', () => { if (location.hash === '#settings') load(); });
  if (location.hash === '#settings') load();
})();
