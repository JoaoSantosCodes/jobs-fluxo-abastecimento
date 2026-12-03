'use strict';
/* ── Jobs Fluxo Abastecimento People — DPSP ─────────────────────────────── */

const CSRF = { 'X-DPSP-Jobs': '1' };

const state = {
  incidents: [],
  tickets: {},      // incident_key → {id, url, title}
  opening: new Set(),
  theme: 'dark',
  refreshInterval: null,
};

// ── Utils ─────────────────────────────────────────────────────────────────────

function $(id) { return document.getElementById(id); }

function api(path, body) {
  if (body === undefined) return fetch(path).then(r => r.json());
  return fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...CSRF },
    body: JSON.stringify(body),
  }).then(r => r.json());
}

let _toastTimer = null;
function toast(msg, type = 'info', ms = 4000) {
  const el = $('toast');
  el.textContent = msg;
  el.className = `toast ${type}`;
  el.hidden = false;
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => { el.hidden = true; }, ms);
}

function copyText(text) {
  if (navigator.clipboard) {
    navigator.clipboard.writeText(text)
      .then(() => toast('Mensagem copiada!', 'ok'))
      .catch(() => _copyFallback(text));
  } else {
    _copyFallback(text);
  }
}
function _copyFallback(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.cssText = 'position:fixed;opacity:0';
  document.body.appendChild(ta);
  ta.focus(); ta.select();
  try { document.execCommand('copy'); toast('Mensagem copiada!', 'ok'); }
  catch { toast('Não foi possível copiar.', 'err'); }
  document.body.removeChild(ta);
}

function applyTheme(theme) {
  state.theme = theme;
  document.documentElement.setAttribute('data-theme', theme);
  $('btn-theme').textContent = theme === 'dark' ? '☀' : '🌙';
  localStorage.setItem('jobs_theme', theme);
}

function esc(str) {
  return String(str || '')
    .replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function truncate(str, n) {
  str = String(str || '');
  return str.length > n ? str.slice(0, n) + '…' : str;
}
function durClass(secs) {
  if (secs > 7200) return 'dur-high';
  if (secs > 3600) return 'dur-warn';
  return '';
}
function statusClass(s) {
  const u = (s || '').toUpperCase();
  if (u === 'FALHA') return 'status-falha';
  if (u === 'LENTO') return 'status-lento';
  if (u.includes('EXECU')) return 'status-execucao';
  return 'status-default';
}
function fmtSecs(secs) {
  secs = Math.max(0, Math.floor(secs || 0));
  if (secs < 60)   return secs + 's';
  if (secs < 3600) return Math.floor(secs/60) + 'min';
  const h = Math.floor(secs/3600), m = Math.floor((secs%3600)/60);
  return m ? h + 'h ' + String(m).padStart(2,'0') + 'm' : h + 'h';
}

// ── Status bar ────────────────────────────────────────────────────────────────

function setStatus(type, msg) {
  const dot = $('status-dot'), text = $('status-text');
  dot.className = 'status-dot' + (type === 'ok' ? ' ok' : type === 'err' ? ' err' : '');
  if (msg) text.textContent = msg;
  else if (type === 'loading') text.textContent = 'Atualizando…';
}

// ── Renderização de incidentes ────────────────────────────────────────────────

function renderIncidents(incidents) {
  const tbody = $('incident-tbody');
  tbody.innerHTML = '';
  const empty = $('empty-state');
  const wrap  = $('table-wrap');
  const count = $('incident-count');

  if (!incidents || !incidents.length) {
    empty.hidden = false; wrap.hidden = true;
    count.textContent = '0'; return;
  }
  empty.hidden = true; wrap.hidden = false;
  count.textContent = String(incidents.length);

  for (const inc of incidents) {
    const tr   = document.createElement('tr');
    const sev  = inc.severity || 0;
    const ikey = inc.incident_key || inc.event_id;
    const tkt  = state.tickets[ikey];

    const tdSev = document.createElement('td');
    tdSev.innerHTML = `<span class="sev-badge sev-${sev}">${esc(inc.severity_label || String(sev))}</span>`;

    const tdName = document.createElement('td');
    tdName.style.maxWidth = '300px';
    tdName.innerHTML = `<span title="${esc(inc.name)}">${esc(truncate(inc.name, 60))}</span>`;

    const tdHost = document.createElement('td');
    tdHost.textContent = inc.host || '—';
    tdHost.style.color = 'var(--text-muted)';

    const tdStatus = document.createElement('td');
    tdStatus.innerHTML = `<span class="status-badge ${statusClass(inc.status)}">${esc(inc.status || '—')}</span>`;

    const tdStart = document.createElement('td');
    tdStart.style.whiteSpace = 'nowrap';
    tdStart.textContent = inc.started_at || '—';

    const tdDur = document.createElement('td');
    tdDur.style.whiteSpace = 'nowrap';
    tdDur.innerHTML = `<span class="${durClass(inc.duration_secs||0)}">${esc(inc.duration||'—')}</span>`;

    const tdAct = document.createElement('td');
    const actWrap = document.createElement('div');
    actWrap.className = 'action-btns';

    const btnT = document.createElement('button');
    if (tkt) {
      _styleTicketOpened(btnT, tkt);
    } else if (state.opening.has(ikey)) {
      btnT.className = 'btn-ticket'; btnT.textContent = '⏳ Abrindo…'; btnT.disabled = true;
    } else {
      btnT.className = 'btn-ticket'; btnT.textContent = '🎫 Abrir Chamado';
      btnT.addEventListener('click', () => openTicket(inc, btnT, ikey));
    }
    actWrap.appendChild(btnT);

    const btnW = document.createElement('button');
    btnW.className = 'btn-wpp'; btnW.textContent = '📱 WhatsApp';
    btnW.addEventListener('click', () => openWhatsappModal(inc, tkt ? tkt.id : null));
    actWrap.appendChild(btnW);

    tdAct.appendChild(actWrap);
    tr.append(tdSev, tdName, tdHost, tdStatus, tdStart, tdDur, tdAct);
    tbody.appendChild(tr);
  }
}

function _styleTicketOpened(btn, tkt) {
  btn.className = 'btn-ticket opened';
  btn.textContent = `✅ #${tkt.id}`;
  btn.title = tkt.title || '';
  btn.disabled = false;
  const clone = btn.cloneNode(true);
  clone.addEventListener('click', () => window.open(tkt.url, '_blank'));
  if (btn.parentNode) btn.parentNode.replaceChild(clone, btn);
  return clone;
}

function updateKPIs(data) {
  const inc = data.incidents || [];
  $('kpi-total').textContent   = inc.length;
  $('kpi-crit').textContent    = inc.filter(i => i.severity >= 4).length;
  $('kpi-warn').textContent    = inc.filter(i => i.severity === 2 || i.severity === 3).length;
  $('kpi-updated').textContent = data.fetched_at || '—';
}

// ── Carregamento de incidentes ────────────────────────────────────────────────

async function loadIncidents(force = false) {
  setStatus('loading');
  try {
    const data = await api(`/api/incidents?force=${force ? 1 : 0}`);
    if (data.tickets) Object.assign(state.tickets, data.tickets);
    state.incidents = data.incidents || [];
    renderIncidents(state.incidents);
    updateKPIs(data);
    if (data.ok || data.incidents) {
      setStatus('ok', `${state.incidents.length} incidente(s) · ${data.cached ? 'cache' : 'ao vivo'}`);
    } else {
      setStatus('err', data.error || 'Erro');
      toast(data.error || 'Erro ao buscar incidentes', 'err');
    }
  } catch (err) {
    setStatus('err', 'Erro de conexão');
    toast('Erro: ' + err.message, 'err');
  }
}

function startAutoRefresh(seconds = 60) {
  if (state.refreshInterval) clearInterval(state.refreshInterval);
  state.refreshInterval = setInterval(() => loadIncidents(false), seconds * 1000);
}

// ── Abertura de chamado ───────────────────────────────────────────────────────

async function openTicket(incident, btn, ikey) {
  if (state.opening.has(ikey)) return;
  state.opening.add(ikey);
  btn.disabled = true; btn.textContent = '⏳ Abrindo…';
  try {
    const res = await api('/api/ticket/open', { incident });
    if (res.ok) {
      const tkt = { id: res.id, url: res.url, title: res.title };
      state.tickets[ikey] = tkt;
      _styleTicketOpened(btn, tkt);
      toast(res.duplicate ? `ℹ️ Chamado #${res.id} já estava aberto.` : `✅ Chamado #${res.id} aberto!`, 'ok', 6000);
      openWhatsappModal(incident, res.id, res.whatsapp);
    } else {
      toast('Falha: ' + (res.error || 'Erro desconhecido'), 'err');
      btn.disabled = false; btn.textContent = '🎫 Abrir Chamado';
    }
  } catch (err) {
    toast('Erro: ' + err.message, 'err');
    btn.disabled = false; btn.textContent = '🎫 Abrir Chamado';
  } finally {
    state.opening.delete(ikey);
  }
}

// ── Modal WhatsApp ────────────────────────────────────────────────────────────

function openWhatsappModal(incident, ticketId, preloadMsg) {
  const ta = $('whatsapp-text');
  if (preloadMsg) { ta.value = preloadMsg; }
  else {
    ta.value = 'Gerando…';
    api('/api/whatsapp/format', { incident, ticket_id: ticketId || null })
      .then(res => { ta.value = res.ok ? res.message : 'Erro: ' + res.error; })
      .catch(err => { ta.value = 'Erro: ' + err.message; });
  }
  $('modal-whatsapp').hidden = false;
}

// ── Modal Config ──────────────────────────────────────────────────────────────

function openConfigModal() {
  $('config-result').className = 'config-result';
  $('config-result').textContent = 'Clique em Testar para verificar a conexão.';
  $('modal-config').hidden = false;
}

async function testZabbix() {
  const el = $('config-result');
  el.className = 'config-result'; el.textContent = 'Testando Zabbix…';
  try {
    const r = await api('/api/config/test-zabbix', {});
    el.className = 'config-result ' + (r.ok ? 'ok' : 'err');
    el.textContent = r.ok ? '✅ ' + r.message : '❌ ' + r.error;
  } catch (err) { el.className = 'config-result err'; el.textContent = '❌ ' + err.message; }
}

async function testGlpi() {
  const el = $('config-result');
  el.className = 'config-result'; el.textContent = 'Testando GLPI…';
  try {
    const r = await api('/api/config/test-glpi', {});
    el.className = 'config-result ' + (r.ok ? 'ok' : 'err');
    el.textContent = r.ok ? '✅ ' + r.message : '❌ ' + r.error;
  } catch (err) { el.className = 'config-result err'; el.textContent = '❌ ' + err.message; }
}

// ── Histórico ─────────────────────────────────────────────────────────────────

async function loadHistory() {
  const period = $('hist-period').value;
  const job    = ($('hist-job').value    || '').trim();
  const status = ($('hist-status').value || '').trim();
  const params = new URLSearchParams({ period });
  if (job)    params.append('job',    job);
  if (status) params.append('status', status);
  try {
    const data = await api('/api/history?' + params);
    if (!data.ok) { toast(data.error || 'Erro', 'err'); return; }
    renderHistStats(data.stats);
    renderHistIncidents(data.incidents || []);
    renderHistTickets(data.tickets || []);
    const badge = $('hist-badge');
    if (badge) badge.textContent = String((data.incidents || []).length);
  } catch (err) { toast('Erro: ' + err.message, 'err'); }
}

function renderHistStats(s) {
  if (!s) return;
  $('hkpi-total').textContent  = s.total_incidents   ?? '—';
  $('hkpi-crit').textContent   = s.criticos          ?? '—';
  $('hkpi-jobs').textContent   = s.distinct_jobs     ?? '—';
  $('hkpi-tkts').textContent   = s.new_tickets       ?? '—';
  $('hkpi-avgdur').textContent = fmtSecs(s.avg_duration_secs ?? 0);
  const section = $('top-jobs-section');
  section.innerHTML = '';
  if (s.top_jobs && s.top_jobs.length) {
    const lbl = document.createElement('span');
    lbl.style.cssText = 'font-size:11px;color:var(--text-muted);font-weight:600;text-transform:uppercase;align-self:center';
    lbl.textContent = '🔝 Top:';
    section.appendChild(lbl);
    for (const j of s.top_jobs) {
      const pill = document.createElement('div');
      pill.className = 'top-job-pill';
      pill.innerHTML = esc(truncate(j.job, 40)) + ' <strong>' + j.count + 'x</strong>';
      section.appendChild(pill);
    }
  }
}

function renderHistIncidents(incidents) {
  const tbody = $('hist-inc-tbody');
  tbody.innerHTML = '';
  $('subtab-inc-count').textContent = String(incidents.length);
  if (!incidents.length) {
    tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:var(--text-muted);padding:24px">Nenhum registro encontrado.</td></tr>';
    return;
  }
  for (const r of incidents) {
    const tr  = document.createElement('tr');
    const sev = r.severity || 0;
    if (sev >= 4) tr.classList.add('row-crit');
    else if (sev === 3) tr.classList.add('row-warn');
    const glpi = r.ticket_id
      ? `<a class="glpi-link" href="${esc(r.ticket_url)}" target="_blank">#${r.ticket_id}</a>` : '—';
    tr.innerHTML =
      `<td style="white-space:nowrap;color:var(--text-muted)">${esc(r.recorded_at)}</td>` +
      `<td title="${esc(r.job_name)}">${esc(truncate(r.job_name,50))}</td>` +
      `<td style="color:var(--text-muted)">${esc(r.host)}</td>` +
      `<td><span class="sev-badge sev-${sev}">${esc(r.severity_label||String(sev))}</span></td>` +
      `<td><span class="status-badge ${statusClass(r.status)}">${esc(r.status)}</span></td>` +
      `<td style="white-space:nowrap">${esc(r.started_at)}</td>` +
      `<td class="${durClass(r.duration_secs||0)}">${esc(r.duration)}</td>` +
      `<td>${glpi}</td>`;
    tbody.appendChild(tr);
  }
}

function renderHistTickets(tickets) {
  const tbody = $('hist-tkt-tbody');
  tbody.innerHTML = '';
  $('subtab-tkt-count').textContent = String(tickets.length);
  if (!tickets.length) {
    tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);padding:24px">Nenhum chamado registrado.</td></tr>';
    return;
  }
  for (const r of tickets) {
    const tr  = document.createElement('tr');
    const dup = r.duplicate
      ? '<span class="dup-badge">Duplicado</span>'
      : '<span style="color:var(--green);font-size:11px;font-weight:700">Novo</span>';
    tr.innerHTML =
      `<td style="white-space:nowrap;color:var(--text-muted)">${esc(r.recorded_at)}</td>` +
      `<td title="${esc(r.job_name)}">${esc(truncate(r.job_name,50))}</td>` +
      `<td style="color:var(--text-muted)">${esc(r.host)}</td>` +
      `<td><a class="glpi-link" href="${esc(r.glpi_url)}" target="_blank">#${r.glpi_id}</a></td>` +
      `<td title="${esc(r.glpi_title)}">${esc(truncate(r.glpi_title,60))}</td>` +
      `<td>${dup}</td>`;
    tbody.appendChild(tr);
  }
}

// ── Init ──────────────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {

  // Tema
  applyTheme(localStorage.getItem('jobs_theme') || 'dark');

  // Carga inicial
  loadIncidents(true);
  startAutoRefresh(60);

  // Header
  $('btn-refresh').addEventListener('click', async () => {
    $('btn-refresh').disabled = true;
    await loadIncidents(true);
    $('btn-refresh').disabled = false;
  });
  $('btn-theme').addEventListener('click', () => applyTheme(state.theme === 'dark' ? 'light' : 'dark'));
  $('btn-config').addEventListener('click', openConfigModal);
  $('btn-whatsapp-all').addEventListener('click', async () => {
    try {
      const r = await api('/api/whatsapp/batch');
      if (r.ok) { copyText(r.message); toast('Resumo copiado!', 'ok'); }
    } catch (err) { toast('Erro: ' + err.message, 'err'); }
  });

  // Abas principais
  document.querySelectorAll('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.tab-panel').forEach(p => { p.hidden = true; });
      btn.classList.add('active');
      const target = document.getElementById(btn.dataset.tab);
      if (target) target.hidden = false;
      if (btn.dataset.tab === 'tab-history') loadHistory();
    });
  });

  // Sub-abas histórico
  document.querySelectorAll('.sub-tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.sub-tab-btn').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.subtab-panel').forEach(p => { p.hidden = true; });
      btn.classList.add('active');
      const target = document.getElementById(btn.dataset.subtab);
      if (target) target.hidden = false;
    });
  });

  // Modal config
  $('btn-close-config').addEventListener('click', () => { $('modal-config').hidden = true; });
  $('modal-config').addEventListener('click', e => { if (e.target === $('modal-config')) $('modal-config').hidden = true; });
  $('btn-test-zabbix').addEventListener('click', testZabbix);
  $('btn-test-glpi').addEventListener('click', testGlpi);

  // Modal WhatsApp
  $('btn-close-whatsapp').addEventListener('click', () => { $('modal-whatsapp').hidden = true; });
  $('modal-whatsapp').addEventListener('click', e => { if (e.target === $('modal-whatsapp')) $('modal-whatsapp').hidden = true; });
  $('btn-copy-whatsapp').addEventListener('click', () => copyText($('whatsapp-text').value));

  // Filtros histórico
  $('btn-hist-search').addEventListener('click', loadHistory);
  $('hist-period').addEventListener('change', loadHistory);

  // Exportações
  $('btn-exp-wpp').addEventListener('click', async () => {
    try {
      const r = await fetch('/api/report?period=' + $('hist-period').value + '&format=whatsapp');
      copyText(await r.text());
      toast('Relatório copiado!', 'ok');
    } catch (err) { toast('Erro: ' + err.message, 'err'); }
  });
  $('btn-exp-html').addEventListener('click', () => {
    window.open('/api/report?period=' + $('hist-period').value + '&format=html', '_blank');
  });
  $('btn-exp-csv').addEventListener('click', () => {
    const a = document.createElement('a');
    a.href = '/api/report?period=' + $('hist-period').value + '&format=csv&download=1';
    a.download = 'relatorio_jobs.csv';
    a.click();
  });
});
