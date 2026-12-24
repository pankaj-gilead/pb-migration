(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const label = s => String(s || '').replace(/_/g, ' ');
const short = (v, n = 160) => { if (v === null || v === undefined || v === '') return '<span class="small">—</span>';
  const s = typeof v === 'object' ? JSON.stringify(v) : String(v); return esc(s.length > n ? s.slice(0, n) + '…' : s); };
const pill = (cls, text) => `<span class="pill ${cls}">${esc(text)}</span>`;

const DOC_PARTS = [
  ['file', 'object', 'Where the file is and its details from SharePoint or disk', d => d.file],
  ['file.document_id', 'text', 'Stable ID: SharePoint UniqueId (or relative path for local files)', d => d.file.document_id],
  ['file.file_name / file_extension', 'text', 'Name and type', d => `${d.file.file_name} (${d.file.file_extension})`],
  ['file.size_bytes, created, modified, version', 'number / dates', 'Basic file metadata; modified + size + version form the incremental change key', d => `${d.file.size_bytes} bytes, modified ${d.file.modified}, v${d.file.version}`],
  ['file.location_*', 'text', 'Site, library, folder, server path and URL', d => d.file.location_url],
  ['source_metadata', 'object', 'Created by / modified by, list item ID, optional custom SharePoint columns', d => ({created_by: (d.source_metadata || {}).created_by, modified_by: (d.source_metadata || {}).modified_by})],
  ['permissions', 'object', 'Optional; "unavailable" when the current grant cannot read them (not proof of no access)', d => d.permissions],
  ['processing.status / reason', 'text', 'Final outcome for this document and why', d => `${d.processing.status}${d.processing.reason ? ' — ' + d.processing.reason : ''}`],
  ['processing.extraction_method', 'text', 'embedded_text, windows_ocr, or both', d => d.processing.extraction_method],
  ['processing.content_sha256', 'text', 'Fingerprint of the file bytes, used to find duplicates', d => d.processing.content_sha256],
  ['processing.parse_details', 'object', 'Pages, pages with text, characters per page, OCR pages, paragraph/table counts', d => { const p = Object.assign({}, d.processing.parse_details); delete p.page_text_chars; return p; }],
  ['classification', 'object', 'family, method (TITLE or WEIGHTED_RULES), rule_score, matched_terms, all_scores per family', d => d.classification && {family: d.classification.family, method: d.classification.method, matched_terms: d.classification.matched_terms}],
  ['legacy_metadata', 'object', 'Output of the repository\'s original extractor, kept unchanged for comparison', d => d.legacy_metadata],
  ['business_metadata', 'object of 27 fields', 'The extracted metadata; each field has the shape shown below', d => d.business_metadata && Object.keys(d.business_metadata).length + ' fields'],
  ['template_match', 'object', 'status, best_template, score, score_margin, confidence, alternatives, evidence (text/heading scores, matched headings), note', d => d.template_match && {status: d.template_match.status, best_template: d.template_match.best_template, score: d.template_match.score, confidence: d.template_match.confidence}],
  ['template_fields', 'list', 'One entry per field: linked template placeholder and filled / not_filled / extracted_only / missing', (d, x) => x.template_links && x.template_links.filter(l => l.template_placeholder).slice(0, 2)],
  ['extraction_summary', 'object', 'Counts: extracted, explicit, normalized, inferred, review_required, missing, template fields linked/filled', (d, x) => x.extraction_summary],
  ['review', 'object', 'Lists of fields requiring review and missing fields', d => d.review && {fields_requiring_review: (d.review.fields_requiring_review || []).length + ' fields', missing_fields: (d.review.missing_fields || []).length + ' fields'}],
  ['register', 'object', 'Register lookup: status, DocumentID, the register row, document_type_check', d => d.register && {status: d.register.status, document_id: d.register.document_id, DocumentType: (d.register.record || {}).DocumentType, check: d.register.document_type_check}],
];
const FIELD_KEYS = [
  ['value', 'The extracted value (text, date as YYYY-MM-DD, or list)', 'any, or empty when missing'],
  ['value_type', 'How the value was obtained', 'explicit · normalized · inferred · missing'],
  ['source', 'Where it came from', 'document_text, document_text (OCR), filename, classification, reference_mapping'],
  ['evidence', 'The text around the value in the document (up to 240 characters)', 'text'],
  ['method', 'The rule that produced it', 'e.g. effective_date_phrase, labelled_fields, legacy_extract_organization'],
  ['confidence', 'Rule-based label, not a probability', 'high · medium · low (one level lower for OCR text)'],
  ['review_status', 'Whether a person should check it', 'accepted · review_required · missing'],
  ['alternatives', 'Other values found for the same field (optional)', 'list'],
  ['note', 'Explanation, e.g. why a date was rejected (optional)', 'text'],
];

let current = null;
async function load(run) {
  const r = await fetch('/api/templates' + (run ? '?run=' + encodeURIComponent(run) : ''));
  const data = await r.json();
  current = data.run && data.run.name;
  $('run').innerHTML = (data.runs || []).map(n => `<option ${n === current ? 'selected' : ''} value="${esc(n)}">${esc(n)}</option>`).join('');
  $('tplCount').textContent = data.templates.length;
  const w = data.weights;
  $('compare').innerHTML = [
    ['Document family (classification)', 'equals', 'template_type', 'Only templates of the same family are compared'],
    ['Full document text', 'TF-IDF cosine similarity', 'fingerprint_text', `text score × ${w.text}`],
    ['Full document text', 'contains (long headings only)', 'headings', `heading score × ${w.heading} (share of template headings found)`],
    ['Extracted metadata fields', 'keyword table below', 'placeholders', 'Each field linked to a fill-in instruction: filled / not filled'],
    ['type_of_document (e.g. SDEA)', 'no template exists for', '—', 'Status NO_TEMPLATE_FOR_DOCUMENT_TYPE; no template is assigned'],
  ].map(r => `<tr><td>${esc(r[0])}</td><td class="small">${esc(r[1])}</td><td><code>${esc(r[2])}</code></td><td>${esc(r[3])}</td></tr>`).join('');

  $('templates').innerHTML = data.templates.map(t => `<details class="panel" style="margin-top:8px"><summary>${esc(t.file_name)} &nbsp;${pill('mis', t.template_type)} ${t.documents_matched ? pill('ok', t.documents_matched + ' documents matched (avg score ' + t.average_match_score + ')') : pill('mis', 'no documents matched')}</summary>
    <div class="kv">${[['Template type', t.template_type], ['Paragraphs', t.paragraph_count], ['Tables', t.table_count], ['Headings', t.headings.length], ['Placeholders', t.placeholders.length], ['Placeholders that a field can fill', t.placeholders.filter(p => p.can_link_fields.length).length], ['Keywords', t.keywords_count], ['Fingerprint text', t.fingerprint_chars + ' characters']].map(([k, v]) => `<div><b>${k}</b>${esc(v)}</div>`).join('')}</div>
    <h3>Headings</h3><div class="wrap" style="max-height:220px"><table><tbody>${t.headings.map(h => `<tr><td>${esc(h.text)}</td></tr>`).join('') || '<tr><td class="small">none</td></tr>'}</tbody></table></div>
    <h3>Placeholders (fill-in instructions)</h3><div class="wrap" style="max-height:260px"><table><thead><tr><th>Instruction</th><th>Fields that can fill it</th></tr></thead><tbody>${t.placeholders.map(p => `<tr><td class="small">${esc(p.text)}</td><td>${p.can_link_fields.map(f => pill('ok', label(f))).join(' ') || '<span class="small">—</span>'}</td></tr>`).join('') || '<tr><td class="small" colspan="2">none</td></tr>'}</tbody></table></div>
    <h3>Keywords (first 25)</h3><p class="small">${t.keywords_sample.map(esc).join(' · ') || '—'}</p>
    <h3>Fingerprint text (first 1,200 characters)</h3><pre class="raw" style="white-space:pre-wrap;max-height:200px">${esc(t.fingerprint_excerpt)}</pre></details>`).join('');

  $('keywords').innerHTML = Object.entries(data.field_keywords).map(([f, kws]) => `<tr><td><b>${esc(label(f))}</b></td><td>${kws.map(k => `<code>${esc(k)}</code>`).join(' ')}</td></tr>`).join('');
  $('notpl').innerHTML = Object.entries(data.types_without_templates).map(([k, v]) => `<tr><td><b>${esc(k)}</b></td><td>${esc(v)}</td></tr>`).join('');
  await loadExample();
}

async function loadExample() {
  if (!current) { $('exampleNote').textContent = 'No pipeline run yet — examples appear after a run.'; return; }
  const list = await (await fetch('/api/field-results?run=' + encodeURIComponent(current))).json();
  const pick = list.documents.find(d => d.template_status === 'UNVERIFIED_CANDIDATE') || list.documents.find(d => d.status === 'processed') || list.documents[0];
  if (!pick) return;
  const x = await (await fetch(`/api/document?run=${encodeURIComponent(current)}&i=${pick.i}`)).json();
  const d = x.record;
  $('exampleNote').innerHTML = `Example values from <b>${esc(d.file.file_name)}</b>. <a href="/document?run=${encodeURIComponent(current)}&i=${pick.i}">See its full journey →</a>`;
  $('docRows').innerHTML = DOC_PARTS.map(([k, type, meaning, get]) => { let v; try { v = get(d, x); } catch (e) { v = null; }
    return `<tr><td><code>${esc(k)}</code></td><td class="small">${esc(type)}</td><td>${esc(meaning)}</td><td class="ev">${short(v, 220)}</td></tr>`; }).join('');
  const sample = Object.values(d.business_metadata || {}).find(f => f && f.evidence && f.value) || {};
  $('fieldRows').innerHTML = FIELD_KEYS.map(([k, m, vals]) => `<tr><td><code>${k}</code></td><td>${esc(m)}</td><td class="small">${esc(vals)}</td><td class="ev">${short(sample[k], 160)}</td></tr>`).join('');
}

$('run').addEventListener('change', () => load($('run').value));
load(new URLSearchParams(location.search).get('run') || undefined);
})();
