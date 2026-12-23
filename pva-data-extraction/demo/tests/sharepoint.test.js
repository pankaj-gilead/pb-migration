'use strict';
// Run from the project root: node --test "demo/tests/*.test.js"
const test = require('node:test');
const assert = require('node:assert/strict');
const sp = require('../sharepoint.js');

const FIELD_LABELS = ['Obligation', 'Third Party Type', 'Third Party Category', 'Country/Territory',
  'Nature of Relationship', 'Therapeutic Area', 'Service Line Category', 'Type of Document',
  'Main Business Agreement', 'Organization', 'Protocol', 'Effective Date', 'Products'];

function candidate(rank, name, score, extra) {
  return { rank, template_id: `tpl_00000000000${rank}`, template_name: name.replace(/\.docx$/, ''), file_name: name,
    template_type: 'PVA_AGREEMENT', format: 'docx', score, match_method: 'fingerprint_match within detected family',
    verification_status: 'UNVERIFIED_CANDIDATE', preview_available: true, ...extra };
}

function template(identifier) {
  return { family: 'PVA_AGREEMENT', family_method: 'TITLE', template_identifier: identifier, match_score: identifier ? 0.3 : null,
    match_method: 'fingerprint_match within detected family', match_status: identifier ? 'UNVERIFIED_CANDIDATE' : 'NO_POSITIVE_MATCH',
    review_required: true, review_reason: 'Template candidates are unverified.',
    verification_status: identifier ? 'UNVERIFIED_CANDIDATE' : 'NO_TEMPLATE_MATCH',
    candidates: identifier ? [candidate(1, identifier, 0.3), candidate(2, 'Model v2.docx', 0.25)] : [] };
}

const SOURCE = { status: 'AVAILABLE', web_url: 'https://example.sharepoint.com/sites/s/Lib/documents/1_Agreement.pdf',
  drive_id: 'b!drive', item_id: '01ITEM' };
const NO_SOURCE = { status: 'SOURCE_LINK_UNAVAILABLE', web_url: null, drive_id: null, item_id: null };

function stages(overrides) {
  return { resolution: 'RESOLVED', retrieval: 'COMPLETED', parsing: 'COMPLETED', ocr: 'NOT_REQUIRED',
    template_matching: 'TEMPLATE_NOT_FOUND', metadata_extraction: 'SKIPPED_BY_DOCUMENT_TYPE', ...overrides };
}

const agreement = {
  document_id: 1, contract_id: 10, name: 'Agreement.pdf', classtype: 'PVA', document_type: 'Agreement',
  processing_status: 'PROCESSED', metadata_extraction_status: 'COMPLETED', retrieved_in_memory: true,
  overall_status: 'PROCESSED', stages: stages({ template_matching: 'CANDIDATE_FOUND', metadata_extraction: 'COMPLETED' }),
  template: template('Model v1.docx'), source: SOURCE, obligations: [], organization_mentions: [],
  fields: FIELD_LABELS.map((label, i) => ({ label, key: `k${i}`, value: i === 12 ? ['Product X'] : null,
    candidates: i === 1 ? ['Distributor'] : [], status: i === 12 ? 'EXTRACTED' : 'NOT_FOUND', evidence: null, review_reasons: [] })),
  counts: { extracted: 1, review: 0, pending_mapping: 0, missing: 12, not_applicable: 0, with_value_or_candidate: 2 },
};
const summary = {
  document_id: 2, contract_id: 11, name: 'Summary.pdf', classtype: 'CTSRP', document_type: 'Summary',
  processing_status: 'PROCESSED', metadata_extraction_status: 'SKIPPED_BY_DOCUMENT_TYPE', retrieved_in_memory: true,
  overall_status: 'PROCESSED', stages: stages({}), template: template(null), source: SOURCE,
};
const failed = {
  document_id: 3, contract_id: 11, name: 'Mail.msg', classtype: 'CTSRP', document_type: 'Summary',
  processing_status: 'UNSUPPORTED_FORMAT', metadata_extraction_status: 'SKIPPED_BY_DOCUMENT_TYPE', retrieved_in_memory: false,
  overall_status: 'FAILED', failure_stage: 'parsing', failure_reason: 'Unrecognized file format', retryable: false,
  stages: stages({ retrieval: 'NOT_ATTEMPTED', parsing: 'UNSUPPORTED_FORMAT', ocr: 'NOT_STARTED', template_matching: 'NOT_RUN' }),
  template: null,
};
const pending = {
  document_id: 4, contract_id: 12, name: 'Later.pdf', classtype: 'PVA', document_type: 'Agreement',
  processing_status: 'PENDING', metadata_extraction_status: 'NOT_RUN', retrieved_in_memory: false,
  overall_status: 'PENDING', stages: stages({ retrieval: 'NOT_STARTED', parsing: 'NOT_STARTED', ocr: 'NOT_STARTED',
    template_matching: 'NOT_STARTED', metadata_extraction: 'NOT_STARTED' }), template: null,
};
const docs = [agreement, summary, failed, pending];

test('summary figures reconcile: processed + pending + failed = inventory', () => {
  const s = sp.summarize(docs);
  assert.deepEqual(s, { total: 4, processed: 2, pending: 1, failed: 1, templateCompleted: 2, templateCandidates: 1,
    agreementsExtracted: 1, agreementsTotal: 2, nonAgreementsProcessed: 1, nonAgreementsTotal: 2, inMemory: 2 });
  assert.equal(s.processed + s.pending + s.failed, s.total);
});

test('pending documents render as not yet processed and processed Agreements fetch details', () => {
  const html = sp.renderDocument(pending);
  assert.match(html, /Not processed yet/);
  assert.doesNotMatch(html, /data-field="k\d+"/);
  assert.equal(sp.needsDetail({ ...agreement, fields: undefined }), true);
  assert.equal(sp.needsDetail(agreement), false);
  assert.equal(sp.needsDetail(summary), false);
});

test('filters by DocumentType, Classtype, overall status and search', () => {
  assert.deepEqual(sp.filterDocuments(docs, { documentType: 'Summary' }).map(d => d.document_id), [2, 3]);
  assert.deepEqual(sp.filterDocuments(docs, { classtype: 'PVA' }).map(d => d.document_id), [1, 4]);
  assert.deepEqual(sp.filterDocuments(docs, { processing: 'PENDING' }).map(d => d.document_id), [4]);
  assert.deepEqual(sp.filterDocuments(docs, { processing: 'FAILED' }).map(d => d.document_id), [3]);
  assert.deepEqual(sp.filterDocuments(docs, { query: 'model v1' }).map(d => d.document_id), [1]);
});

test('Agreements show stages, template matching and all 13 metadata fields', () => {
  const html = sp.renderDocument(agreement);
  assert.equal((html.match(/data-field="k\d+"/g) || []).length, 13);
  for (const label of FIELD_LABELS) assert.ok(html.includes(`<h3>${label}</h3>`), label);
  assert.match(html, /data-field="template"/);
  assert.match(html, /data-field="stages"/);
  assert.match(html, /Best template candidate<\/span><div>Model v1 <span class="badge review"/);
  assert.match(html, /Candidates \(not confirmed\)/);
  for (const key of ['DocumentID', 'ContractID', 'Filename', 'Classtype', 'DocumentType (inventory)',
    'SharePoint resolution', 'Retrieval', 'Parsing', 'OCR', 'Template matching', 'Metadata extraction',
    'Overall processing status']) assert.ok(html.includes(key), key);
});

test('non-Agreements show template matching and the not-applicable message', () => {
  const html = sp.renderDocument(summary);
  assert.doesNotMatch(html, /data-field="k\d+"/);
  assert.match(html, /data-field="template"/);
  assert.match(html, /Metadata extraction not applicable for this document type\./);
  assert.match(html, /TEMPLATE_NOT_FOUND/);
  const failedHtml = sp.renderDocument(failed);
  assert.match(failedHtml, /Template matching did not run/);
  assert.match(failedHtml, /Error details/);
  assert.match(failedHtml, /Unrecognized file format/);
});

test('rows escape names and show inventory columns', () => {
  const html = sp.renderRows([{ ...summary, name: '<b>x</b>' }], 2);
  assert.match(html, /&lt;b&gt;x&lt;\/b&gt;/);
  assert.match(html, /class="selected"/);
  assert.match(html, />CTSRP</);
});

test('Open Source Document uses the backend web URL with safe external-link attributes', () => {
  const row = sp.renderRows([agreement], null);
  assert.match(row, /<a class="btn small primary" href="https:\/\/example\.sharepoint\.com\/sites\/s\/Lib\/documents\/1_Agreement\.pdf" target="_blank" rel="noopener noreferrer">Open Source Document/);
  const detail = sp.renderDocument(agreement);
  assert.match(detail, /drive b!drive &middot; item 01ITEM/);
});

test('unavailable source link disables the button and shows SOURCE_LINK_UNAVAILABLE', () => {
  const html = sp.renderRows([{ ...summary, source: NO_SOURCE }], null);
  assert.match(html, /<button type="button" class="btn small" disabled aria-disabled="true">Open Source Document<\/button>/);
  assert.match(html, /SOURCE_LINK_UNAVAILABLE/);
  assert.doesNotMatch(html, /<a [^>]*>Open Source Document/);
  assert.match(sp.renderRows([{ ...summary, source: { status: 'AVAILABLE', web_url: 'javascript:alert(1)' } }], null), /disabled/);
});

test('template preview button only when a candidate exists; NO_TEMPLATE_MATCH otherwise', () => {
  const withCandidate = sp.renderRows([agreement], null);
  assert.match(withCandidate, /data-action="template"[^>]*>View Reference Template/);
  assert.match(withCandidate, /Unverified candidate/);
  assert.match(withCandidate, /data-action="details"/);
  const without = sp.renderRows([summary], null);
  assert.doesNotMatch(without, /View Reference Template/);
  assert.match(without, /NO_TEMPLATE_MATCH/);
  assert.match(sp.renderDocument(summary), /No template match/);
  assert.equal(sp.renderComparison(summary, 'tpl_000000000001'), '');
});

test('comparison shows source action, candidate selector and a sandboxed preview by template ID', () => {
  const html = sp.renderComparison(agreement, 'tpl_000000000002');
  assert.match(html, /SharePoint Source Document/);
  assert.match(html, /Local Reference Template/);
  assert.match(html, /<option value="tpl_000000000001">#1 Model v1/);
  assert.match(html, /<option value="tpl_000000000002" selected>#2 Model v2/);
  assert.match(html, /<iframe class="tplframe"[^>]*src="\/api\/templates\/tpl_000000000002\/preview" referrerpolicy="no-referrer">/);
  assert.match(html, /Open Source Document/);
  assert.match(sp.renderComparison(agreement), /View Reference Template/);  // nothing loaded until requested
  assert.doesNotMatch(sp.renderComparison(agreement), /<iframe/);
});

test('verification statuses are shown as reported, never upgraded', () => {
  assert.equal(sp.verification(agreement), 'UNVERIFIED_CANDIDATE');
  assert.equal(sp.verification(summary), 'NO_TEMPLATE_MATCH');
  assert.equal(sp.verification(failed), null);
  const verified = { ...agreement, template: { ...agreement.template, verification_status: 'VERIFIED_MATCH' } };
  assert.match(sp.renderDocument(verified), /Verified match/);
  assert.doesNotMatch(sp.renderDocument(agreement), /Verified match/);
  const noPreview = sp.renderPreviewFrame(candidate(1, 'Old.doc', 0.2, { preview_available: false, format: 'doc' }));
  assert.match(noPreview, /Preview unavailable/);
});

test('reference matching shows original and normalized values; candidates are not confirmed', () => {
  const M = require('../metadata.js');
  const reference = {
    summary: { field_status: 'REFERENCE_ALIAS_MATCHED' },
    values: [{ original_value: 'TRUVADA', origin: 'extracted', reference_value: 'Truvada (FTC/TDF)', match_type: 'ALIAS_NAME',
      status: 'REFERENCE_ALIAS_MATCHED', possible_references: [], review_reasons: [], evidence: { page: 1, snippet: 'Truvada tablets' } },
    { original_value: 'A1444040', origin: 'extracted', reference_value: null, match_type: 'OCR_VARIANT_SUSPECTED',
      status: 'REVIEW_REQUIRED', possible_references: ['AI444040'], review_reasons: ['Differs only by I/1'], evidence: null }],
    reference_candidates: [{ original_value: 'Ranexa', origin: 'reference_scan', reference_value: 'Ranexa', match_type: 'EXACT',
      status: 'REVIEW_REQUIRED', possible_references: [], review_reasons: ['not part of the extracted value'], evidence: { page: 3, snippet: 'Ranexa (ranolazine)' } }],
    excluded_mentions: { ORGANIZATION_NAME_OR_ADDRESS: ['United States'] },
  };
  const html = M.renderReference(reference);
  assert.match(html, /<td>TRUVADA<\/td>\s*<td>Truvada \(FTC\/TDF\)<\/td>/);
  assert.match(html, /Reference alias matched/);
  assert.match(html, /Possible: AI444040/);
  assert.match(html, /No source evidence/);
  assert.match(html, /candidates found in the source \(not confirmed, not part of the extracted value\)/);
  assert.match(html, /class="refcandidate"/);
  assert.match(html, /not human verification/);
  assert.doesNotMatch(html, /Verified match/);
  assert.match(html, /ORGANIZATION_NAME_OR_ADDRESS<\/b>: United States/);
  assert.equal(M.renderReference(undefined), '');
  const field = { label: 'Products', key: 'products', value: ['TRUVADA'], candidates: [], status: 'EXTRACTED', evidence: null, review_reasons: [], reference };
  assert.match(M.renderField(field, { obligations: [], organization_mentions: [] }), /Reference list matching/);
});
