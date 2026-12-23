/* Metadata dashboard: read-only view of /api/documents (production documents only). */
(function (root) {
  'use strict';

  const FIELD_COUNT = 13;
  const STATUS_BADGES = {
    EXTRACTED: { cls: 'extracted', label: 'Extracted' },
    REVIEW_REQUIRED: { cls: 'review', label: 'Review required' },
    INFERRED_REVIEW: { cls: 'review', label: 'Inferred - review' },
    PENDING_APPROVED_MAPPING: { cls: 'pending', label: 'Pending approved mapping' },
    NOT_FOUND: { cls: 'notfound', label: 'Not found' },
    NOT_APPLICABLE: { cls: 'notapplicable', label: 'Not applicable' },
    SKIPPED_BY_DOCUMENT_TYPE: { cls: 'notapplicable', label: 'Skipped by document type' },
    NOT_RUN: { cls: 'notfound', label: 'Not run' },
    NOT_RUN_INSUFFICIENT_TEXT: { cls: 'notfound', label: 'Not run - insufficient text' },
    VERIFIED_MATCH: { cls: 'extracted', label: 'Verified match' },
    UNVERIFIED_CANDIDATE: { cls: 'review', label: 'Unverified candidate' },
    NO_TEMPLATE_MATCH: { cls: 'notfound', label: 'No template match' },
    SOURCE_LINK_UNAVAILABLE: { cls: 'notfound', label: 'Source link unavailable' },
    REFERENCE_MATCHED: { cls: 'extracted', label: 'Reference matched' },
    REFERENCE_ALIAS_MATCHED: { cls: 'extracted', label: 'Reference alias matched' },
    REFERENCE_NOT_FOUND: { cls: 'notfound', label: 'Not in reference list' },
    REFERENCE_AMBIGUOUS: { cls: 'review', label: 'Reference ambiguous' },
    NO_EXTRACTED_VALUE: { cls: 'notfound', label: 'No extracted value' },
  };

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function isProductionDocument(name) {
    return !String(name || '').startsWith('TEST_');
  }

  function badge(status) {
    const known = STATUS_BADGES[status] || { cls: 'other', label: status || 'Unknown' };
    // Text plus colour so the status is readable without relying on colour.
    return `<span class="badge ${known.cls}" title="${escapeHtml(status)}">${escapeHtml(known.label)}<span class="visually-hidden"> (${escapeHtml(status)})</span></span>`;
  }

  function formatScalar(value) {
    if (value === null || value === undefined || value === '') return '';
    if (typeof value === 'object') return JSON.stringify(value);
    return String(value);
  }

  function valueList(value) {
    if (value === null || value === undefined || value === '') return [];
    return (Array.isArray(value) ? value : [value]).map(formatScalar).filter(Boolean);
  }

  function reviewItems(doc) {
    return doc.counts.review + doc.counts.pending_mapping;
  }

  function summarize(documents) {
    const docs = documents.filter(d => isProductionDocument(d.name));
    const cells = docs.flatMap(d => d.fields);
    const applicable = cells.filter(f => f.status !== 'NOT_APPLICABLE').length;
    const withValue = docs.reduce((sum, d) => sum + d.counts.with_value_or_candidate, 0);
    return {
      total: docs.length,
      processed: docs.filter(d => d.processing_status === 'PROCESSED').length,
      requiringReview: docs.filter(d => reviewItems(d) > 0).length,
      totalFields: docs.length * FIELD_COUNT,
      extracted: cells.filter(f => f.status === 'EXTRACTED').length,
      missing: cells.filter(f => f.status === 'NOT_FOUND').length,
      pendingMapping: cells.filter(f => f.status === 'PENDING_APPROVED_MAPPING').length,
      applicable,
      withValueOrCandidate: withValue,
      candidateAvailability: applicable ? Math.round(1000 * withValue / applicable) / 10 : 0,
    };
  }

  function searchableText(doc) {
    const parts = [doc.name, doc.family, doc.processing_status];
    for (const field of doc.fields) {
      parts.push(field.label, field.status, ...valueList(field.value), ...valueList(field.candidates));
    }
    for (const mention of doc.organization_mentions || []) parts.push(mention.name, mention.role);
    return parts.join(' ').toLowerCase();
  }

  function filterDocuments(documents, filters) {
    const query = String(filters.query || '').trim().toLowerCase();
    return documents.filter(doc => {
      if (!isProductionDocument(doc.name)) return false;
      if (filters.family && doc.family !== filters.family) return false;
      if (filters.processing && doc.processing_status !== filters.processing) return false;
      if (filters.review === 'needs_review' && doc.counts.review === 0) return false;
      if (filters.review === 'pending_mapping' && doc.counts.pending_mapping === 0) return false;
      if (filters.review === 'has_missing' && doc.counts.missing === 0) return false;
      if (filters.review === 'no_review' && reviewItems(doc) > 0) return false;
      if (query && !searchableText(doc).includes(query)) return false;
      return true;
    });
  }

  function renderValue(field) {
    const values = valueList(field.value);
    if (!values.length) return '<span class="nonevalue">No value extracted</span>';
    const note = field.status === 'EXTRACTED' ? '' : ' <span class="nonevalue">(value requires review; not confirmed)</span>';
    if (values.length === 1) return escapeHtml(values[0]) + note;
    return '<ul class="valuelist">' + values.map(v => `<li>${escapeHtml(v)}</li>`).join('') + '</ul>' + note;
  }

  function renderCandidates(field) {
    const values = valueList(field.candidates);
    if (!values.length) return '<span class="nonevalue">None</span>';
    return values.map(v => `<span class="candidate">${escapeHtml(v)}</span>`).join('');
  }

  function renderEvidence(evidence) {
    if (!evidence || !evidence.snippet) return { page: '<span class="nonevalue">Not available</span>', text: '<span class="nonevalue">No evidence recorded</span>' };
    const page = evidence.page === null || evidence.page === undefined || evidence.page === '' ? 'Not paged (DOCX or unknown)' : `Page ${evidence.page}`;
    const note = evidence.note ? `<div class="nonevalue">${escapeHtml(evidence.note)}</div>` : '';
    return { page: escapeHtml(page), text: `<div class="evidence">${escapeHtml(evidence.snippet)}</div>${note}` };
  }

  function renderObligation(obligation, index) {
    const timeline = obligation.reporting_timeline
      ? `${obligation.reporting_timeline}${obligation.timeline_value !== null && obligation.timeline_value !== undefined ? ` (${obligation.timeline_value} ${obligation.timeline_unit || ''})` : ''}`
      : (obligation.reporting_table_reference ? `See ${obligation.reporting_table_reference} (not linked)` : '');
    const reasons = valueList(obligation.review_reasons);
    const rows = [
      ['Responsible party', escapeHtml(valueList(obligation.responsible_parties).join(', ') || obligation.responsible_party || '')],
      ['Required action', escapeHtml(obligation.action || '')],
      ['Timeline', timeline ? escapeHtml(timeline) : '<span class="nonevalue">None stated in clause</span>'],
      ['Timeline resolution', escapeHtml(obligation.timeline_resolution || '')],
      ['Trigger event', obligation.trigger_event ? escapeHtml(obligation.trigger_event) : '<span class="nonevalue">None</span>'],
      ['Source clause (original)', `<div class="evidence">${escapeHtml(obligation.source_clause || '')}</div>`],
      ['Source page', escapeHtml(obligation.page ?? 'Not paged') + (valueList(obligation.additional_source_pages).length ? escapeHtml(`; also pages ${valueList(obligation.additional_source_pages).join(', ')}`) : '')],
      ['Review status', badge(obligation.extraction_status) + (reasons.length ? `<ul class="reasons">${reasons.map(r => `<li>${escapeHtml(r)}</li>`).join('')}</ul>` : '')],
    ];
    return `<details class="oblig"><summary><b>#${index + 1}</b> ${escapeHtml(obligation.responsible_party || 'Unknown party')} &mdash; ${escapeHtml(String(obligation.action || '').slice(0, 110))}${String(obligation.action || '').length > 110 ? '&hellip;' : ''} ${badge(obligation.extraction_status)}</summary><div class="obligbody">${rows.map(([k, v]) => `<div class="fieldrow"><span>${escapeHtml(k)}</span><div>${v}</div></div>`).join('')}</div></details>`;
  }

  function renderReferenceRows(records, candidate) {
    return records.map(r => {
      const evidence = r.evidence && r.evidence.snippet
        ? `<div class="evidence">${escapeHtml(r.evidence.snippet)}</div><div class="nonevalue">${r.evidence.page === null || r.evidence.page === undefined ? 'Not paged' : `Page ${escapeHtml(r.evidence.page)}`}</div>`
        : '<span class="nonevalue">No source evidence</span>';
      const reference = r.reference_value
        ? escapeHtml(r.reference_value)
        : (r.possible_references || []).length
          ? `<span class="nonevalue">Possible: ${r.possible_references.map(escapeHtml).join('; ')}</span>`
          : '<span class="nonevalue">None</span>';
      const reasons = valueList(r.review_reasons);
      return `<tr${candidate ? ' class="refcandidate"' : ''}><td>${escapeHtml(r.original_value)}${r.context ? `<div class="nonevalue">${escapeHtml(r.context)}</div>` : ''}</td>
<td>${reference}</td><td>${badge(r.status)}<div class="nonevalue">${escapeHtml(r.match_type || '')}</div></td>
<td>${evidence}</td><td>${reasons.length ? `<ul class="reasons">${reasons.map(x => `<li>${escapeHtml(x)}</li>`).join('')}</ul>` : '<span class="nonevalue">None</span>'}</td></tr>`;
    }).join('');
  }

  function renderReference(reference) {
    if (!reference) return '';
    const summary = reference.summary || {};
    const values = reference.values || [];
    const candidates = reference.reference_candidates || [];
    const head = '<tr><th>Original extracted value</th><th>Normalized reference value</th><th>Reference status</th><th>Source evidence</th><th>Review</th></tr>';
    const excluded = Object.entries(reference.excluded_mentions || {});
    return `<details class="reference" data-reference="1"><summary>Reference list matching ${badge(summary.field_status)}
<span class="nonevalue">${values.length} extracted &middot; ${candidates.length} reference candidate${candidates.length === 1 ? '' : 's'}</span></summary>
<p class="nonevalue">Reference matches are automated comparisons with the reference lists, not human verification. Extracted values are unchanged.</p>
${values.length ? `<div class="tablewrap"><table class="reftable">${head}${renderReferenceRows(values, false)}</table></div>` : '<p class="nonevalue">No extracted values to match.</p>'}
${candidates.length ? `<h4>Reference-list candidates found in the source (not confirmed, not part of the extracted value)</h4><div class="tablewrap"><table class="reftable">${head}${renderReferenceRows(candidates, true)}</table></div>` : ''}
${excluded.length ? `<h4>Country mentions excluded (not territory evidence)</h4><ul class="reasons">${excluded.map(([k, v]) => `<li><b>${escapeHtml(k)}</b>: ${v.map(escapeHtml).join(', ')}</li>`).join('')}</ul>` : ''}
</details>`;
  }

  function renderField(field, doc) {
    const evidence = renderEvidence(field.evidence);
    const reasons = valueList(field.review_reasons);
    const missing = !valueList(field.value).length && !valueList(field.candidates).length
      && !(field.key === 'obligation' && doc.obligations.length)
      && !(field.key === 'organization' && (doc.organization_mentions || []).length);
    let valueCell = renderValue(field);
    if (field.key === 'obligation') {
      valueCell = doc.obligations.length
        ? `${doc.obligations.length} obligation candidate${doc.obligations.length === 1 ? '' : 's'} (all review-required)<details class="obliglist" data-obligations="1"><summary>Show obligation records</summary><div class="obligholder"></div></details>`
        : '<span class="nonevalue">No obligation candidates extracted</span>';
    }
    let mentions = '';
    if (field.key === 'organization' && (doc.organization_mentions || []).length) {
      mentions = `<div class="fieldrow"><span>Mentioned organizations (not contracting parties)</span><div>${doc.organization_mentions.map(m => `<span class="candidate">${escapeHtml(m.name)} &middot; ${escapeHtml(m.role)}${m.page ? ` &middot; p${escapeHtml(m.page)}` : ''}</span>`).join('')}</div></div>`;
    }
    return `<article class="fieldcard${missing ? ' missing' : ''}" data-field="${escapeHtml(field.key)}">
<div class="fieldhead"><h3>${escapeHtml(field.label)}</h3>${badge(field.status)}</div>
<div class="fieldrow"><span>Extracted value</span><div>${valueCell}</div></div>
${field.key === 'obligation' ? '' : `<div class="fieldrow"><span>Candidates (not confirmed)</span><div>${renderCandidates(field)}</div></div>`}
${mentions}
<div class="fieldrow"><span>Source page</span><div>${evidence.page}</div></div>
<div class="fieldrow"><span>Supporting evidence</span><div>${evidence.text}</div></div>
<div class="fieldrow"><span>Review reason</span><div>${reasons.length ? `<ul class="reasons">${reasons.map(r => `<li>${escapeHtml(r)}</li>`).join('')}</ul>` : '<span class="nonevalue">None recorded</span>'}</div></div>
${renderReference(field.reference)}
</article>`;
  }

  function renderDocument(doc) {
    const c = doc.counts;
    return `<div class="dochead"><div><div class="eyebrow">${escapeHtml(doc.family || 'Unclassified')}</div><h2>${escapeHtml(doc.name)}</h2></div>
<span class="pill${doc.processing_status === 'PROCESSED' ? '' : ' err'}">${escapeHtml(doc.processing_status || 'UNKNOWN')}</span></div>
<div class="countline">${badge('EXTRACTED')} ${c.extracted} &nbsp; ${badge('REVIEW_REQUIRED')} ${c.review} &nbsp; ${badge('PENDING_APPROVED_MAPPING')} ${c.pending_mapping} &nbsp; ${badge('NOT_FOUND')} ${c.missing} &nbsp; ${badge('NOT_APPLICABLE')} ${c.not_applicable}</div>
${doc.fields.map(field => renderField(field, doc)).join('')}`;
  }

  function renderRows(docs, selectedName) {
    if (!docs.length) return '<tr><td colspan="6" class="empty">No documents match these filters.</td></tr>';
    return docs.map(doc => `<tr data-name="${escapeHtml(doc.name)}"${doc.name === selectedName ? ' class="selected" aria-selected="true"' : ''}>
<td><button type="button" class="docbtn" data-name="${escapeHtml(doc.name)}">${escapeHtml(doc.name)}</button></td>
<td>${escapeHtml(doc.family || '—')}</td>
<td><span class="pill${doc.processing_status === 'PROCESSED' ? '' : ' err'}">${escapeHtml(doc.processing_status || 'UNKNOWN')}</span></td>
<td class="num">${doc.counts.extracted}</td><td class="num">${reviewItems(doc)}</td><td class="num">${doc.counts.missing}</td></tr>`).join('');
  }

  const api = { FIELD_COUNT, STATUS_BADGES, escapeHtml, isProductionDocument, badge, summarize, filterDocuments, renderField, renderDocument, renderObligation, renderRows, renderReference, valueList };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
    return;
  }
  root.PVAMetadata = api;
  // Other pages (e.g. the SharePoint dashboard) reuse these renderers only.
  if (document.body && document.body.dataset.page && document.body.dataset.page !== 'metadata') return;

  // ------------------------------------------------------------------ browser
  const $ = id => document.getElementById(id);
  let documents = [];
  let selected = null;

  function setText(id, value) { $(id).textContent = value; }

  function refreshList() {
    const filtered = filterDocuments(documents, {
      query: $('q').value, family: $('family').value, processing: $('processing').value, review: $('review').value,
    });
    setText('listCount', `Showing ${filtered.length} of ${documents.length} production documents`);
    $('docRows').innerHTML = renderRows(filtered, selected);
  }

  function selectDocument(name) {
    const doc = documents.find(d => d.name === name);
    if (!doc) return;
    selected = name;
    $('detail').innerHTML = renderDocument(doc);
    refreshList();
    if (window.matchMedia('(max-width: 1100px)').matches) $('detail').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function showSummary(stats, payload) {
    setText('mTotal', stats.total);
    setText('mFixtures', `${payload.excluded_fixtures} synthetic fixture${payload.excluded_fixtures === 1 ? '' : 's'} excluded`);
    setText('mProcessed', stats.processed);
    setText('mProcessedHint', stats.total ? `${(100 * stats.processed / stats.total).toFixed(1)}% of production documents` : 'No documents');
    setText('mReview', stats.requiringReview);
    setText('mFields', stats.totalFields);
    setText('mFieldsHint', `${stats.total} documents × ${FIELD_COUNT} fields`);
    setText('mExtracted', stats.extracted);
    setText('mCandidates', `${stats.candidateAvailability}%`);
    setText('mMissing', stats.missing);
    setText('mPending', stats.pendingMapping);
  }

  function init() {
    $('docRows').addEventListener('click', event => {
      const row = event.target.closest('[data-name]');
      if (row) selectDocument(row.dataset.name);
    });
    $('detail').addEventListener('toggle', event => {
      const list = event.target;
      if (!list.matches || !list.matches('details[data-obligations]') || !list.open) return;
      const holder = list.querySelector('.obligholder');
      if (holder.childElementCount) return;
      const doc = documents.find(d => d.name === selected);
      holder.innerHTML = doc.obligations.map(renderObligation).join('');
    }, true);
    for (const id of ['q', 'family', 'processing', 'review']) $(id).addEventListener(id === 'q' ? 'input' : 'change', refreshList);

    fetch('/api/documents', { credentials: 'same-origin' })
      .then(async response => {
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          throw new Error(body.error || `Server returned ${response.status}`);
        }
        return response.json();
      })
      .then(payload => {
        documents = (payload.documents || []).filter(d => isProductionDocument(d.name));
        const stats = summarize(documents);
        showSummary(stats, payload);
        const families = [...new Set(documents.map(d => d.family).filter(Boolean))].sort();
        $('family').innerHTML = '<option value="">All document families</option>' + families.map(f => `<option value="${escapeHtml(f)}">${escapeHtml(f)}</option>`).join('');
        const processing = [...new Set(documents.map(d => d.processing_status).filter(Boolean))].sort();
        $('processing').innerHTML = '<option value="">All processing statuses</option>' + processing.map(p => `<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join('');
        for (const id of ['q', 'family', 'processing', 'review']) $(id).disabled = false;
        setText('sourceTag', `${payload.source} · ${new Date(payload.generated_at * 1000).toLocaleString()}`);
        $('notice').innerHTML = documents.length
          ? `<strong>Loaded ${documents.length} production documents.</strong> Select a document to see all ${FIELD_COUNT} fields. Candidate values are shown separately and are not confirmed metadata.`
          : '<strong>No production documents found.</strong> Run python -m src.processing.bulk_processor to create extraction results.';
        if (!documents.length) $('detail').innerHTML = '<div class="state">No production documents in the extraction results.</div>';
        refreshList();
      })
      .catch(error => {
        $('notice').innerHTML = `<strong>Unable to load extraction results.</strong> ${escapeHtml(error.message)}`;
        $('notice').classList.add('error');
        $('docRows').innerHTML = `<tr><td colspan="6" class="state error">${escapeHtml(error.message)}</td></tr>`;
        setText('sourceTag', 'Not loaded');
      });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})(typeof window !== 'undefined' ? window : globalThis);
