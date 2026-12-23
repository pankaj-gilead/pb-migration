/* SharePoint dashboard: read-only view of /api/sharepoint/documents.
   Template matching for every processed document; the 13 metadata fields
   only for inventory DocumentType = Agreement. */
(function (root) {
  'use strict';

  const M = (typeof module !== 'undefined' && module.exports) ? require('./metadata.js') : root.PVAMetadata;
  const { escapeHtml, badge, renderField, renderObligation, FIELD_COUNT } = M;
  const SKIPPED = 'SKIPPED_BY_DOCUMENT_TYPE';

  function isAgreementWithMetadata(doc) {
    return doc.document_type === 'Agreement' && doc.metadata_extraction_status === 'COMPLETED' && Array.isArray(doc.fields);
  }

  function needsDetail(doc) {
    return doc.document_type === 'Agreement' && doc.metadata_extraction_status === 'COMPLETED' && !Array.isArray(doc.fields);
  }

  const TEMPLATE_EXECUTED = ['CANDIDATE_FOUND', 'TEMPLATE_NOT_FOUND'];
  const STAGES = [
    ['resolution', 'SharePoint resolution'], ['retrieval', 'Retrieval'], ['parsing', 'Parsing'],
    ['ocr', 'OCR'], ['template_matching', 'Template matching'], ['metadata_extraction', 'Metadata extraction'],
  ];

  function stage(doc, name) {
    return (doc.stages || {})[name] || 'NOT_STARTED';
  }

  function summarize(documents) {
    const count = predicate => documents.filter(predicate).length;
    return {
      total: documents.length,
      processed: count(d => d.overall_status === 'PROCESSED'),
      pending: count(d => d.overall_status === 'PENDING'),
      failed: count(d => d.overall_status === 'FAILED'),
      templateCompleted: count(d => TEMPLATE_EXECUTED.includes(stage(d, 'template_matching'))),
      templateCandidates: count(d => stage(d, 'template_matching') === 'CANDIDATE_FOUND'),
      agreementsExtracted: count(d => d.document_type === 'Agreement' && stage(d, 'metadata_extraction') === 'COMPLETED'),
      agreementsTotal: count(d => d.document_type === 'Agreement'),
      nonAgreementsProcessed: count(d => d.document_type !== 'Agreement' && d.overall_status === 'PROCESSED'),
      nonAgreementsTotal: count(d => d.document_type !== 'Agreement'),
      inMemory: count(d => stage(d, 'retrieval') === 'COMPLETED'),
    };
  }

  function searchableText(doc) {
    const parts = [doc.document_id, doc.contract_id, doc.name, doc.classtype, doc.document_type,
      doc.overall_status, doc.failure_reason, ...Object.values(doc.stages || {})];
    if (doc.template) parts.push(doc.template.family, doc.template.template_identifier, doc.template.match_status);
    for (const field of doc.fields || []) parts.push(field.label, ...M.valueList(field.value), ...M.valueList(field.candidates));
    return parts.join(' ').toLowerCase();
  }

  function filterDocuments(documents, filters) {
    const query = String(filters.query || '').trim().toLowerCase();
    return documents.filter(doc => {
      if (filters.documentType && doc.document_type !== filters.documentType) return false;
      if (filters.classtype && doc.classtype !== filters.classtype) return false;
      if (filters.processing && doc.overall_status !== filters.processing) return false;
      if (query && !searchableText(doc).includes(query)) return false;
      return true;
    });
  }

  function statusPill(status) {
    const cls = status === 'PROCESSED' ? '' : (status === 'PENDING' ? ' pending' : ' err');
    return `<span class="pill${cls}">${escapeHtml(status || 'UNKNOWN')}</span>`;
  }

  function metadataStatus(doc) {
    const status = stage(doc, 'metadata_extraction');
    if (status === 'COMPLETED') return '<span class="badge extracted">Metadata extracted<span class="visually-hidden"> (COMPLETED)</span></span>';
    return badge(status);
  }

  function templateLabel(doc) {
    const value = stage(doc, 'template_matching');
    if (value === 'CANDIDATE_FOUND') return 'Candidate (unverified)';
    if (value === 'TEMPLATE_NOT_FOUND') return 'Template not found';
    if (value === 'FAILED') return 'Failed';
    return doc.overall_status === 'PENDING' ? 'Pending' : 'Not run';
  }

  function candidates(doc) {
    return (doc.template && doc.template.candidates) || [];
  }

  function verification(doc) {
    if (!doc.template) return null;
    return doc.template.verification_status || (candidates(doc).length ? 'UNVERIFIED_CANDIDATE' : 'NO_TEMPLATE_MATCH');
  }

  function sourceAvailable(doc) {
    const source = doc.source || {};
    return source.status === 'AVAILABLE' && /^https:\/\//i.test(source.web_url || '');
  }

  function sourceButton(doc, extraClass) {
    if (!sourceAvailable(doc)) {
      return `<button type="button" class="btn small${extraClass || ''}" disabled aria-disabled="true">Open Source Document</button> ${badge('SOURCE_LINK_UNAVAILABLE')}`;
    }
    return `<a class="btn small primary${extraClass || ''}" href="${escapeHtml(doc.source.web_url)}" target="_blank" rel="noopener noreferrer">Open Source Document &#8599;</a>`;
  }

  function renderRows(docs, selectedId) {
    if (!docs.length) return '<tr><td colspan="11" class="empty">No documents match these filters.</td></tr>';
    return docs.map(doc => {
      const top = candidates(doc)[0];
      const status = verification(doc);
      return `<tr data-id="${escapeHtml(doc.document_id)}"${doc.document_id === selectedId ? ' class="selected" aria-selected="true"' : ''}>
<td><button type="button" class="docbtn" data-id="${escapeHtml(doc.document_id)}">${escapeHtml(doc.name || '(no file name)')}</button></td>
<td class="num">${escapeHtml(doc.document_id)}</td><td class="num">${escapeHtml(doc.contract_id ?? '')}</td>
<td>${escapeHtml(doc.document_type || '')}</td><td>${escapeHtml(doc.classtype || '')}</td>
<td>${top ? escapeHtml(top.template_name || top.file_name) : `<span class="nonevalue">${escapeHtml(status ? 'NO_TEMPLATE_MATCH' : templateLabel(doc))}</span>`}</td>
<td class="num">${top && top.score !== null && top.score !== undefined ? escapeHtml(top.score) : ''}</td>
<td>${doc.template ? escapeHtml(doc.template.match_method || '') : ''}</td>
<td>${status ? badge(status) : ''}</td>
<td>${statusPill(doc.overall_status)}</td>
<td class="actions">${sourceButton(doc)}
${top ? `<button type="button" class="btn small" data-action="template" data-id="${escapeHtml(doc.document_id)}">View Reference Template</button>` : ''}
<button type="button" class="btn small" data-action="details" data-id="${escapeHtml(doc.document_id)}">Template Matching Details</button></td></tr>`;
    }).join('');
  }

  function renderStages(doc) {
    const rows = STAGES.map(([key, label]) => [label, stage(doc, key)]);
    rows.push(['Overall processing status', doc.overall_status]);
    if (doc.overall_status === 'FAILED') {
      rows.push(['Failed stage', doc.failure_stage || '']);
      rows.push(['Error details', doc.failure_reason || '']);
      rows.push(['Retryable', doc.retryable ? 'Yes (run with --retry-failed)' : 'No']);
    }
    return `<article class="fieldcard" data-field="stages"><div class="fieldhead"><h3>Processing stages</h3>${statusPill(doc.overall_status)}</div>${rows.map(([k, v]) => `<div class="fieldrow"><span>${escapeHtml(k)}</span><div>${escapeHtml(v ?? '')}</div></div>`).join('')}</article>`;
  }

  function previewUrl(templateId) {
    return `/api/templates/${encodeURIComponent(templateId)}/preview`;
  }

  function renderTemplate(template) {
    if (!template) return '<article class="fieldcard missing" data-field="template"><div class="fieldhead"><h3>Template matching</h3>' + badge('NOT_RUN') + '</div><div class="fieldrow"><span>Result</span><div><span class="nonevalue">Template matching did not run (document not parsed).</span></div></div></article>';
    const list = template.candidates || [];
    const status = template.verification_status || (list.length ? 'UNVERIFIED_CANDIDATE' : 'NO_TEMPLATE_MATCH');
    const best = list[0];
    const alternatives = list.length
      ? `<ol class="candlist">${list.map(c => `<li><b>${escapeHtml(c.template_name || c.file_name)}</b>
<span class="nonevalue">${escapeHtml(c.template_type || '')} &middot; score ${escapeHtml(c.score ?? 'n/a')} &middot; ${escapeHtml(c.match_method || '')}</span> ${badge(c.verification_status || status)}
${c.template_id && c.preview_available ? ` <button type="button" class="btn small" data-template="${escapeHtml(c.template_id)}">Preview</button>` : ' <span class="nonevalue">(preview unavailable)</span>'}</li>`).join('')}</ol>`
      : `${badge('NO_TEMPLATE_MATCH')} <span class="nonevalue">Template matching ran; no sample template candidate.</span>`;
    const rows = [
      ['Detected family', escapeHtml(template.family || 'Unclassified') + (template.family_method ? ` <span class="nonevalue">(${escapeHtml(template.family_method)})</span>` : '')],
      ['Best template candidate', best ? `${escapeHtml(best.template_name || best.file_name)} ${badge(best.verification_status || status)}` : badge('NO_TEMPLATE_MATCH')],
      ['Matching score', best && best.score !== null && best.score !== undefined ? escapeHtml(best.score) : '<span class="nonevalue">n/a</span>'],
      ['Matching method', escapeHtml(template.match_method || '')],
      ['Verification status', badge(status)],
      ['Matcher status', escapeHtml(template.match_status || '')],
      ['Candidates (ranked, not confirmed)', alternatives],
    ];
    return `<article class="fieldcard" data-field="template"><div class="fieldhead"><h3>Template matching details</h3>${badge(status)}</div>${rows.map(([k, v]) => `<div class="fieldrow"><span>${escapeHtml(k)}</span><div>${v}</div></div>`).join('')}</article>`;
  }

  function renderPreviewFrame(candidate) {
    if (!candidate) return '<div class="state">Select a template candidate to preview.</div>';
    if (!candidate.template_id || !candidate.preview_available) {
      return `<div class="state">Preview unavailable for this template${candidate.format ? ` (${escapeHtml(candidate.format)})` : ''}.</div>`;
    }
    // The server's CSP for the preview blocks scripts and all other resources.
    return `<iframe class="tplframe" title="Template preview: ${escapeHtml(candidate.template_name || '')}" src="${previewUrl(candidate.template_id)}" referrerpolicy="no-referrer"></iframe>`;
  }

  function renderComparison(doc, templateId) {
    const list = candidates(doc);
    if (!doc.template || !list.length) return '';
    const chosen = templateId === undefined ? null : (list.find(c => c.template_id === templateId) || list[0]);
    const status = verification(doc);
    const source = doc.source || {};
    const options = list.map(c => `<option value="${escapeHtml(c.template_id || '')}"${chosen && c.template_id === chosen.template_id ? ' selected' : ''}${c.template_id ? '' : ' disabled'}>#${c.rank} ${escapeHtml(c.template_name || c.file_name)} (${escapeHtml(c.score ?? 'n/a')})</option>`).join('');
    return `<section class="compare" id="compare" aria-label="Source and template comparison">
<div class="comparecol"><h3>SharePoint Source Document</h3>
<div class="fieldrow"><span>Document</span><div>${escapeHtml(doc.name || '')}</div></div>
<div class="fieldrow"><span>DocumentType</span><div>${escapeHtml(doc.document_type || '')}</div></div>
<div class="fieldrow"><span>Processing</span><div>${statusPill(doc.overall_status)}</div></div>
<div class="fieldrow"><span>Source</span><div>${sourceButton(doc)}</div></div>
${source.item_id ? `<div class="fieldrow"><span>SharePoint item</span><div class="nonevalue">drive ${escapeHtml(source.drive_id)} &middot; item ${escapeHtml(source.item_id)}</div></div>` : ''}
<p class="nonevalue">Opens the original file in SharePoint in a new tab; nothing is downloaded or stored by this page.</p></div>
<div class="comparecol"><h3>Local Reference Template</h3>
<label class="fieldrow"><span>Template candidate</span><select data-compare-select>${options}</select></label>
<div class="fieldrow"><span>Match score</span><div>${chosen ? escapeHtml(chosen.score ?? 'n/a') : '<span class="nonevalue">Select a candidate</span>'}</div></div>
<div class="fieldrow"><span>Match status</span><div>${badge(chosen ? (chosen.verification_status || status) : status)}</div></div>
<div class="previewholder">${chosen ? renderPreviewFrame(chosen) : `<div class="state"><button type="button" class="btn small" data-template="${escapeHtml(list[0].template_id || '')}">View Reference Template</button></div>`}</div></div>
</section>`;
  }

  function renderSource(doc) {
    const source = doc.source || {};
    return `<article class="fieldcard" data-field="source"><div class="fieldhead"><h3>SharePoint source document</h3>${source.status === 'AVAILABLE' ? '' : badge('SOURCE_LINK_UNAVAILABLE')}</div>
<div class="fieldrow"><span>Source document</span><div>${sourceButton(doc)}</div></div>
<div class="fieldrow"><span>Drive ID</span><div>${escapeHtml(source.drive_id || '')}</div></div>
<div class="fieldrow"><span>Item ID</span><div>${escapeHtml(source.item_id || '')}</div></div></article>`;
  }

  function renderDocument(doc, templateId) {
    const facts = [
      ['DocumentID', doc.document_id], ['ContractID', doc.contract_id], ['Filename', doc.name],
      ['Classtype', doc.classtype], ['DocumentType (inventory)', doc.document_type],
      ['Creation date', doc.creation_date], ['Processed at', doc.processed_at],
    ];
    let metadata;
    if (doc.document_type !== 'Agreement') {
      metadata = `<div class="state">${badge(SKIPPED)} Metadata extraction not applicable for this document type.</div>`;
    } else if (isAgreementWithMetadata(doc)) {
      metadata = `<h3 class="sectiontitle">Metadata (${FIELD_COUNT} fields)</h3>` + doc.fields.map(f => renderField(f, doc)).join('');
    } else if (doc.overall_status === 'PENDING') {
      metadata = `<div class="state">Not processed yet. The ${FIELD_COUNT} metadata fields will be extracted when this Agreement is processed.</div>`;
    } else {
      metadata = `<div class="state">${metadataStatus(doc)} Metadata extraction did not complete${doc.failure_reason ? `: ${escapeHtml(doc.failure_reason)}` : '.'}</div>`;
    }
    return `<div class="dochead"><div><div class="eyebrow">${escapeHtml(doc.document_type || '')} &middot; ${escapeHtml(doc.classtype || '')}</div><h2>${escapeHtml(doc.name || '(no file name)')}</h2></div>${statusPill(doc.overall_status)}</div>
<div class="countline">${metadataStatus(doc)}${doc.overall_status === 'FAILED' && doc.failure_reason ? ` <span class="nonevalue">${escapeHtml(doc.failure_reason)}</span>` : ''}</div>
<article class="fieldcard"><div class="fieldhead"><h3>Inventory and SharePoint</h3></div>${facts.map(([k, v]) => `<div class="fieldrow"><span>${escapeHtml(k)}</span><div>${escapeHtml(v ?? '')}</div></div>`).join('')}</article>
${renderSource(doc)}
${renderStages(doc)}
${renderTemplate(doc.template)}
${renderComparison(doc, templateId)}
${metadata}`;
  }

  const api = { summarize, filterDocuments, renderRows, renderDocument, renderTemplate, renderStages, renderComparison, renderPreviewFrame, sourceButton, verification, isAgreementWithMetadata, needsDetail };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
    return;
  }

  // ------------------------------------------------------------------ browser
  const $ = id => document.getElementById(id);
  let documents = [];
  let selected = null;
  const setText = (id, value) => { $(id).textContent = value; };
  const options = (values, label) => `<option value="">${label}</option>` + values.map(v => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join('');
  const distinct = key => [...new Set(documents.map(d => d[key]).filter(Boolean))].sort();

  function refreshList() {
    const filtered = filterDocuments(documents, {
      query: $('q').value, documentType: $('documentType').value, classtype: $('classtype').value, processing: $('processing').value,
    });
    setText('listCount', `Showing ${filtered.length} of ${documents.length} inventory documents`);
    $('docRows').innerHTML = renderRows(filtered, selected);
  }

  function showDocument(doc, templateId) {
    $('detail').innerHTML = renderDocument(doc, templateId);
    const target = templateId !== undefined ? $('compare') : null;
    if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    else if (window.matchMedia('(max-width: 1100px)').matches) $('detail').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function selectDocument(id, templateId) {
    const index = documents.findIndex(d => String(d.document_id) === String(id));
    if (index < 0) return;
    const doc = documents[index];
    selected = doc.document_id;
    refreshList();
    if (!needsDetail(doc)) {
      showDocument(doc, templateId);
      return;
    }
    $('detail').innerHTML = '<div class="state">Loading the 13 metadata fields&hellip;</div>';
    fetch(`/api/sharepoint/documents/${encodeURIComponent(doc.document_id)}`, { credentials: 'same-origin' })
      .then(response => {
        if (!response.ok) throw new Error(`Server returned ${response.status}`);
        return response.json();
      })
      .then(detail => {
        documents[index] = detail;
        if (selected === detail.document_id) showDocument(detail, templateId);
      })
      .catch(error => {
        $('detail').innerHTML = `<div class="state error">Unable to load document details: ${escapeHtml(error.message)}</div>`;
      });
  }

  function showTemplate(templateId) {
    const doc = documents.find(d => d.document_id === selected);
    if (!doc) return;
    const current = $('compare');
    const replacement = document.createElement('div');
    replacement.innerHTML = renderComparison(doc, templateId);
    if (current && replacement.firstElementChild) current.replaceWith(replacement.firstElementChild);
    const updated = $('compare');
    if (updated) updated.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function init() {
    $('docRows').addEventListener('click', event => {
      if (event.target.closest('a[href]')) return;  // Open Source Document: let the link open its tab
      const action = event.target.closest('[data-action]');
      if (action) {
        const doc = documents.find(d => String(d.document_id) === action.dataset.id);
        const first = doc && candidates(doc)[0];
        selectDocument(action.dataset.id, action.dataset.action === 'template' && first ? first.template_id : undefined);
        return;
      }
      const row = event.target.closest('[data-id]');
      if (row) selectDocument(row.dataset.id);
    });
    $('detail').addEventListener('click', event => {
      const button = event.target.closest('[data-template]');
      if (button) showTemplate(button.dataset.template);
    });
    $('detail').addEventListener('change', event => {
      if (event.target.matches('[data-compare-select]')) showTemplate(event.target.value);
    });
    $('detail').addEventListener('toggle', event => {
      const list = event.target;
      if (!list.matches || !list.matches('details[data-obligations]') || !list.open) return;
      const holder = list.querySelector('.obligholder');
      if (holder.childElementCount) return;
      const doc = documents.find(d => d.document_id === selected);
      holder.innerHTML = (doc.obligations || []).map(renderObligation).join('');
    }, true);
    for (const id of ['q', 'documentType', 'classtype', 'processing']) $(id).addEventListener(id === 'q' ? 'input' : 'change', refreshList);

    fetch('/api/sharepoint/documents', { credentials: 'same-origin' })
      .then(async response => {
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          throw new Error(body.error || `Server returned ${response.status}`);
        }
        return response.json();
      })
      .then(payload => {
        documents = payload.documents || [];
        const s = summarize(documents);
        setText('mTotal', s.total); setText('mProcessed', s.processed); setText('mFailed', s.failed); setText('mPending', s.pending);
        setText('mTemplate', s.templateCompleted); setText('mTemplateHint', `${s.templateCandidates} with an unverified candidate; rest template not found`);
        setText('mAgreements', s.agreementsExtracted); setText('mAgreementsHint', `of ${s.agreementsTotal} Agreements; 13-field extraction completed`);
        setText('mNonAgreements', s.nonAgreementsProcessed); setText('mNonAgreementsHint', `of ${s.nonAgreementsTotal}; template matching done, metadata not applicable`);
        setText('mMemory', s.inMemory);
        const checks = ((payload.reconciliation || {}).checks) || {};
        const failedChecks = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
        setText('mReconcile', failedChecks.length ? `Check failed: ${failedChecks.join(', ')}` : `${s.processed} + ${s.pending} + ${s.failed} = ${s.total} (all checks pass)`);
        $('documentType').innerHTML = options(distinct('document_type'), 'All document types');
        $('classtype').innerHTML = options(distinct('classtype'), 'All classtypes');
        $('processing').innerHTML = options(distinct('overall_status'), 'All processing statuses');
        for (const id of ['q', 'documentType', 'classtype', 'processing']) $(id).disabled = false;
        const run = payload.last_run || {};
        setText('sourceTag', `${run.site || 'SharePoint'} / ${run.library || ''} · ${new Date(payload.generated_at * 1000).toLocaleString()}`);
        $('notice').innerHTML = documents.length
          ? `<strong>Loaded ${documents.length} inventory documents (${s.processed} processed, ${s.pending} pending).</strong> Template matching applies to every parsed document; the ${FIELD_COUNT} metadata fields apply only to Agreements.`
          : '<strong>No SharePoint documents processed yet.</strong> Run python -m src.processing.sharepoint_processor.';
        refreshList();
      })
      .catch(error => {
        $('notice').innerHTML = `<strong>Unable to load SharePoint results.</strong> ${escapeHtml(error.message)}`;
        $('notice').classList.add('error');
        $('docRows').innerHTML = `<tr><td colspan="7" class="state error">${escapeHtml(error.message)}</td></tr>`;
        setText('sourceTag', 'Not loaded');
      });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})(typeof window !== 'undefined' ? window : globalThis);
