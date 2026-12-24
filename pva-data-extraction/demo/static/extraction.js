/* Data Extraction app: overview, extraction matrix, agreement details, review queue,
   missing data and all documents, each in its own tab. Data: /api/matrix, /api/agreement, /api/documents. */
(function () {
  'use strict';

  const PAGE = 50;
  const state = {
    data: null, run: new URLSearchParams(location.search).get('run') || '', documents: null, detailKey: null,
    matrix: { q: '', cls: 'all', status: 'all', sort: { key: 'organization', dir: 1 }, page: 0 },
    review: { field: 'all', q: '', page: 0, status: 'open' },
    missing: { field: 'all', page: 0 },
    docs: { q: '', type: 'all', status: 'all', page: 0 },
  };

  const $ = (sel, root) => (root || document).querySelector(sel);
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fmt = (n) => (n == null ? '–' : Number(n).toLocaleString());
  const pct = (a, b) => (b ? Math.round((1000 * a) / b) / 10 : 0);
  const rowKey = (r) => r.contract_id + '|' + r.agreement.document_id;
  const text = (v) => (Array.isArray(v) ? v.join('; ') : v == null ? '' : String(v));

  const ICON = '<svg viewBox="0 0 16 18" aria-hidden="true"><path fill="currentColor" d="M2 0h8l4 4v12a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2V2a2 2 0 0 1 2-2zm7 1.5V5h3.5L9 1.5z" opacity=".18"/><path fill="none" stroke="currentColor" stroke-width="1.2" d="M2.6.6h6.9l3.9 3.9v11.3a1.6 1.6 0 0 1-1.6 1.6H2.6A1.6 1.6 0 0 1 1 15.8V2.2A1.6 1.6 0 0 1 2.6.6zM9.4.8v3.8h3.8"/><path stroke="currentColor" stroke-width="1.2" d="M4 9h6M4 11.5h6M4 14h4"/></svg>';
  const DOC_TYPES = {
    agreement: 'Agreement', mptl: 'Medicinal Products and Territories List', contact_lists: 'Contact List',
    supporting: 'Supporting Documents', summaries: 'Summary',
  };
  const DOC_CLASS = { agreement: 'agreement', mptl: 'mptl', contact_lists: 'contact', supporting: 'supporting', summaries: 'summary' };

  // ------------------------------------------------------------------ data

  async function getJSON(url) {
    const response = await fetch(url, { cache: 'no-store' });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || response.statusText);
    return body;
  }

  async function load() {
    try {
      state.data = await getJSON('/api/matrix' + (state.run ? '?run=' + encodeURIComponent(state.run) : ''));
    } catch (error) {
      // Results views need a finished run; the pipeline and system views still work.
      document.querySelectorAll('.panel:not(.frame)').forEach((p) => {
        p.innerHTML = `<div class="empty"><h3>No extraction results yet</h3><p>${esc(error.message)}</p>
          <p>See <code>docs/COMMANDS.md</code> to run the pipeline.</p></div>`;
      });
      $('#run-line').textContent = 'No finished run with a document register';
      return;
    }
    state.run = state.data.run.name;
    state.documents = null;
    state.accuracy = null;
    renderHeader();
    renderAll();
  }

  function renderHeader() {
    const run = state.data.run;
    const started = (run.started || '').replace('T', ' ').slice(0, 16);
    $('#run-line').textContent = `${run.library || run.source || ''} · run ${run.name} · ${started} UTC · ` +
      `${fmt(run.documents)} documents`;
    $('#run-select').innerHTML = state.data.runs.map((r) =>
      `<option value="${esc(r.name)}" ${r.name === run.name ? 'selected' : ''}>${esc(r.name)}</option>`).join('');
    const rows = state.data.rows;
    const decisions = state.data.reviews || {};
    $('#count-review').textContent = fmt(rows.reduce((n, r) =>
      n + r.needs_review.filter((f) => !decisions[rowKey(r) + '|' + f]).length, 0));
    $('#count-missing').textContent = fmt(rows.filter((r) => !r.complete).length);
  }

  function renderAll() {
    renderOverview(); renderMatrix(); renderFields(); renderDetail(); renderReview(); renderMissing();
    if (activeTab() === 'documents') renderDocuments();
    if (activeTab() === 'accuracy') renderAccuracy();
  }

  // ------------------------------------------------------------------ helpers

  function docButton(kind, docs) {
    const cls = 'doc ' + DOC_CLASS[kind];
    const list = Array.isArray(docs) ? docs : docs ? [docs] : [];
    if (!list.length) return `<span class="doc none" title="No ${esc(DOC_TYPES[kind])}">${ICON}</span>`;
    if (list.length === 1 && list[0].url) {
      return `<a class="${cls}" href="${esc(list[0].url)}" target="_blank" rel="noopener" title="${esc(list[0].name)}">${ICON}</a>`;
    }
    return `<button class="${cls}" data-pop="${kind}" title="${list.length} documents">${ICON}${list.length > 1 ? list.length : ''}</button>`;
  }

  function valueCell(cell, cls) {
    if (!cell || cell.value == null || (Array.isArray(cell.value) && !cell.value.length)) {
      return `<td class="${cls || ''}"><span class="missing" title="${esc(cell && cell.note || 'Not found')}">—</span></td>`;
    }
    const title = [`Source: ${cell.source || ''}`, cell.review ? 'Needs review' : 'Accepted',
      cell.note || '', cell.evidence ? 'Evidence: ' + cell.evidence : ''].filter(Boolean).join('\n');
    let shown = cell.display;
    if (cell.display === 'Multiple Countries') shown = `<span class="badge mute">Multiple Countries (${cell.value.length})</span>`;
    else shown = esc(shown);
    return `<td class="cell ${cls || ''}" title="${esc(title)}">${shown}${cell.review ? '<i class="flag"></i>' : ''}</td>`;
  }

  function classBadge(cls) {
    if (!cls) return '';
    return `<span class="badge ${cls.toLowerCase() === 'ctsrp' ? 'ctsrp' : 'pva'}">${esc(cls)}</span>`;
  }

  function pager(total, page, onPage) {
    const pages = Math.max(1, Math.ceil(total / PAGE));
    const id = 'p' + Math.random().toString(36).slice(2);
    setTimeout(() => {
      const root = document.getElementById(id);
      if (!root) return;
      root.querySelector('[data-p=prev]').onclick = () => onPage(Math.max(0, page - 1));
      root.querySelector('[data-p=next]').onclick = () => onPage(Math.min(pages - 1, page + 1));
    });
    return `<div class="pager" id="${id}"><span>Page ${page + 1} of ${pages}</span>
      <button data-p="prev" ${page === 0 ? 'disabled' : ''}>‹ Previous</button>
      <button data-p="next" ${page >= pages - 1 ? 'disabled' : ''}>Next ›</button></div>`;
  }

  function search(row, q) {
    if (!q) return true;
    const hay = [row.agreement.name, row.contract_id, row.class,
      ...state.data.fields.map((f) => text(row[f.key].display) + ' ' + text(row[f.key].value))].join(' ').toLowerCase();
    return q.toLowerCase().split(/\s+/).every((t) => hay.includes(t));
  }

  function csvDownload(name, header, rows) {
    const quote = (v) => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
    const body = [header, ...rows].map((r) => r.map(quote).join(',')).join('\r\n');
    const blob = new Blob(['\ufeff' + body], { type: 'text/csv;charset=utf-8' });
    const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(blob), download: name });
    document.body.appendChild(a); a.click(); a.remove();
  }

  // ------------------------------------------------------------------ overview

  function renderOverview() {
    const { coverage, rows, run } = state.data;
    const counts = run.status_counts || {};
    const reviewCells = rows.reduce((n, r) => n + r.needs_review.length, 0);
    const totalCells = rows.length * state.data.fields.length;
    const filledCells = state.data.fields.reduce((n, f) => n + coverage.fields[f.key].filled, 0);
    const pva = rows.filter((r) => (r.class || '').toUpperCase() === 'PVA').length;
    const bars = state.data.fields.map((f) => {
      const c = coverage.fields[f.key];
      const ok = c.accepted, review = c.needs_review, missing = c.missing, total = coverage.agreements;
      return `<div class="bar-row" data-field="${f.key}" title="Open the matrix filtered on missing ${esc(f.label)}">
        <div class="bar-label">${esc(f.label)}</div>
        <div class="bar"><span class="s-ok" style="width:${pct(ok, total)}%"></span><span class="s-review" style="width:${pct(review, total)}%"></span></div>
        <div class="bar-num"><b>${pct(c.filled, total)}%</b> · ${fmt(c.filled)}/${fmt(total)}${missing ? ` · ${fmt(missing)} missing` : ''}</div></div>`;
    }).join('');
    const sources = {};
    state.data.fields.forEach((f) => Object.entries(coverage.fields[f.key].sources).forEach(([s, n]) => {
      sources[s] = (sources[s] || 0) + n;
    }));
    const sourceRows = Object.entries(sources).sort((a, b) => b[1] - a[1])
      .map(([s, n]) => `<tr><td>${esc(s || 'unknown')}</td><td>${fmt(n)}</td></tr>`).join('');
    const statusRows = Object.entries(counts).sort((a, b) => b[1] - a[1])
      .map(([s, n]) => `<tr><td>${esc(s.replace(/_/g, ' '))}</td><td>${fmt(n)}</td></tr>`).join('');

    $('#tab-overview').innerHTML = `
      <div class="grid kpis">
        <div class="card kpi accent"><div class="label">Agreements (register)</div><div class="value">${fmt(rows.length)}</div>
          <div class="hint">${fmt(pva)} PVA/SDEA · ${fmt(rows.length - pva)} CTSRP</div></div>
        <div class="card kpi ok"><div class="label">Matrix cells filled</div><div class="value">${pct(filledCells, totalCells)}%</div>
          <div class="hint">${fmt(filledCells)} of ${fmt(totalCells)} cells</div></div>
        <div class="card kpi"><div class="label">Complete rows</div><div class="value">${fmt(coverage.complete_rows)}</div>
          <div class="hint">all six fields filled (${pct(coverage.complete_rows, rows.length)}%)</div></div>
        <div class="card kpi warn"><div class="label">Values to review</div><div class="value">${fmt(reviewCells)}</div>
          <div class="hint">inferred, OCR or from a related document</div></div>
        <div class="card kpi"><div class="label">Documents processed</div><div class="value">${fmt(counts.processed)}</div>
          <div class="hint">of ${fmt(run.documents)} in the run</div></div>
      </div>
      <div class="grid two">
        <div class="card"><h2>Field coverage — agreements</h2>
          <p class="sub">The minimum data set of the system. Click a field to see the agreements where it is missing.</p>
          <div class="bars">${bars}</div>
          <div class="legend"><span><i style="background:#22a06b"></i>Accepted (stated in the agreement)</span>
            <span><i style="background:#f5a524"></i>Filled, needs review</span><span><i style="background:#eef1f6;border:1px solid #d5dbe5"></i>Missing</span></div>
        </div>
        <div class="grid">
          <div class="card"><h2>Where values come from</h2><p class="sub">All six fields, all agreements</p>
            <table class="mini">${sourceRows}</table></div>
          <div class="card"><h2>Run status</h2><p class="sub">All documents of the run</p>
            <table class="mini">${statusRows}</table></div>
        </div>
      </div>
      <p class="note">Values are extracted by rules from the documents; “needs review” values must be confirmed before they update the system.
        Run <code>${esc(run.name)}</code>${run.code ? ', code ' + esc(run.code.slice(0, 10)) : ''}.</p>`;
    $('#tab-overview').querySelectorAll('.bar-row').forEach((el) => {
      el.onclick = () => { state.missing.field = el.dataset.field; state.missing.page = 0; renderMissing(); showTab('missing'); };
    });
  }

  // ------------------------------------------------------------------ matrix

  function matrixRows() {
    const m = state.matrix;
    let rows = state.data.rows.filter((r) => search(r, m.q));
    if (m.cls !== 'all') rows = rows.filter((r) => (r.class || '').toUpperCase() === m.cls);
    if (m.status === 'incomplete') rows = rows.filter((r) => !r.complete);
    if (m.status === 'review') rows = rows.filter((r) => r.needs_review.length);
    if (m.status === 'complete') rows = rows.filter((r) => r.complete);
    const { key, dir } = m.sort;
    const val = (r) => {
      if (key === 'agreement') return r.agreement.name || '';
      if (key === 'effective_date') return text(r.effective_date.value);
      if (key === 'version') return parseFloat(r.version.display) || 0;
      return (r[key] && r[key].display || '').toLowerCase();
    };
    return rows.slice().sort((a, b) => {
      const x = val(a), y = val(b);
      if (x === y) return 0;
      if (x === '' || x === 0) return 1;
      if (y === '' || y === 0) return -1;
      return (x > y ? 1 : -1) * dir;
    });
  }

  function renderMatrix() {
    const m = state.matrix;
    const rows = matrixRows();
    const page = Math.min(m.page, Math.max(0, Math.ceil(rows.length / PAGE) - 1));
    const head = (key, label, cls) => {
      const arrow = m.sort.key === key ? `<span class="arrow">${m.sort.dir > 0 ? '▲' : '▼'}</span>` : '';
      return `<th data-sort="${key}" class="${cls || ''}">${label} ${arrow}</th>`;
    };
    const body = rows.slice(page * PAGE, page * PAGE + PAGE).map((r) => `
      <tr class="clickable" data-key="${esc(rowKey(r))}">
        <td class="agr">${docButton('agreement', r.agreement)}<span class="agr-name" title="${esc(r.agreement.name)}">${esc(r.agreement.name)}</span></td>
        <td class="center">${docButton('mptl', r.mptl)}</td>
        <td class="center">${docButton('contact_lists', r.contact_lists)}</td>
        <td class="center">${docButton('supporting', r.supporting)}</td>
        ${valueCell(r.organization, 'org')}
        ${valueCell(r.type, 'nowrap')}
        ${valueCell(r.version, 'nowrap')}
        ${valueCell(r.effective_date, 'nowrap')}
        ${valueCell(r.products, 'products')}
        ${valueCell(r.countries)}
        <td class="center">${docButton('summaries', r.summaries)}</td>
      </tr>`).join('');
    const seg = (name, options) => `<div class="seg" data-seg="${name}">${options.map(([v, l]) =>
      `<button data-v="${v}" class="${m[name] === v ? 'on' : ''}">${l}</button>`).join('')}</div>`;

    $('#tab-matrix').innerHTML = `
      <div class="toolbar">
        <input type="search" id="m-q" placeholder="Search organization, product, country, file…" value="${esc(m.q)}">
        ${seg('cls', [['all', 'All'], ['PVA', 'PVA / SDEA'], ['CTSRP', 'CTSRP']])}
        ${seg('status', [['all', 'All rows'], ['complete', 'Complete'], ['incomplete', 'Incomplete'], ['review', 'Needs review']])}
        <span class="spacer"></span>
        <span class="result-count">${fmt(rows.length)} agreements</span>
        <button class="btn primary" id="m-csv">Export CSV</button>
      </div>
      <div class="table-wrap"><table class="data">
        <thead><tr>
          ${head('agreement', 'Agreement')}<th class="center nosort">Medicinal Products<br>and Territories List</th>
          <th class="center nosort">Contact List</th><th class="center nosort">Supporting<br>Documents</th>
          ${head('organization', 'Organization')}${head('type', 'Type')}${head('version', 'Version')}
          ${head('effective_date', 'Effective Date')}${head('products', 'Products')}${head('countries', 'Countries (of Third Party)')}
          <th class="center nosort">Summary</th>
        </tr></thead>
        <tbody>${body || '<tr><td colspan="11" class="empty">No agreements match these filters</td></tr>'}</tbody>
      </table></div>
      ${pager(rows.length, page, (p) => { m.page = p; renderMatrix(); })}
      <p class="note"><i class="flag"></i> needs review · — not found (hover for the reason) · hover a value for its source and evidence · click a row for all extracted fields.</p>`;

    const q = $('#m-q');
    q.oninput = debounce(() => { m.q = q.value; m.page = 0; renderMatrix(); $('#m-q').focus(); placeCaret($('#m-q')); }, 250);
    $('#tab-matrix').querySelectorAll('[data-seg]').forEach((segEl) => segEl.querySelectorAll('button').forEach((b) => {
      b.onclick = () => { m[segEl.dataset.seg] = b.dataset.v; m.page = 0; renderMatrix(); };
    }));
    $('#tab-matrix').querySelectorAll('th[data-sort]').forEach((th) => {
      th.onclick = () => {
        const key = th.dataset.sort;
        m.sort = { key, dir: m.sort.key === key ? -m.sort.dir : 1 };
        renderMatrix();
      };
    });
    bindRows($('#tab-matrix'));
    $('#m-csv').onclick = () => exportMatrix(rows);
  }

  function exportMatrix(rows) {
    const names = (docs) => (docs || []).map((d) => d.name).join('; ');
    const header = ['ContractID', 'Class', 'Agreement', 'Agreement URL', 'Medicinal Products and Territories List',
      'Contact List', 'Supporting Documents', 'Summary', ...state.data.fields.map((f) => f.label),
      ...state.data.fields.map((f) => f.label + ' - source'), 'Needs review'];
    csvDownload(`extraction_matrix_${state.run}.csv`, header, rows.map((r) => [
      r.contract_id, r.class, r.agreement.name, r.agreement.url, names(r.mptl), names(r.contact_lists),
      names(r.supporting), names(r.summaries),
      ...state.data.fields.map((f) => Array.isArray(r[f.key].value) ? r[f.key].value.join('; ') : r[f.key].display),
      ...state.data.fields.map((f) => r[f.key].source || ''), r.needs_review.join('; ')]));
  }

  function bindRows(root) {
    root.querySelectorAll('tr[data-key]').forEach((tr) => {
      tr.onclick = (event) => {
        if (event.target.closest('a,button')) return;
        openDetail(tr.dataset.key);
      };
    });
    root.querySelectorAll('button[data-pop]').forEach((button) => {
      button.onclick = (event) => {
        event.stopPropagation();
        const row = state.data.rows.find((r) => rowKey(r) === button.closest('tr').dataset.key);
        showPopover(button, DOC_TYPES[button.dataset.pop], row[button.dataset.pop]);
      };
    });
  }

  function showPopover(anchor, title, docs) {
    const pop = $('#popover');
    pop.innerHTML = `<h4>${esc(title)} (${docs.length})</h4><ul>${docs.map((d) => `<li>${d.url
      ? `<a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.name)}</a>` : esc(d.name)}
      ${d.family ? `<span class="src">${esc(d.family.replace(/_/g, ' ').toLowerCase())}</span>` : ''}</li>`).join('')}</ul>`;
    pop.hidden = false;
    const rect = anchor.getBoundingClientRect();
    pop.style.top = (window.scrollY + rect.bottom + 6) + 'px';
    pop.style.left = Math.max(10, Math.min(window.scrollX + rect.left - 20, window.scrollX + innerWidth - 480)) + 'px';
  }
  document.addEventListener('click', (e) => { if (!e.target.closest('#popover')) $('#popover').hidden = true; });

  // ------------------------------------------------------------------ detail

  async function openDetail(key) {
    state.detailKey = key;
    showTab('detail');
    await renderDetail();
  }

  async function renderDetail() {
    const panel = $('#tab-detail');
    if (!state.detailKey) {
      panel.innerHTML = `<div class="empty"><h3>Select an agreement</h3><p>Click a row in the Extraction Matrix, Review Queue or Missing Data tab.</p></div>`;
      return;
    }
    panel.innerHTML = '<div class="empty">Loading…</div>';
    let detail;
    try {
      detail = await getJSON(`/api/agreement?run=${encodeURIComponent(state.run)}&key=${encodeURIComponent(state.detailKey)}`);
    } catch (error) {
      panel.innerHTML = `<div class="empty"><h3>Agreement not available</h3><p>${esc(error.message)}</p></div>`;
      return;
    }
    const r = detail.row;
    const links = Object.keys(DOC_TYPES).flatMap((kind) => (Array.isArray(r[kind]) ? r[kind] : [r[kind]]).filter(Boolean)
      .map((d) => `<a href="${esc(d.url || '#')}" target="_blank" rel="noopener" title="${esc(d.name)}">${esc(DOC_TYPES[kind])}: ${esc((d.name || '').slice(0, 60))}</a>`)).join('');
    const list = (v) => (Array.isArray(v) ? v.map(String) : v == null || v === '' ? [] : [String(v)]);
    const short = (items, n = 4) => {
      if (!items.length) return '<span class="missing">—</span>';
      const more = items.length > n ? ` <span class="more">+${items.length - n} more</span>` : '';
      return `<span title="${esc(items.join(', '))}">${esc(items.slice(0, n).join(', '))}</span>${more}`;
    };
    const checkBadge = (s) => !s ? '' : `<span class="badge ${s === 'match' ? 'ok' : s === 'missing' || s === 'mismatch'
      || s === 'differs' ? 'bad' : s === 'not_registered' ? 'mute' : 'warn'}">${esc(s.replace(/_/g, ' '))}</span>`;
    const reg = r.registered || {};
    const system = {
      organization: [list(reg.organization), reg.organization_check],
      type: [list(reg.type), null],
      version: [list(reg.version), null],
      products: [list((r.products_registered || {}).value), r.products_check],
      countries: [list((r.countries_registered || {}).value), r.countries_check],
    };
    const cards = state.data.fields.map((f) => {
      const c = r[f.key];
      const has = c.value != null && !(Array.isArray(c.value) && !c.value.length);
      const [sys, check] = system[f.key] || [[], null];
      const now = r[f.key + '_current'];
      return `<tr class="${has ? (c.review ? 'row-review' : '') : 'row-missing'}">
        <td><b>${esc(f.label)}</b></td>
        <td title="${esc(c.evidence || c.note || '')}">${has ? short(list(f.key === 'countries' || f.key === 'products' ? c.value : c.display), 6)
          : `<span class="missing">${esc(c.note || 'Not found')}</span>`}</td>
        <td>${has ? `<span title="${esc(c.note || '')}">${esc(c.source || '')}</span>` : ''}</td>
        <td>${has ? (c.review ? '<span class="badge warn">review</span>' : '<span class="badge ok">accepted</span>') : '<span class="badge mute">missing</span>'}</td>
        <td>${short(sys, 6)}</td><td>${checkBadge(check)}</td>
        <td>${now && now.value ? `<span title="${esc(now.source || '')}">${short(list(now.value), 6)}</span>` : ''}</td></tr>`;
    }).join('');
    const statusBadge = (s) => s === 'accepted' ? '<span class="badge ok">accepted</span>'
      : s === 'review_required' ? '<span class="badge warn">review</span>' : '<span class="badge mute">missing</span>';
    const fieldRows = detail.fields.map((f) => `<tr>
      <td><b>${esc(f.label)}</b>${f.required ? ' <span class="badge mute">required</span>' : ''}</td>
      <td title="${esc(f.note || '')}">${f.value == null ? '<span class="missing">—</span>' : short(list(f.value), 3)}</td>
      <td title="${esc((f.value_type || '') + (f.confidence ? ' · ' + f.confidence : ''))}">${statusBadge(f.review_status)}</td>
      <td title="${esc(f.method || '')}">${esc(f.source || '')}</td>
      <td class="ev" title="${esc(f.evidence || '')}">${esc(f.evidence || '')}</td></tr>`).join('');
    const tm = detail.template_match || {};
    panel.innerHTML = `
      <div class="card">
        <div class="detail-head">
          <div><h2>${esc(r.organization.display || r.agreement.name)}</h2>
            <div class="meta">${classBadge(r.class)} &nbsp;Contract ${esc(r.contract_id)} · DocumentID ${esc(r.agreement.document_id)} ·
              ${esc(r.agreement.name)}</div>
            <div class="meta">Template: ${esc(tm.best_template || '—')} <span class="badge mute">${esc((tm.status || '').replace(/_/g, ' ').toLowerCase())}</span>
              ${detail.processing && detail.processing.extraction_method ? ' · text: ' + esc(detail.processing.extraction_method) : ''}</div>
            ${r.note ? `<div class="meta">${esc(r.note)}</div>` : ''}</div>
          <button class="btn" id="d-back">← Back to matrix</button>
        </div>
        <div class="doc-links">${links}</div>
      </div>
      <div class="table-wrap xl" style="margin:12px 0"><table class="data xl"><thead><tr><th class="nosort">Field</th>
        <th class="nosort">Extracted (as of agreement date)</th><th class="nosort">Source</th><th class="nosort">Status</th>
        <th class="nosort">Registered in system</th><th class="nosort">Check</th><th class="nosort">Current scope (latest MPTL)</th>
        </tr></thead><tbody>${cards}</tbody></table></div>
      <h3 class="xl-title">All extracted fields</h3>
      <div class="table-wrap xl"><table class="data xl">
        <thead><tr><th class="nosort">Field</th><th class="nosort">Extracted value</th><th class="nosort">Status</th>
          <th class="nosort">Source / method</th><th class="nosort">Evidence</th></tr></thead>
        <tbody>${fieldRows}</tbody></table></div>`;
    $('#d-back').onclick = () => showTab('matrix');
  }

  // ------------------------------------------------------------------ all fields

  const ALL_FIELDS = [
    ['third_party_type', 'Third Party Type'], ['third_party_category', 'Third Party Category'],
    ['country_territory', 'Country / Territory'], ['nature_of_relationship', 'Nature of Relationship'],
    ['therapeutic_area', 'Therapeutic Area'], ['service_line_category', 'Service Line Category'],
    ['type_of_document', 'Type of Document'], ['main_business_agreement', 'Main Business Agreement'],
    ['organization', 'Organization'], ['protocol', 'Protocol'], ['effective_date', 'Effective Date'],
    ['products', 'Products'], ['active_ingredients', 'Active Ingredients'], ['agreement_title', 'Agreement Title'],
    ['contractual_obligations', 'Obligations'], ['safety_reporting_timelines', 'Safety Reporting Timelines'],
    ['termination_conditions', 'Termination Conditions'], ['regulatory_responsibilities', 'Regulatory Responsibilities'],
    ['financial_terms', 'Financial Terms'],
  ];
  const LONG = new Set(['contractual_obligations', 'safety_reporting_timelines', 'termination_conditions',
    'regulatory_responsibilities', 'products', 'active_ingredients', 'organization', 'main_business_agreement']);

  function renderFields() {
    const st = state.fieldsTab || (state.fieldsTab = { q: '', cls: 'all', page: 0 });
    let rows = state.data.rows.filter((r) => search(r, st.q) || (st.q && r.agreement.name.toLowerCase().includes(st.q.toLowerCase())));
    if (st.cls !== 'all') rows = rows.filter((r) => (r.class || '').toUpperCase() === st.cls);
    const page = Math.min(st.page, Math.max(0, Math.ceil(rows.length / PAGE) - 1));
    const filled = (k) => state.data.rows.filter((r) => r.required && r.required[k] && r.required[k].value != null).length;
    const cellHtml = (c, k) => {
      if (!c || c.value == null || (Array.isArray(c.value) && !c.value.length)) {
        return `<td class="${LONG.has(k) ? 'long' : ''}"><span class="missing" title="${esc(c && c.note || 'Not found')}">—</span></td>`;
      }
      const list = Array.isArray(c.value) ? c.value : [c.value];
      const shown = LONG.has(k) && list.length > 1
        ? `<div class="clip">${list.map((v) => '• ' + esc(v)).join('<br>')}</div>${list.length > 3 ? `<span class="src">${list.length} items</span>` : ''}`
        : esc(c.display);
      const title = [`Source: ${c.source || ''}`, c.review ? 'Needs review' : 'Accepted', c.note || ''].filter(Boolean).join('\n');
      return `<td class="${LONG.has(k) ? 'long' : ''}" title="${esc(title)}">${shown}${c.review ? '<i class="flag"></i>' : ''}</td>`;
    };
    const body = rows.slice(page * PAGE, page * PAGE + PAGE).map((r) => `
      <tr class="clickable" data-key="${esc(rowKey(r))}">
        <td class="agr">${docButton('agreement', r.agreement)}<span class="agr-name">${esc(r.agreement.name)}</span>
          <span class="src">${classBadge(r.class)} Contract ${esc(r.contract_id)}</span></td>
        ${ALL_FIELDS.map(([k]) => cellHtml((r.required || {})[k], k)).join('')}</tr>`).join('');
    $('#tab-fields').innerHTML = `
      <div class="card" style="margin-bottom:14px"><h2>All extracted fields — one row per agreement</h2>
        <p class="sub">Every required field (Third Party Type … Products) plus obligations, timelines, termination and regulatory
          responsibilities, read from the agreement text. Coverage: ${ALL_FIELDS.slice(0, 12).map(([k, l]) =>
          `${esc(l)} ${fmt(filled(k))}`).join(' · ')} (of ${fmt(state.data.rows.length)}).</p>
        <div class="toolbar" style="margin:0">
          <input type="search" id="f-q" placeholder="Search agreement, organization, product…" value="${esc(st.q)}">
          <div class="seg" data-seg="cls">${[['all', 'All'], ['PVA', 'PVA / SDEA'], ['CTSRP', 'CTSRP']].map(([v, l]) =>
            `<button data-v="${v}" class="${st.cls === v ? 'on' : ''}">${l}</button>`).join('')}</div>
          <span class="spacer"></span><span class="result-count">${fmt(rows.length)} agreements</span>
          <button class="btn primary" id="f-csv">Export CSV</button></div></div>
      <div class="table-wrap"><table class="data"><thead><tr><th class="nosort">Agreement</th>
        ${ALL_FIELDS.map(([, l]) => `<th class="nosort">${esc(l)}</th>`).join('')}</tr></thead>
        <tbody>${body || '<tr><td colspan="20" class="empty">No agreements match</td></tr>'}</tbody></table></div>
      ${pager(rows.length, page, (p) => { st.page = p; renderFields(); })}`;
    const q = $('#f-q');
    q.oninput = debounce(() => { st.q = q.value; st.page = 0; renderFields(); $('#f-q').focus(); placeCaret($('#f-q')); }, 250);
    $('#tab-fields').querySelectorAll('[data-seg=cls] button').forEach((b) => {
      b.onclick = () => { st.cls = b.dataset.v; st.page = 0; renderFields(); };
    });
    $('#f-csv').onclick = () => csvDownload(`extraction_all_fields_${state.run}.csv`,
      ['ContractID', 'Class', 'Agreement', 'Agreement URL', ...ALL_FIELDS.map(([, l]) => l)],
      rows.map((r) => [r.contract_id, r.class, r.agreement.name, r.agreement.url,
        ...ALL_FIELDS.map(([k]) => { const c = (r.required || {})[k]; return c && c.value != null ? text(c.value) : ''; })]));
    bindRows($('#tab-fields'));
  }

  // ------------------------------------------------------------------ review queue

  function renderReview() {
    const st = state.review;
    const decisions = state.data.reviews || (state.data.reviews = {});
    const reviewKey = (r, f) => rowKey(r) + '|' + f;
    const all = [];
    state.data.rows.forEach((r) => r.needs_review.forEach((f) => all.push({ r, f, c: r[f], ok: !!decisions[reviewKey(r, f)] })));
    const approvedCount = all.filter((i) => i.ok).length;
    const items = st.status === 'all' ? all : all.filter((i) => i.ok === (st.status === 'approved'));
    const byField = {};
    items.forEach((i) => { byField[i.f] = (byField[i.f] || 0) + 1; });
    let shown = st.field === 'all' ? items : items.filter((i) => i.f === st.field);
    if (st.q) shown = shown.filter((i) => search(i.r, st.q));
    const page = Math.min(st.page, Math.max(0, Math.ceil(shown.length / PAGE) - 1));
    const label = (k) => (state.data.fields.find((f) => f.key === k) || {}).label || k;
    const chips = [['all', 'All fields', items.length], ...state.data.fields.map((f) => [f.key, f.label, byField[f.key] || 0])]
      .map(([k, l, n]) => `<button class="chip ${st.field === k ? 'on' : ''}" data-f="${k}">${esc(l)}<b>${fmt(n)}</b></button>`).join('');
    const statusSeg = [['open', 'To review', all.length - approvedCount], ['approved', 'Approved', approvedCount], ['all', 'All', all.length]]
      .map(([v, l, n]) => `<button class="${st.status === v ? 'on' : ''}" data-status="${v}">${l} ${fmt(n)}</button>`).join('');
    const body = shown.slice(page * PAGE, page * PAGE + PAGE).map(({ r, f, c, ok }) => `
      <tr class="clickable${ok ? ' approved' : ''}" data-key="${esc(rowKey(r))}">
        <td class="org">${esc(r.organization.display || '—')}<span class="src">${esc(r.agreement.name)}</span></td>
        <td>${esc(label(f))}</td>
        <td>${esc(c.display)}</td>
        <td>${esc(c.source || '')}${c.note ? `<span class="src">${esc(c.note)}</span>` : ''}</td>
        <td>${c.evidence ? `<div class="evidence">${esc(c.evidence)}</div>` : ''}</td>
        <td class="center">${docButton('agreement', r.agreement)}</td>
        <td class="center">${ok
          ? `<span class="badge ok">✓ Approved</span><br><button class="link-btn" data-review="${esc(reviewKey(r, f))}" data-set="open">Undo</button>`
          : `<button class="ok-btn" data-review="${esc(reviewKey(r, f))}" data-set="approved" title="The value is correct">✓ OK</button>`}</td></tr>`).join('');
    $('#tab-review').innerHTML = `
      <div class="card" style="margin-bottom:14px"><h2>Review queue</h2>
        <p class="sub">Values that were inferred (e.g. from the file name or a related document), read with OCR, or are not stated
          explicitly. Check each against the document and press <b>OK</b> when it is correct; decisions are saved with the run.</p>
        <div class="seg" style="margin-bottom:10px">${statusSeg}</div>
        <div class="chips">${chips}</div>
        <div class="toolbar" style="margin:0"><input type="search" id="r-q" placeholder="Search…" value="${esc(st.q)}">
          <span class="spacer"></span><span class="result-count">${fmt(shown.length)} values</span></div></div>
      <div class="table-wrap"><table class="data"><thead><tr><th class="nosort">Agreement</th><th class="nosort">Field</th>
        <th class="nosort">Value</th><th class="nosort">Source</th><th class="nosort">Evidence</th><th class="nosort center">Open</th>
        <th class="nosort center">Review</th></tr></thead>
        <tbody>${body || '<tr><td colspan="7" class="empty">Nothing to review</td></tr>'}</tbody></table></div>
      ${pager(shown.length, page, (p) => { st.page = p; renderReview(); })}`;
    $('#tab-review').querySelectorAll('.chip').forEach((c) => { c.onclick = () => { st.field = c.dataset.f; st.page = 0; renderReview(); }; });
    $('#tab-review').querySelectorAll('[data-status]').forEach((b) => {
      b.onclick = () => { st.status = b.dataset.status; st.page = 0; renderReview(); };
    });
    $('#tab-review').querySelectorAll('[data-review]').forEach((b) => {
      b.onclick = async (event) => {
        event.stopPropagation();
        b.disabled = true;
        try {
          const response = await fetch('/api/review', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'extraction-dashboard' },
            body: JSON.stringify({ run: state.run, key: b.dataset.review, status: b.dataset.set }),
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || response.statusText);
          state.data.reviews = result.decisions;
          renderHeader();
          renderReview();
        } catch (error) {
          b.disabled = false;
          alert('Review decision not saved: ' + error.message);
        }
      };
    });
    const q = $('#r-q');
    q.oninput = debounce(() => { st.q = q.value; st.page = 0; renderReview(); $('#r-q').focus(); placeCaret($('#r-q')); }, 250);
    bindRows($('#tab-review'));
  }

  // ------------------------------------------------------------------ missing data

  function renderMissing() {
    const st = state.missing;
    const fields = state.data.fields;
    const missingOf = (r) => fields.filter((f) => r[f.key].value == null || (Array.isArray(r[f.key].value) && !r[f.key].value.length));
    let rows = state.data.rows.filter((r) => missingOf(r).length);
    if (st.field !== 'all') rows = rows.filter((r) => missingOf(r).some((f) => f.key === st.field));
    const page = Math.min(st.page, Math.max(0, Math.ceil(rows.length / PAGE) - 1));
    const chips = [['all', 'Any field', state.data.rows.filter((r) => !r.complete).length],
      ...fields.map((f) => [f.key, f.label, state.data.coverage.fields[f.key].missing])]
      .map(([k, l, n]) => `<button class="chip ${st.field === k ? 'on' : ''}" data-f="${k}">${esc(l)}<b>${fmt(n)}</b></button>`).join('');
    const body = rows.slice(page * PAGE, page * PAGE + PAGE).map((r) => `
      <tr class="clickable" data-key="${esc(rowKey(r))}">
        <td class="org">${esc(r.organization.display || '—')}<span class="src">${esc(r.agreement.name)}</span></td>
        <td>${classBadge(r.class)}</td>
        <td>${missingOf(r).map((f) => `<span class="badge bad" title="${esc(r[f.key].note || '')}">${esc(f.label)}</span>`).join(' ')}</td>
        <td>${missingOf(r).map((f) => `<div class="src">${esc(f.label)}: ${esc(r[f.key].note || 'not found')}</div>`).join('')}
          ${r.note ? `<div class="src">${esc(r.note)}</div>` : ''}</td>
        <td class="center">${docButton('agreement', r.agreement)}</td></tr>`).join('');
    $('#tab-missing').innerHTML = `
      <div class="card" style="margin-bottom:14px"><h2>Missing data</h2>
        <p class="sub">Agreements where a matrix field could not be found in the agreement, its file name or the other documents of
          the same contract. Typical reasons: termination letters (no version), studies whose countries are only in an ACRD that is
          not in the repository, scanned pages without readable text.</p>
        <div class="chips">${chips}</div></div>
      <div class="table-wrap"><table class="data"><thead><tr><th class="nosort">Agreement</th><th class="nosort">Class</th>
        <th class="nosort">Missing fields</th><th class="nosort">Why</th><th class="nosort center">Open</th></tr></thead>
        <tbody>${body || '<tr><td colspan="5" class="empty">No missing data</td></tr>'}</tbody></table></div>
      ${pager(rows.length, page, (p) => { st.page = p; renderMissing(); })}`;
    $('#tab-missing').querySelectorAll('.chip').forEach((c) => { c.onclick = () => { st.field = c.dataset.f; st.page = 0; renderMissing(); }; });
    bindRows($('#tab-missing'));
  }

  // ------------------------------------------------------------------ accuracy vs system data

  const ACCURACY_LABELS = {
    class: 'Class (PVA / CTSRP)', template_class: 'Template class', organization: 'Organization',
    protocol: 'Protocol (CTSRP)', version: 'Current version', products: 'Products (by molecule)',
    countries: 'Countries',
  };

  async function renderAccuracy() {
    const panel = $('#tab-accuracy');
    const st = state.acc || (state.acc = { field: 'all', outcome: 'all', q: '', page: 0, compare: '' });
    if (!state.accuracy || state.accuracy.run !== state.run || (state.accuracy.compare || '') !== st.compare) {
      panel.innerHTML = '<div class="empty">Scoring the run against the system data…</div>';
      try {
        state.accuracy = await getJSON('/api/accuracy?run=' + encodeURIComponent(state.run) +
          (st.compare ? '&compare=' + encodeURIComponent(st.compare) : ''));
      } catch (error) {
        panel.innerHTML = `<div class="empty"><h3>Accuracy not available</h3><p>${esc(error.message)}</p></div>`;
        return;
      }
    }
    const a = state.accuracy;
    const level = (p) => (p == null ? '' : p >= 90 ? '' : p >= 70 ? 'mid' : 'low');
    const rows = a.fields.map((f) => {
      const s = a.summary[f] || { counts: {}, scored: 0, match_percent: null };
      const prev = a.previous && a.previous[f] ? a.previous[f].match_percent : null;
      const delta = prev == null || s.match_percent == null ? '' : Math.round((s.match_percent - prev) * 10) / 10;
      const counts = Object.entries(s.counts).sort((x, y) => y[1] - x[1])
        .map(([k, v]) => `<span class="badge ${k === 'match' ? 'ok' : k === 'not_registered' ? 'mute' : 'warn'}">${esc(k.replace(/_/g, ' '))} ${fmt(v)}</span>`).join(' ');
      return `<tr class="clickable" data-acc-field="${esc(f)}">
        <td><b>${esc(ACCURACY_LABELS[f] || f)}</b></td>
        <td class="num"><b>${s.match_percent == null ? '–' : s.match_percent + '%'}</b></td>
        <td><div class="acc-bar"><span class="${level(s.match_percent)}" style="width:${s.match_percent || 0}%"></span></div></td>
        ${a.previous ? `<td class="num">${prev == null ? '–' : prev + '%'}</td>
          <td class="num ${delta > 0 ? 'delta-up' : delta < 0 ? 'delta-down' : ''}">${delta === '' ? '' : (delta > 0 ? '+' : '') + delta}</td>` : ''}
        <td class="num">${fmt(s.scored)}</td><td>${counts}</td></tr>`;
    }).join('');

    let diffs = a.differences;
    if (st.field !== 'all') diffs = diffs.filter((d) => d.field === st.field);
    if (st.outcome !== 'all') diffs = diffs.filter((d) => d.outcome === st.outcome);
    if (st.q) {
      const q = st.q.toLowerCase();
      diffs = diffs.filter((d) => [d.contract_id, d.file_name, text(d.registered), text(d.extracted)]
        .some((v) => String(v || '').toLowerCase().includes(q)));
    }
    const page = Math.min(st.page, Math.max(0, Math.ceil(diffs.length / PAGE) - 1));
    const outcomes = [...new Set(a.differences.map((d) => d.outcome))].sort();
    const chips = [['all', 'All fields', a.differences.length],
      ...a.fields.map((f) => [f, ACCURACY_LABELS[f] || f, a.differences.filter((d) => d.field === f).length])]
      .map(([k, l, n]) => `<button class="chip ${st.field === k ? 'on' : ''}" data-f="${esc(k)}">${esc(l)}<b>${fmt(n)}</b></button>`).join('');
    const body = diffs.slice(page * PAGE, page * PAGE + PAGE).map((d) => `<tr>
        <td>${esc(d.contract_id)}</td><td class="org">${esc(d.file_name || '')}</td>
        <td>${esc(ACCURACY_LABELS[d.field] || d.field)}</td>
        <td><span class="badge ${d.outcome === 'missing' ? 'bad' : 'warn'}">${esc(d.outcome)}</span></td>
        <td>${esc(text(d.registered))}</td><td>${esc(text(d.extracted))}</td></tr>`).join('');
    const others = a.runs.filter((r) => r !== a.run);
    panel.innerHTML = `
      <div class="card" style="margin-bottom:14px">
        <div style="display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;align-items:flex-start">
          <div><h2>Accuracy against the system data</h2>
            <p class="sub">Each registered agreement compared with its contract's values in the system
              (config/reference_data: class, contract master, products, locations). Products compare by molecule
              (brand = INN = development code); organizations written differently count as a match. Registered
              products/countries are the contract's current scope, so older agreements are often "partial".</p></div>
          <label class="run-pick" style="color:var(--muted)">Compare with
            <select id="acc-compare"><option value="">— no comparison —</option>
              ${others.map((r) => `<option value="${esc(r)}" ${st.compare === r ? 'selected' : ''}>${esc(r)}</option>`).join('')}
            </select></label>
        </div>
        <div class="table-wrap" style="margin-top:12px"><table class="data acc-table"><thead><tr>
          <th class="nosort">Field</th><th class="nosort num">Match</th><th class="nosort"></th>
          ${a.previous ? `<th class="nosort num">${esc(a.compare)}</th><th class="nosort num">Change</th>` : ''}
          <th class="nosort num">Scored</th><th class="nosort">Outcomes</th></tr></thead><tbody>${rows}</tbody></table></div>
        <p class="note">Command line: <code>python -m src.processing.register_accuracy --run output\\pipeline_runs\\${esc(a.run)}</code></p>
      </div>
      <div class="card" style="margin-bottom:14px"><h2>Differences to review</h2>
        <div class="chips">${chips}</div>
        <div class="toolbar" style="display:flex;gap:10px;margin-top:10px;flex-wrap:wrap">
          <input id="acc-q" type="search" placeholder="Search contract, file, value…" value="${esc(st.q)}">
          <select id="acc-outcome"><option value="all">All outcomes</option>
            ${outcomes.map((o) => `<option value="${esc(o)}" ${st.outcome === o ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>
          <span class="sub" style="align-self:center">${fmt(diffs.length)} differences</span></div></div>
      <div class="table-wrap"><table class="data"><thead><tr><th class="nosort">Contract</th><th class="nosort">Agreement</th>
        <th class="nosort">Field</th><th class="nosort">Outcome</th><th class="nosort">System</th><th class="nosort">Extracted</th></tr></thead>
        <tbody>${body || '<tr><td colspan="6" class="empty">No differences</td></tr>'}</tbody></table></div>
      ${pager(diffs.length, page, (p) => { st.page = p; renderAccuracy(); })}`;
    panel.querySelectorAll('.chip').forEach((c) => { c.onclick = () => { st.field = c.dataset.f; st.page = 0; renderAccuracy(); }; });
    panel.querySelectorAll('[data-acc-field]').forEach((tr) => {
      tr.onclick = () => { st.field = tr.dataset.accField; st.page = 0; renderAccuracy(); };
    });
    $('#acc-outcome').onchange = (e) => { st.outcome = e.target.value; st.page = 0; renderAccuracy(); };
    $('#acc-compare').onchange = (e) => { st.compare = e.target.value; renderAccuracy(); };
    $('#acc-q').oninput = debounce((e) => {
      st.q = e.target.value; st.page = 0;
      renderAccuracy().then(() => { $('#acc-q').focus(); placeCaret($('#acc-q')); });
    }, 250);
  }

  // ------------------------------------------------------------------ all documents

  async function renderDocuments() {
    const panel = $('#tab-documents');
    if (!state.documents) {
      panel.innerHTML = '<div class="empty">Loading documents…</div>';
      try {
        state.documents = (await getJSON('/api/documents?run=' + encodeURIComponent(state.run))).rows;
      } catch (error) {
        panel.innerHTML = `<div class="empty"><h3>Documents not available</h3><p>${esc(error.message)}</p></div>`;
        return;
      }
    }
    const st = state.docs;
    const all = state.documents;
    const types = [...new Set(all.map((d) => d.register_type).filter(Boolean))].sort();
    const statuses = [...new Set(all.map((d) => d.status).filter(Boolean))].sort();
    let rows = all;
    if (st.type !== 'all') rows = rows.filter((d) => d.register_type === st.type);
    if (st.status !== 'all') rows = rows.filter((d) => d.status === st.status);
    if (st.q) {
      const terms = st.q.toLowerCase().split(/\s+/);
      rows = rows.filter((d) => {
        const hay = [d.name, d.family, d.template, d.contract_id, d.document_id].join(' ').toLowerCase();
        return terms.every((t) => hay.includes(t));
      });
    }
    const page = Math.min(st.page, Math.max(0, Math.ceil(rows.length / PAGE) - 1));
    const statusBadge = (s) => `<span class="badge ${s === 'processed' ? 'ok' : s === 'duplicate_content' ? 'mute' : 'warn'}">${esc((s || '').replace(/_/g, ' '))}</span>`;
    const check = (c) => c === 'consistent' ? '<span class="badge ok">matches register</span>'
      : c === 'mismatch' ? '<span class="badge bad">differs from register</span>' : '';
    const body = rows.slice(page * PAGE, page * PAGE + PAGE).map((d) => `<tr>
      <td>${d.link ? `<a href="${esc(d.link)}" target="_blank" rel="noopener">${esc(d.name)}</a>` : esc(d.name)}
        <span class="src">DocumentID ${esc(d.document_id || '—')} · Contract ${esc(d.contract_id || '—')}</span></td>
      <td>${esc(d.register_type || '—')} ${classBadge(d.class)}</td>
      <td>${esc((d.family || '—').replace(/_/g, ' ').toLowerCase())}<div>${check(d.type_check)}</div></td>
      <td>${statusBadge(d.status)}${d.reason ? `<span class="src">${esc(d.reason).slice(0, 140)}</span>` : ''}</td>
      <td>${esc(d.template || '—')}<span class="src">${esc((d.template_status || '').replace(/_/g, ' ').toLowerCase())}</span></td>
      <td>${d.scope === 'in_scope' ? '<span class="badge pva">data extraction</span>' : d.scope ? '<span class="badge mute">template only</span>' : ''}</td></tr>`).join('');
    const opt = (list, value) => ['all', ...list].map((v) => `<option value="${esc(v)}" ${v === value ? 'selected' : ''}>${v === 'all' ? 'All' : esc(v.replace(/_/g, ' '))}</option>`).join('');
    panel.innerHTML = `
      <div class="toolbar">
        <input type="search" id="d-q" placeholder="Search file name, family, template, ID…" value="${esc(st.q)}">
        <label>Register type <select id="d-type">${opt(types, st.type)}</select></label>
        <label>Status <select id="d-status">${opt(statuses, st.status)}</select></label>
        <span class="spacer"></span><span class="result-count">${fmt(rows.length)} of ${fmt(all.length)} documents</span>
      </div>
      <div class="table-wrap"><table class="data"><thead><tr><th class="nosort">Document</th><th class="nosort">Register type</th>
        <th class="nosort">Classified as</th><th class="nosort">Status</th><th class="nosort">Closest template</th><th class="nosort">Scope</th></tr></thead>
        <tbody>${body || '<tr><td colspan="6" class="empty">No documents match</td></tr>'}</tbody></table></div>
      ${pager(rows.length, page, (p) => { st.page = p; renderDocuments(); })}`;
    const q = $('#d-q');
    q.oninput = debounce(() => { st.q = q.value; st.page = 0; renderDocuments().then(() => { $('#d-q').focus(); placeCaret($('#d-q')); }); }, 250);
    $('#d-type').onchange = (e) => { st.type = e.target.value; st.page = 0; renderDocuments(); };
    $('#d-status').onchange = (e) => { st.status = e.target.value; st.page = 0; renderDocuments(); };
  }

  // ------------------------------------------------------------------ tabs

  function activeTab() {
    const on = document.querySelector('.tabs button.on');
    return on ? on.dataset.tab : 'overview';
  }

  // Classic pipeline / system views load once, inside the shell, for the selected run.
  function showFrame(button) {
    const panel = $('#tab-' + button.dataset.tab);
    const src = button.dataset.frame + '?embed=1' + (state.run ? '&run=' + encodeURIComponent(state.run) : '');
    if (panel.dataset.src === src) return;
    panel.dataset.src = src;
    panel.innerHTML = `<div class="frame-bar"><a href="${esc(src.replace('embed=1&', '').replace('?embed=1', ''))}"
      target="_blank" rel="noopener">Open in a new tab ↗</a></div>
      <iframe title="${esc(button.textContent.trim())}" src="${esc(src)}" loading="lazy"></iframe>`;
  }

  function showTab(name) {
    const button = document.querySelector(`.tabs button[data-tab="${name}"]`);
    if (!button) return;
    document.querySelectorAll('.tabs button').forEach((b) => b.classList.toggle('on', b === button));
    document.querySelectorAll('.panel').forEach((p) => p.classList.toggle('on', p.id === 'tab-' + name));
    $('#view-title').textContent = [...button.childNodes].filter((n) => n.nodeType === Node.TEXT_NODE)
      .map((n) => n.textContent).join('').trim();
    $('#view-desc').textContent = button.dataset.desc || '';
    if (button.dataset.frame) showFrame(button);
    if (name === 'documents' && state.data) renderDocuments();
    if (name === 'accuracy' && state.data) renderAccuracy();
    history.replaceState(null, '', location.search + '#' + name);
    window.scrollTo({ top: 0 });
  }

  function debounce(fn, ms) {
    let timer;
    return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
  }

  function placeCaret(input) {
    if (input) input.setSelectionRange(input.value.length, input.value.length);
  }

  document.querySelectorAll('.tabs button').forEach((b) => { b.onclick = () => showTab(b.dataset.tab); });
  $('#menu-toggle').onclick = () => {
    const collapsed = document.body.classList.toggle('nav-collapsed');
    $('#menu-toggle').setAttribute('aria-expanded', String(!collapsed));
  };
  window.addEventListener('hashchange', () => {
    const tab = location.hash.slice(1);
    if (tab !== activeTab() && document.querySelector(`.tabs button[data-tab="${tab}"]`)) showTab(tab);
  });
  $('#run-select').onchange = (e) => {
    state.run = e.target.value;
    state.accuracy = null;
    // Embedded views reload for the new run when they are next shown.
    document.querySelectorAll('.panel.frame').forEach((p) => { p.innerHTML = ''; delete p.dataset.src; });
    history.replaceState(null, '', '?run=' + encodeURIComponent(state.run) + location.hash);
    load().then(() => {
      const button = document.querySelector('.tabs button.on');
      if (button && button.dataset.frame) showFrame(button);
    });
  };
  load().then(() => showTab(document.querySelector(`.tabs button[data-tab="${location.hash.slice(1)}"]`)
    ? location.hash.slice(1) : 'overview'));
})();
