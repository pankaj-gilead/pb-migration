(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const label = s => String(s || '').replace(/_/g, ' ');
const fmt = v => (v === null || v === undefined || v === '' || (Array.isArray(v) && !v.length)) ? '<span class="small">—</span>'
  : Array.isArray(v) ? v.map(esc).join('<br>') : esc(typeof v === 'object' ? JSON.stringify(v) : v);
const kv = pairs => '<div class="kv">' + pairs.map(([k, v]) => `<div><b>${esc(k)}</b>${fmt(v)}</div>`).join('') + '</div>';
const pill = (cls, text) => `<span class="pill ${cls}">${esc(text)}</span>`;

const STATUS = {
  processed: ['ok', 'Fully processed', 'Text was read, the document type was identified, a template was looked up and the metadata fields were extracted.'],
  ocr_required: ['warn', 'Scanned document without readable text', 'The PDF has no text layer and OCR was off, failed, or found nothing readable, so no metadata could be extracted.'],
  insufficient_text: ['warn', 'Too little text', 'Less than 1,000 characters of text were found (embedded and OCR together). Short e-mail notifications and cover notes usually end here. This threshold comes from the existing repository.'],
  no_extractable_text: ['warn', 'Empty document', 'The file opened but contains no text.'],
  unsupported_format: ['mis', 'File type not supported', 'Only PDF, DOCX, XLSX, TXT and CSV are read. Outlook e-mails (.msg/.eml) and legacy .doc files are skipped.'],
  parse_error: ['err', 'File could not be opened', 'The file is corrupt or not what its extension says.'],
  skipped_size_limit: ['mis', 'File too large', 'The file is larger than the configured size limit, so it was not downloaded.'],
  skipped_unchanged: ['mis', 'Unchanged since last run', 'Incremental mode: this file was processed before and has not changed.'],
  duplicate_content: ['mis', 'Duplicate of another file', 'The file is byte-for-byte identical (same SHA-256) to a file already processed in this run, so it was not processed again.'],
  download_error: ['err', 'Download failed', 'SharePoint did not return the file.'],
  access_denied: ['err', 'Access denied', 'SharePoint returned 401/403 for this file.'],
  error: ['err', 'Unexpected error', 'Something failed during processing; see the reason.'],
  listed: ['mis', 'Listed only', 'Discovery-only run: the file was not downloaded.'],
};
const STOPS_BEFORE_PARSE = ['unsupported_format', 'skipped_size_limit', 'skipped_unchanged', 'duplicate_content', 'download_error', 'access_denied', 'listed'];
const STOPS_AT_PARSE = ['ocr_required', 'insufficient_text', 'no_extractable_text', 'parse_error'];
const TEMPLATE_STATUS = {
  UNVERIFIED_CANDIDATE: ['ok', 'A model template was found as the most similar one. It is a similarity ranking, not a confirmed origin.'],
  AMBIGUOUS_CANDIDATES: ['warn', 'Two or more templates scored almost the same (margin under 0.02), so the best one cannot be told apart.'],
  NO_TEMPLATE_FOR_DOCUMENT_TYPE: ['mis', 'The document type (e.g. SDEA or agreement summary) has no model template in the repository, so no template is assigned. The closest ones are shown for reference only.'],
  NO_FAMILY_TEMPLATES: ['mis', 'The template repository has no model template for this document family (e.g. SDEA contact lists).'],
  UNCLASSIFIED: ['warn', 'The document type could not be identified, so there was no family to search for templates.'],
  NO_POSITIVE_MATCH: ['warn', 'No template in the family shared any text or headings with the document.'],
  REPOSITORY_UNAVAILABLE: ['err', 'The template repository file could not be read.'],
};
const LINK = {filled: ['ok', 'fills this template field'], not_filled: ['warn', 'template has this field, no value found'], extracted_only: ['mis', 'no matching template field'], missing: ['mis', 'not found']};
const GROUPS = [['Business metadata', ['type_of_document', 'third_party_type', 'third_party_category', 'country_territory', 'nature_of_relationship', 'therapeutic_area', 'service_line_category']],
  ['SDEA metadata', ['main_business_agreement', 'organization', 'protocol', 'effective_date', 'products']],
  ['Additional fields', null]];

let runName = null, docs = [], index = 0;

async function loadRun(run, start = 0) {
  const r = await fetch('/api/field-results' + (run ? '?run=' + encodeURIComponent(run) : ''));
  if (!r.ok) { $('outcome').innerHTML = '<h2>No pipeline runs yet</h2><p>Run run_register_extraction.ps1 first.</p>'; return; }
  const data = await r.json();
  runName = data.run.name; docs = data.documents;
  $('run').innerHTML = data.runs.map(n => `<option ${n === runName ? 'selected' : ''} value="${esc(n)}">${esc(n)}</option>`).join('');
  $('names').innerHTML = docs.map(d => `<option value="${esc(d.file_name)}"></option>`).join('');
  show(Number.isFinite(start) ? start : 0);
}

async function show(i) {
  if (!docs.length) return;
  index = Math.max(0, Math.min(i, docs.length - 1));
  $('pos').textContent = `Document ${index + 1} of ${docs.length}`;
  $('prev').disabled = index === 0; $('next').disabled = index >= docs.length - 1;
  history.replaceState(null, '', `/document?run=${encodeURIComponent(runName)}&i=${index}`);
  const r = await fetch(`/api/document?run=${encodeURIComponent(runName)}&i=${docs[index].i}`);
  if (!r.ok) return;
  render(await r.json());
}

function render(data) {
  const d = data.record, f = d.file || {}, p = d.processing || {}, pd = p.parse_details || {}, c = d.classification,
        t = d.template_match, b = d.business_metadata, reg = d.register, sm = data.extraction_summary, sm2 = d.source_metadata || {};
  const st = STATUS[p.status] || ['mis', p.status, ''];
  const stoppedBefore = STOPS_BEFORE_PARSE.includes(p.status), stoppedAtParse = STOPS_AT_PARSE.includes(p.status);
  const ocrCount = (pd.ocr_pages || []).length, ocr = ocrCount > 0;
  const textChars = (pd.page_text_chars || []).reduce((a, n) => a + n, 0);
  const stopReason = stoppedBefore ? `the document stopped at "${st[1].toLowerCase()}" before its text was read.` : stoppedAtParse ? `the document stopped at text extraction (${st[1].toLowerCase()}).` : 'an earlier step failed.';

  // Outcome summary sentence.
  let summary = `<b>${esc(st[1])}.</b> ${esc(st[2])}`;
  if (p.status === 'processed') {
    summary += ` It was identified as <b>${esc(c && c.family || 'unknown')}</b>` +
      (b && b.type_of_document && b.type_of_document.value ? ` (${esc(b.type_of_document.value)})` : '') +
      `, <b>${sm ? sm.extracted : 0} of ${sm ? sm.fields_total : 27}</b> metadata fields were found` +
      (t && t.best_template ? `, and the most similar template is <b>${esc(t.best_template)}</b>.` : `, and ${esc(label(t && t.status || 'no template').toLowerCase())}.`) +
      (ocr ? ' Text was read with OCR, so every value needs review.' : '');
  }
  $('outcome').className = 'outcome ' + (st[0] === 'mis' ? 'warn' : st[0]);
  $('outcome').innerHTML = `<h2>${esc(f.file_name)}</h2><p>${summary}</p>` + (p.reason ? `<p class="small"><b>Pipeline note:</b> ${esc(p.reason)}</p>` : '');

  const steps = [];
  const step = (state, title, what, happened, body = '') => steps.push(
    `<li class="step ${state}"><div class="head"><h2>${title}</h2>${pill(state === 'skip' ? 'mis' : state === 'err' ? 'err' : state === 'warn' ? 'warn' : 'ok', state === 'skip' ? 'not reached' : state === 'ok' ? 'done' : state === 'warn' ? 'attention' : 'failed')}</div>` +
    `<p class="what">${what}</p><div class="happened">${happened}</div>${body}</li>`);
  const notReached = why => `Not reached: ${why}`;

  // 1 Discovery
  step('ok', 'Found in the source',
    'The pipeline lists every file in the SharePoint library (in batches of item IDs, which avoids the 5,000-item limit) or in the local folder, and records its file details without downloading it.',
    `Found in <b>${esc(f.source)}</b>${f.location_library ? ' library <b>' + esc(f.location_library) + '</b>' : ''} as <b>${esc(f.file_name)}</b> (${f.size_bytes != null ? (f.size_bytes / 1024).toFixed(0) + ' KB' : 'size unknown'}).`,
    kv([['Document ID', f.document_id], ['Extension', f.file_extension || '(none)'], ['Created', f.created], ['Modified', f.modified], ['Version', f.version], ['Created by', sm2.created_by], ['Modified by', sm2.modified_by], ['Folder', f.location_folder || f.relative_path]]) +
    (f.location_url ? `<p><a target="_blank" rel="noopener noreferrer" href="${esc(f.location_url)}">Open in SharePoint ↗</a></p>` : ''));

  // 2 Register
  if (reg) {
    const rec = reg.record || {};
    step(reg.status === 'MATCHED' ? 'ok' : 'warn', 'Looked up in the document register',
      'The number before the first underscore in the file name is the register DocumentID. With --register-only, files not in the register are skipped before download.',
      reg.status === 'MATCHED' ? `Found in the register: DocumentID <b>${esc(reg.document_id)}</b>, contract <b>${esc(rec.ContractID)}</b>, registered as <b>${esc(rec.DocumentType)}</b>.`
        : `Register lookup: <b>${esc(label(reg.status))}</b>.`,
      kv([['Register name', rec.Name], ['Register type', rec.DocumentType], ['Class type', rec.Classtype], ['Register created', rec.CreationDate], ['Name matches file', reg.status === 'MATCHED' ? 'yes' : 'no']]));
  } else {
    step('skip', 'Looked up in the document register', 'Optional step (needs --register).', 'No register was used for this run.');
  }

  // 3 Download and checks
  if (['unsupported_format', 'skipped_size_limit', 'skipped_unchanged', 'listed'].includes(p.status)) {
    step('warn', 'Download and safety checks', 'Before downloading, the file type and size are checked. After downloading into memory, a SHA-256 fingerprint detects identical copies.', `<b>${esc(st[1])}.</b> ${esc(st[2])}`);
  } else if (p.status === 'duplicate_content') {
    step('warn', 'Download and safety checks', 'After downloading into memory, a SHA-256 fingerprint detects identical copies.', `Downloaded, but it is identical to <b>${esc(p.duplicate_of)}</b>, which was already processed.`, kv([['SHA-256', p.content_sha256]]));
  } else if (['download_error', 'access_denied'].includes(p.status)) {
    step('err', 'Download and safety checks', 'The file is downloaded into memory only.', `<b>${esc(st[1])}.</b> ${esc(p.reason)}`);
  } else {
    step('ok', 'Download and safety checks', 'The file is downloaded into memory only (never saved to disk), checked against the size limit, and fingerprinted with SHA-256 to catch duplicates.',
      'Downloaded into memory, within the size limit, not a duplicate.', kv([['SHA-256', p.content_sha256], ['Saved to disk', 'no']]));
  }

  // 4 Text extraction
  if (stoppedBefore) {
    step('skip', 'Text extraction (and OCR)', 'Reads the text layer of each page; scanned pages without text are read with the Windows OCR engine on this computer.', notReached(stopReason));
  } else {
    const chars = pd.page_text_chars || [], ocrPages = new Set(pd.ocr_pages || []);
    const max = Math.max(1, ...chars);
    const bars = chars.length ? '<div class="pages" aria-label="Characters per page">' + chars.map((n, k) => `<span class="${ocrPages.has(k + 1) ? 'o' : n ? '' : 'z'}" style="height:${Math.max(4, 60 * (ocrPages.has(k + 1) ? 1 : n / max))}px" title="Page ${k + 1}: ${ocrPages.has(k + 1) ? 'read with OCR' : n + ' characters of embedded text'}"></span>`).join('') + '</div><p class="small">One bar per page: blue = embedded text (height = characters), orange = read with OCR, grey = no text.</p>' : '';
    const how = ocr ? (pd.text_pages ? `Pages with embedded text were read directly; <b>${ocrCount}</b> scanned page(s) without text were read with OCR.` : `The PDF had no text layer, so all <b>${ocrCount}</b> page(s) were read with OCR.`)
      : f.file_extension === '.pdf' ? `Read directly from the PDF's text layer (${pd.text_pages || 0} of ${pd.page_count || 0} pages have text, <b>${textChars.toLocaleString()}</b> characters).` + (pd.ocr_pages_attempted === 0 || (pd.text_pages && pd.text_pages === pd.page_count) ? ' OCR was not needed because every page already had a text layer.' : '') : `Read directly from the ${esc(f.file_extension)} file.`;
    step(stoppedAtParse ? 'warn' : 'ok', 'Text extraction (and OCR)',
      'Reads the text layer of each page. Pages without text (scans) are rendered and read with the Windows OCR engine on this computer. At least 1,000 characters are needed to continue.',
      stoppedAtParse ? `${how}<br><b>${esc(st[1])}:</b> ${esc(st[2])}` : how,
      kv([['Method', ocr ? p.extraction_method : (f.file_extension === '.pdf' ? 'embedded_text' : p.extraction_method)], ['Pages', pd.page_count], ['Pages with embedded text', pd.text_pages], ['Embedded text characters', textChars || null], ['Pages read with OCR', ocrCount || null], ['Paragraphs / tables', pd.paragraph_count != null ? `${pd.paragraph_count} / ${pd.table_count}` : null], ['OCR error', pd.ocr_error]]) + bars);
  }

  const reached = p.status === 'processed' || p.status === 'error';
  // 5 Classification
  if (!c) {
    step('skip', 'Document type (classification)', 'Answers "what kind of document is this?" using title phrases first, then weighted keyword rules over 10 families.', notReached(stopReason));
  } else {
    const scores = Object.entries(c.all_scores || {}).sort((a, b) => b[1] - a[1]);
    const top = Math.max(1, ...scores.map(s => s[1]));
    step(c.family ? 'ok' : 'warn', 'Document type (classification)',
      'Answers "what kind of document is this?". If the title contains a known phrase (e.g. "CLINICAL TRIAL SAFETY REPORTING PROCEDURE") that decides it; otherwise every family gets points for its keywords and the highest wins.',
      c.family ? `Classified as <b>${esc(c.family)}</b> by <b>${c.method === 'TITLE' ? 'its title' : 'keyword scores'}</b>. Evidence: ${fmt(c.matched_terms)}.` : 'No family matched any title phrase or keyword, so the document is unclassified.',
      scores.length ? '<h3>Keyword score per family</h3><div class="wrap"><table><tbody>' + scores.map(([k, v]) => `<tr><td style="width:220px">${esc(k)}${k === c.family ? ' ' + pill('ok', 'chosen') : ''}</td><td><div class="bar"><span style="width:${100 * v / top}%"></span></div></td><td style="width:60px">${v}</td></tr>`).join('') + '</tbody></table></div>' : '');
  }

  // 6 Metadata
  if (!b) {
    step('skip', 'Metadata extraction', 'Extracts 27 fields, each with its value, the text it came from, how it was found, a confidence level and whether it needs review.', notReached(stopReason));
  } else {
    const names = Object.keys(b);
    const grouped = GROUPS.map(([title, list]) => [title, list || names.filter(n => !GROUPS.some(g => g[1] && g[1].includes(n)))]);
    const table = grouped.map(([title, list]) => `<h3>${title}</h3><div class="wrap"><table><thead><tr><th>Field</th><th>Value</th><th>How it was found</th><th>Confidence</th><th>Review</th><th>Evidence from the document</th></tr></thead><tbody>` +
      list.map(n => { const x = b[n] || {}; const rv = x.review_status === 'accepted' ? 'ok' : x.review_status === 'missing' ? 'mis' : 'warn';
        return `<tr><td><b>${esc(label(n))}</b></td><td>${fmt(x.value)}${x.alternatives && x.alternatives.length ? `<div class="small">Also found: ${x.alternatives.map(esc).join(', ')}</div>` : ''}${x.note ? `<div class="small">${esc(x.note)}</div>` : ''}</td><td class="small">${esc(x.value_type)}<br>${esc(x.source || '')}<br>${esc(x.method || '')}</td><td>${fmt(x.confidence)}</td><td>${pill(rv, label(x.review_status))}</td><td class="ev">${fmt(x.evidence)}</td></tr>`; }).join('') + '</tbody></table></div>').join('');
    step(sm && sm.extracted ? 'ok' : 'warn', 'Metadata extraction',
      'Extracts 27 fields with the repository\'s rules plus evidence rules. Each value is labelled <b>explicit</b> (stated in the text), <b>normalized</b> (stated, mapped to a standard term), <b>inferred</b> (derived, e.g. from the file name) or <b>missing</b>. Values read with OCR are always marked for review.',
      sm ? `Found <b>${sm.extracted} of ${sm.fields_total}</b> fields: ${sm.explicit} explicit, ${sm.normalized} normalized, ${sm.inferred} inferred. <b>${sm.review_required}</b> need review, ${sm.missing} not found.` : '',
      `<details ${index < 1 ? '' : ''} open><summary>All fields with evidence</summary>${table}</details>`);
  }

  // 7 Template matching
  if (!t) {
    step('skip', 'Template matching', 'Compares the document with every model template of its family and ranks them by text and heading similarity.', notReached(stopReason));
  } else {
    const ts = TEMPLATE_STATUS[t.status] || ['mis', ''];
    const cands = (t.best_template ? [{template: t.best_template, match_score: t.score, repository_score: (t.evidence || {}).repository_score, best: true}] : []).concat(t.alternatives || [], t.closest_reference_templates || []);
    const ev = t.evidence || {};
    step(ts[0] === 'ok' ? 'ok' : ts[0] === 'err' ? 'err' : 'warn', 'Template matching',
      `Only templates of the document's family are compared. Score = <b>0.75 × text similarity</b> (TF-IDF cosine between the document text and the template's text) <b>+ 0.25 × heading overlap</b> (share of the template's headings found in the document). Confidence: high = classified by title, score ≥ 0.45 and lead ≥ 0.10; medium = score ≥ 0.30 and lead ≥ 0.05; otherwise low.`,
      `<b>${esc(label(t.status))}.</b> ${esc(ts[1])}` + (t.note ? `<br><span class="small">${esc(t.note)}</span>` : ''),
      kv([['Best template', t.best_template], ['Match score', t.score], ['Lead over next', t.score_margin], ['Confidence', t.confidence], ['Text similarity', ev.text_score], ['Heading overlap', ev.heading_score], ['Extraction rule set', t.extraction_rule_set], ['Templates in this family', data.family_templates.length]]) +
      (cands.length ? '<h3>Templates compared</h3><div class="wrap"><table><thead><tr><th>Template</th><th>Match score</th><th>Repository score (old ranking)</th><th></th></tr></thead><tbody>' +
        cands.map(x => `<tr><td>${esc(x.template)}</td><td>${x.match_score ?? '—'}</td><td class="small">${x.repository_score ?? '—'}</td><td>${x.best ? pill('ok', 'best') : (t.closest_reference_templates || []).includes(x) ? pill('mis', 'reference only') : pill('mis', 'alternative')}</td></tr>`).join('') + '</tbody></table></div>' : ''));
  }

  // 8 Template structure and field links
  const mt = data.matched_template;
  if (!mt) {
    step('skip', 'Template fields filled', 'Links each extracted field to the matching fill-in placeholder of the matched template (e.g. protocol → "Add protocol number here").',
      t ? 'No template was assigned to this document, so there are no template fields to fill.' : notReached(stopReason));
  } else {
    const byPlaceholder = {};
    (data.template_links || []).forEach(l => { if (l.template_placeholder) (byPlaceholder[l.template_placeholder] = byPlaceholder[l.template_placeholder] || []).push(l); });
    const filled = (data.template_links || []).filter(l => l.status === 'filled').length, linked = (data.template_links || []).filter(l => l.status === 'filled' || l.status === 'not_filled').length;
    const found = mt.headings.filter(h => h.found_in_document).length;
    step(filled ? 'ok' : 'warn', 'Template fields filled',
      'A model template is a Word document with headings, fixed text and fill-in instructions (placeholders such as "Insert Name of CRO"). Each extracted field is linked to a placeholder by a fixed keyword table; the link shows correspondence, not proof the value was typed there.',
      `<b>${filled} of ${linked}</b> template fields that match an extracted field have a value. <b>${found} of ${mt.headings.length}</b> template headings appear in the document.`,
      '<h3>Field → template placeholder</h3><div class="wrap"><table><thead><tr><th>Field</th><th>Extracted value</th><th>Template placeholder</th><th>Result</th></tr></thead><tbody>' +
      (data.template_links || []).filter(l => l.status !== 'missing').map(l => { const x = (b || {})[l.field] || {}; const s = LINK[l.status];
        return `<tr><td><b>${esc(label(l.field))}</b></td><td>${fmt(x.value)}</td><td class="small">${l.template_placeholder ? '“' + esc(l.template_placeholder) + '”' : '—'}</td><td>${pill(s[0], s[1])}</td></tr>`; }).join('') + '</tbody></table></div>' +
      `<details><summary>Matched template structure: ${esc(mt.file_name)}</summary>` +
      kv([['Template type', mt.template_type], ['Paragraphs', mt.paragraph_count], ['Tables', mt.table_count], ['Headings', mt.headings.length], ['Placeholders', mt.placeholders.length], ['Keywords', mt.keywords_count], ['Fingerprint text', mt.fingerprint_chars + ' characters']]) +
      '<h3>Headings (✓ = also found in this document)</h3><div class="wrap" style="max-height:260px"><table><tbody>' + mt.headings.map(h => `<tr><td style="width:30px">${h.found_in_document ? pill('ok', '✓') : ''}</td><td>${esc(h.text)}</td></tr>`).join('') + '</tbody></table></div>' +
      '<h3>Placeholders and the fields that can fill them</h3><div class="wrap" style="max-height:300px"><table><thead><tr><th>Placeholder instruction</th><th>Fields that link to it</th><th>In this document</th></tr></thead><tbody>' +
      mt.placeholders.map(ph => { const links = byPlaceholder[ph.text] || []; return `<tr><td class="small">${esc(ph.text)}</td><td>${ph.can_link_fields.map(label).map(esc).join(', ') || '<span class="small">—</span>'}</td><td>${links.map(l => pill(LINK[l.status][0], label(l.field))).join(' ') || '<span class="small">—</span>'}</td></tr>`; }).join('') + '</tbody></table></div></details>');
  }

  // 9 Register cross-check
  if (reg && reg.document_type_check) {
    const ch = reg.document_type_check;
    step(ch === 'consistent' ? 'ok' : ch === 'mismatch' ? 'warn' : 'skip', 'Cross-check with the register',
      'Compares the register\'s DocumentType (Agreement, Summary, Contact List, Medicinal Product) with the pipeline\'s classification. "Summary" in the register also covers e-mails, memos and notifications.',
      ch === 'consistent' ? `Consistent: the register says <b>${esc((reg.record || {}).DocumentType)}</b> and the pipeline agrees.` :
      ch === 'mismatch' ? `<b>Mismatch:</b> the register says <b>${esc((reg.record || {}).DocumentType)}</b>, but the pipeline classified it as <b>${esc(c && c.family)}</b> / ${esc(b && b.type_of_document && b.type_of_document.value)}. One of them needs review.` :
      'Not comparable (no classification).');
  } else {
    step('skip', 'Cross-check with the register', 'Compares the register\'s document type with the pipeline\'s classification.', reg ? notReached(c ? 'the document could not be classified.' : stopReason) : 'No register was used for this run.');
  }

  // 10 Saved
  step('ok', 'Saved to the results', 'Each document is written immediately to results.partial.jsonl (so progress survives interruptions), then to results.json, results.csv and report.html when the run ends.',
    `Stored as document ${data.index + 1} of ${data.count} in run <b>${esc(data.run.name)}</b>.`);

  $('steps').innerHTML = steps.join('');
  $('raw').textContent = JSON.stringify(d, null, 2);
}

function pickExample(kind) {
  const tests = {
    processed_text: d => d.status === 'processed' && !d.method.includes('ocr'),
    processed_ocr: d => d.status === 'processed' && d.method.includes('ocr'),
    template: d => d.template_status === 'UNVERIFIED_CANDIDATE',
    no_template: d => d.template_status === 'NO_TEMPLATE_FOR_DOCUMENT_TYPE',
    mismatch: d => d.register_check === 'mismatch',
    insufficient_text: d => d.status === 'insufficient_text',
    unsupported_format: d => d.status === 'unsupported_format',
    duplicate_content: d => d.status === 'duplicate_content',
  };
  const k = docs.findIndex(tests[kind]);
  if (k >= 0) show(k); else alert('No document of that kind in this run.');
}

$('run').addEventListener('change', () => loadRun($('run').value));
$('prev').onclick = () => show(index - 1);
$('next').onclick = () => show(index + 1);
$('quick').addEventListener('change', e => { if (e.target.value) pickExample(e.target.value); e.target.value = ''; });
$('search').addEventListener('change', e => {
  const q = e.target.value.trim().toLowerCase(); if (!q) return;
  let k = docs.findIndex(d => d.file_name.toLowerCase() === q);
  if (k < 0) k = docs.findIndex(d => d.file_name.toLowerCase().startsWith(q + '_') || d.file_name.toLowerCase().includes(q));
  if (k >= 0) show(k); else alert('No document matches "' + e.target.value + '".');
});
const params = new URLSearchParams(location.search);
loadRun(params.get('run') || undefined, parseInt(params.get('i') || '0', 10));
})();
