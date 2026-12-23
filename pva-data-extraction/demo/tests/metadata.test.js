'use strict';
// Run from the project root: node --test "demo/tests/*.test.js"
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const ui = require('../metadata.js');

const ROOT = path.resolve(__dirname, '..', '..');
const PYTHON = process.env.PYTHON || 'python';

function loadPayload() {
  const script = 'import json,sys; sys.path.insert(0, "demo"); from server import build_documents_payload; '
    + 'print(json.dumps(build_documents_payload()))';
  return JSON.parse(execFileSync(PYTHON, ['-c', script], { cwd: ROOT, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 }));
}

function loadRawResults() {
  const script = 'import json; d=json.load(open("output/extraction_results.json", encoding="utf-8")); '
    + 'print(json.dumps([r["file_name"] for r in d]))';
  return JSON.parse(execFileSync(PYTHON, ['-c', script], { cwd: ROOT, encoding: 'utf8' }));
}

const payload = loadPayload();
const docs = payload.documents;

test('all production documents load and synthetic fixtures are excluded', () => {
  const names = loadRawResults();
  const production = names.filter(n => !n.startsWith('TEST_'));
  assert.equal(docs.length, production.length);
  assert.deepEqual(docs.map(d => d.name).sort(), production.sort());
  assert.equal(payload.excluded_fixtures, names.length - production.length);
  assert.ok(docs.every(d => !d.name.startsWith('TEST_')));
  const fixtureDoc = { ...docs[0], name: 'TEST_FIXTURE.docx' };
  assert.equal(ui.filterDocuments([fixtureDoc], {}).length, 0);
});

test('every document renders all 13 metadata fields', () => {
  for (const doc of docs) {
    assert.equal(doc.fields.length, 13, doc.name);
    const html = ui.renderDocument(doc);
    assert.equal((html.match(/<article class="fieldcard/g) || []).length, 13, doc.name);
    for (const label of payload.field_labels) assert.ok(html.includes(`<h3>${ui.escapeHtml(label)}</h3>`), `${doc.name}: ${label}`);
  }
});

test('missing values are shown as missing, not guessed', () => {
  const field = { label: 'Protocol', key: 'protocol', value: null, candidates: [], status: 'NOT_FOUND', evidence: null, review_reasons: [] };
  const doc = { obligations: [], organization_mentions: [] };
  const html = ui.renderField(field, doc);
  assert.match(html, /fieldcard missing/);
  assert.match(html, /No value extracted/);
  assert.match(html, /Not found/);
  assert.match(html, /No evidence recorded/);
});

test('candidate values stay separate from extracted values', () => {
  const field = { label: 'Third Party Type', key: 'third_party_type', value: null, candidates: ['Distributor'],
    status: 'PENDING_APPROVED_MAPPING', evidence: { page: 2, snippet: 'Distribution Agreement' }, review_reasons: [] };
  const html = ui.renderField(field, { obligations: [], organization_mentions: [] });
  const valueRow = html.split('Candidates (not confirmed)')[0];
  assert.ok(!valueRow.includes('Distributor'));
  assert.match(html, /Candidates \(not confirmed\)<\/span><div><span class="candidate">Distributor<\/span>/);
  assert.match(html, /Pending approved mapping/);
  const review = ui.renderField({ ...field, key: 'effective_date', value: '2008-01-14', status: 'REVIEW_REQUIRED' },
    { obligations: [], organization_mentions: [] });
  assert.match(review, /value requires review; not confirmed/);
  for (const doc of docs) {
    for (const f of doc.fields.filter(f => ['third_party_type', 'third_party_category', 'therapeutic_area', 'service_line_category'].includes(f.key))) {
      assert.equal(f.value, null, `${doc.name}: ${f.key} must stay unapproved`);
    }
  }
});

test('obligation records render as structured, escaped records with original wording', () => {
  const doc = docs.find(d => d.obligations.length > 0);
  assert.ok(doc, 'at least one document has obligations');
  const record = doc.obligations[0];
  const html = ui.renderObligation(record, 0);
  assert.match(html, /<details class="oblig">/);
  for (const label of ['Responsible party', 'Required action', 'Timeline', 'Trigger event', 'Source clause (original)', 'Source page', 'Review status']) {
    assert.ok(html.includes(label), label);
  }
  assert.ok(html.includes(ui.escapeHtml(record.source_clause)));
  assert.ok(!html.includes('{"responsible_party"'));
  const xss = ui.renderObligation({ ...record, source_clause: '<img src=x onerror=alert(1)>' }, 0);
  assert.ok(!xss.includes('<img'));
  const fieldHtml = ui.renderField(doc.fields.find(f => f.key === 'obligation'), doc);
  assert.match(fieldHtml, new RegExp(`${doc.obligations.length} obligation candidate`));
});

test('status badges use text and colour classes', () => {
  const expected = { EXTRACTED: 'extracted', REVIEW_REQUIRED: 'review', INFERRED_REVIEW: 'review',
    PENDING_APPROVED_MAPPING: 'pending', NOT_FOUND: 'notfound', NOT_APPLICABLE: 'notapplicable' };
  for (const [status, cls] of Object.entries(expected)) {
    const html = ui.badge(status);
    assert.match(html, new RegExp(`class="badge ${cls}"`));
    assert.ok(html.includes(ui.STATUS_BADGES[status].label));
    assert.ok(html.includes(status));
  }
});

test('search and filters narrow the document list', () => {
  const families = [...new Set(docs.map(d => d.family))];
  for (const family of families) {
    const filtered = ui.filterDocuments(docs, { family });
    assert.ok(filtered.length > 0 && filtered.every(d => d.family === family));
  }
  const target = docs[docs.length - 1];
  assert.deepEqual(ui.filterDocuments(docs, { query: target.name.toUpperCase() }).map(d => d.name), [target.name]);
  assert.ok(ui.filterDocuments(docs, { review: 'needs_review' }).every(d => d.counts.review > 0));
  assert.ok(ui.filterDocuments(docs, { review: 'pending_mapping' }).every(d => d.counts.pending_mapping > 0));
  assert.ok(ui.filterDocuments(docs, { review: 'has_missing' }).every(d => d.counts.missing > 0));
  assert.ok(ui.filterDocuments(docs, { review: 'no_review' }).every(d => d.counts.review + d.counts.pending_mapping === 0));
  assert.ok(ui.filterDocuments(docs, { processing: 'PROCESSED' }).every(d => d.processing_status === 'PROCESSED'));
  assert.equal(ui.filterDocuments(docs, { query: 'no-such-document-xyz' }).length, 0);
  assert.match(ui.renderRows([], null), /No documents match these filters/);
});

test('summary figures are calculated from the dataset', () => {
  const stats = ui.summarize(docs);
  assert.equal(stats.total, docs.length);
  assert.equal(stats.totalFields, docs.length * 13);
  const statuses = docs.flatMap(d => d.fields.map(f => f.status));
  assert.equal(stats.extracted, statuses.filter(s => s === 'EXTRACTED').length);
  assert.equal(stats.missing, statuses.filter(s => s === 'NOT_FOUND').length);
  assert.equal(stats.processed, docs.filter(d => d.processing_status === 'PROCESSED').length);
  assert.ok(stats.candidateAvailability > 0 && stats.candidateAvailability <= 100);
});
