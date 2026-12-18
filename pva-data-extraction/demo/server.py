"""Local-only document dashboard. Run: python demo/server.py from project root."""
import csv
import json
import mimetypes
import os
import sys
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, unquote, quote, parse_qsl

ROOT = Path(__file__).resolve().parent.parent
DEMO = Path(__file__).resolve().parent
DOCUMENTS = ROOT / 'documents'
REPOSITORY = ROOT / 'repository'
TEMPLATES = ROOT / 'templates' / 'downloaded_templates'
OUTPUT = ROOT / 'output'
PIPELINE_RUNS = Path(os.getenv('PVA_PIPELINE_OUTPUT_FOLDER', str(OUTPUT / 'pipeline_runs')))
HOST = '127.0.0.1'
PORT = int(os.getenv('PVA_DEMO_PORT', '8765'))
RUN_FILES = {'report.html': 'text/html; charset=utf-8', 'results.csv': 'text/csv; charset=utf-8',
             'results.json': 'application/json; charset=utf-8'}

sys.path.insert(0, str(ROOT))  # Reuse the pipeline's field-to-template mapping.
from src.template_matching.template_field_map import (extraction_summary, map_fields_to_template,  # noqa: E402
                                                      template_for_record)

_REPOSITORY_CACHE = {}
_FILE_CACHE = {}
_RESULT_CACHE = {}


def cached_json(path):
    """Parse a JSON file once; re-read only when its size or modification time changes."""
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    hit = _FILE_CACHE.get(path)
    if hit and hit[0] == key:
        return hit[1]
    with path.open(encoding='utf-8') as handle:
        data = json.load(handle)
    _FILE_CACHE[path] = (key, data)
    return data


def cached_partial(folder):
    path = folder / 'results.partial.jsonl'
    if not path.is_file():
        return []
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    hit = _FILE_CACHE.get(path)
    if hit and hit[0] == key:
        return hit[1]
    docs = read_partial(folder)
    _FILE_CACHE[path] = (key, docs)
    return docs


def run_version(chosen):
    folder = PIPELINE_RUNS / chosen['name']
    path = folder / ('results.partial.jsonl' if chosen['in_progress'] else 'results.json')
    stat = path.stat()
    return (chosen['name'], stat.st_mtime_ns, stat.st_size)


def template_repository():
    if 'data' not in _REPOSITORY_CACHE:
        try:
            with (REPOSITORY / 'template_repository.json').open(encoding='utf-8') as handle:
                _REPOSITORY_CACHE['data'] = json.load(handle)
        except (OSError, ValueError):
            _REPOSITORY_CACHE['data'] = None
    return _REPOSITORY_CACHE['data']


def load_run(runs, run_name):
    chosen = next((r for r in runs if r['name'] == run_name), runs[0]) if run_name else runs[0]
    if chosen['in_progress']:
        return chosen, {'documents': cached_partial(PIPELINE_RUNS / chosen['name'])}
    return chosen, cached_json(PIPELINE_RUNS / chosen['name'] / 'results.json')


def field_mapping(doc):
    """Template-field links, always recomputed so every run uses the current keyword rules
    (the stored copy may come from an older version, e.g. a run that was already going)."""
    fields = doc.get('business_metadata') or {}
    if not fields:
        return [], None
    mapping = map_fields_to_template(fields, template_for_record(doc, template_repository()))
    return mapping, extraction_summary(fields, mapping)


VALUE_CODES = {'explicit': 'e', 'normalized': 'n', 'inferred': 'i', 'missing': 'm'}
REVIEW_CODES = {'accepted': 'a', 'review_required': 'r', 'missing': 'm'}
TEMPLATE_CODES = {'filled': 'f', 'not_filled': 'u', 'extracted_only': 'x', 'missing': 'm'}


def field_results(run_name=None):
    """Compact per-document, per-field view for the field-extraction screen."""
    runs = [r for r in list_runs() if r['has_report'] or r['in_progress']]
    if not runs:
        return None
    chosen, report = load_run(runs, run_name)
    key = ('fields',) + run_version(chosen)
    if key in _RESULT_CACHE:
        return dict(_RESULT_CACHE[key], run=chosen, runs=[r['name'] for r in runs])
    field_names, docs, stats = [], [], {}
    for index, doc in enumerate(report.get('documents', [])):
        fields = doc.get('business_metadata') or {}
        mapping, summary = field_mapping(doc)
        link = {m['field']: m for m in mapping}
        for name in fields:
            if name not in field_names:
                field_names.append(name)
        cells = {}
        for name, data in fields.items():
            data = data or {}
            code = (VALUE_CODES.get(data.get('value_type'), 'm') + REVIEW_CODES.get(data.get('review_status'), 'm')
                    + TEMPLATE_CODES.get((link.get(name) or {}).get('status'), 'm'))
            cells[name] = code
            s = stats.setdefault(name, {'documents': 0, 'extracted': 0, 'explicit': 0, 'inferred': 0,
                                        'review_required': 0, 'template_linked': 0, 'template_filled': 0})
            s['documents'] += 1
            s['extracted'] += code[0] != 'm'
            s['explicit'] += code[0] in 'en'
            s['inferred'] += code[0] == 'i'
            s['review_required'] += code[1] == 'r'
            s['template_linked'] += code[2] in 'fu'
            s['template_filled'] += code[2] == 'f'
        file_info = doc.get('file') or {}
        template = doc.get('template_match') or {}
        docs.append({'i': index, 'file_name': file_info.get('file_name', ''),
                     'status': (doc.get('processing') or {}).get('status', ''),
                     'method': (doc.get('processing') or {}).get('extraction_method', ''),
                     'family': (doc.get('classification') or {}).get('family') or '',
                     'template': template.get('best_template') or '', 'template_status': template.get('status') or '',
                     'register_check': (doc.get('register') or {}).get('document_type_check') or '',
                     'summary': summary, 'cells': cells})
    _RESULT_CACHE[key] = {'fields': field_names, 'field_stats': stats, 'documents': docs}
    return {'run': chosen, 'runs': [r['name'] for r in runs], 'fields': field_names, 'field_stats': stats,
            'documents': docs}


def template_summary(template, matched_headings=None):
    """Template repository entry, trimmed for display."""
    if not template:
        return None
    from src.template_matching.template_field_map import FIELD_PLACEHOLDER_KEYWORDS
    placeholders = [p for p in template.get('placeholders', []) if isinstance(p, str)]
    linkable = {}
    for p in placeholders:
        low = p.casefold()
        fields = sorted({f for f, kws in FIELD_PLACEHOLDER_KEYWORDS.items() if any(k in low for k in kws)})
        if fields:
            linkable[p] = fields
    matched = set(matched_headings or [])
    return {
        'file_name': template.get('file_name'), 'template_name': template.get('template_name'),
        'template_type': template.get('template_type'), 'paragraph_count': template.get('paragraph_count'),
        'table_count': template.get('table_count'),
        'headings': [{'text': h, 'found_in_document': h in matched} for h in template.get('headings', [])],
        'placeholders': [{'text': p, 'can_link_fields': linkable.get(p, [])} for p in placeholders],
        'keywords_count': len(template.get('keywords', [])), 'keywords_sample': template.get('keywords', [])[:25],
        'fingerprint_chars': len(template.get('fingerprint_text', '') or ''),
        'fingerprint_excerpt': (template.get('fingerprint_text', '') or '')[:1200],
    }


def document_journey(run_name, index):
    """Everything recorded for one document, plus its matched template, for the journey page."""
    runs = [r for r in list_runs() if r['has_report'] or r['in_progress']]
    if not runs:
        return None
    chosen, report = load_run(runs, run_name)
    documents = report.get('documents', [])
    if not 0 <= index < len(documents):
        return None
    doc = documents[index]
    mapping, summary = field_mapping(doc)
    repository = template_repository() or []
    match = doc.get('template_match') or {}
    family = (doc.get('classification') or {}).get('family')
    best = template_for_record(doc, repository)
    return {
        'run': chosen, 'index': index, 'count': len(documents), 'record': doc,
        'template_links': mapping, 'extraction_summary': summary,
        'matched_template': template_summary(best, (match.get('evidence') or {}).get('matched_headings')),
        'family_templates': [t.get('file_name') for t in repository if family and t.get('template_type') == family],
    }


def templates_overview(run_name=None):
    """All model templates with structure counts and how often the chosen run matched each."""
    repository = template_repository() or []
    matched, scores = {}, {}
    runs = [r for r in list_runs() if r['has_report'] or r['in_progress']]
    chosen = None
    if runs:
        chosen, report = load_run(runs, run_name)
        for doc in report.get('documents', []):
            t = (doc.get('template_match') or {})
            if t.get('best_template'):
                matched[t['best_template']] = matched.get(t['best_template'], 0) + 1
                scores.setdefault(t['best_template'], []).append(float(t.get('score') or 0))
    out = []
    for t in repository:
        s = template_summary(t)
        name = t.get('file_name')
        s.update(documents_matched=matched.get(name, 0),
                 average_match_score=round(sum(scores[name]) / len(scores[name]), 3) if name in scores else None)
        out.append(s)
    from src.template_matching.template_field_map import FIELD_PLACEHOLDER_KEYWORDS
    from src.template_matching.template_match_service import (EXTRACTION_RULE_SETS, DOCUMENT_TYPES_WITHOUT_TEMPLATES,
                                                              TEXT_WEIGHT, HEADING_WEIGHT)
    return {'run': chosen, 'runs': [r['name'] for r in runs], 'templates': out,
            'field_keywords': FIELD_PLACEHOLDER_KEYWORDS, 'rule_sets': EXTRACTION_RULE_SETS,
            'types_without_templates': DOCUMENT_TYPES_WITHOUT_TEMPLATES,
            'weights': {'text': TEXT_WEIGHT, 'heading': HEADING_WEIGHT}}


def field_detail(run_name, index):
    runs = [r for r in list_runs() if r['has_report'] or r['in_progress']]
    if not runs:
        return None
    _, report = load_run(runs, run_name)
    documents = report.get('documents', [])
    if not 0 <= index < len(documents):
        return None
    doc = documents[index]
    mapping, summary = field_mapping(doc)
    link = {m['field']: m for m in mapping}
    rows = []
    for name, data in (doc.get('business_metadata') or {}).items():
        data = data or {}
        rows.append({'field': name, 'value': data.get('value'), 'value_type': data.get('value_type'),
                     'confidence': data.get('confidence'), 'review_status': data.get('review_status'),
                     'source': data.get('source'), 'method': data.get('method'), 'evidence': data.get('evidence'),
                     'note': data.get('note'), 'alternatives': data.get('alternatives'),
                     'template_placeholder': (link.get(name) or {}).get('template_placeholder'),
                     'template_status': (link.get(name) or {}).get('status')})
    return {'file': doc.get('file'), 'processing': {k: v for k, v in (doc.get('processing') or {}).items()
                                                     if k != 'parse_details'},
            'classification': doc.get('classification'), 'template_match': doc.get('template_match'),
            'register': doc.get('register'), 'summary': summary, 'fields': rows}


def list_runs():
    """Summaries of unified-pipeline runs (src/processing/document_pipeline.py)."""
    runs = []
    if not PIPELINE_RUNS.is_dir():
        return runs
    folders = [p for p in PIPELINE_RUNS.iterdir() if p.is_dir()]
    # Folder names are <source>_<YYYYmmdd_HHMMSS>; newest first regardless of source.
    for folder in sorted(folders, key=lambda p: p.name.split('_', 1)[-1], reverse=True):
        summary = {'name': folder.name, 'has_report': (folder / 'report.html').is_file(), 'in_progress': False}
        try:
            if (folder / 'results.json').is_file():
                run = cached_json(folder / 'results.json').get('run', {})
            elif (folder / 'run_info.json').is_file():
                # Run still in progress: count documents written so far to results.partial.jsonl.
                run = dict(cached_json(folder / 'run_info.json'))
                docs = cached_partial(folder)
                counts = {}
                for doc in docs:
                    status = (doc.get('processing') or {}).get('status', '')
                    counts[status] = counts.get(status, 0) + 1
                run.update(status_counts=counts, document_count=len(docs))
                summary['in_progress'] = True
            else:
                raise ValueError('no run data')
            summary.update(source=run.get('source'), started=run.get('started_at_utc', '')[:19],
                           location=run.get('site_url') or run.get('root') or '', library=run.get('library') or '',
                           counts=run.get('status_counts') or {}, total=run.get('document_count', 0),
                           expected=run.get('expected_documents'), errors=len(run.get('errors') or []))
        except (OSError, ValueError):
            summary['counts'] = {}
        runs.append(summary)
    return runs


def read_partial(folder):
    docs = []
    path = folder / 'results.partial.jsonl'
    if path.is_file():
        with path.open(encoding='utf-8') as handle:
            for line in handle:
                try:
                    docs.append(json.loads(line))
                except ValueError:
                    pass  # line still being written
    return docs


def run_rows(run_name=None):
    """Map a pipeline run (finished or in progress) into the dashboard's existing row format."""
    runs = [r for r in list_runs() if r['has_report'] or r['in_progress']]
    if not runs:
        return None
    chosen, report = load_run(runs, run_name)
    key = ('rows',) + run_version(chosen)
    if key in _RESULT_CACHE:
        return dict(_RESULT_CACHE[key], run=chosen, runs=[r['name'] for r in runs])

    def text(value):
        if value is None:
            return ''
        if isinstance(value, list):
            return '; '.join(str(v) for v in value)
        return str(value)

    rows = []
    for doc in report.get('documents', []):
        processing = doc.get('processing') or {}
        status = processing.get('status', '')
        meta = {k: (v or {}).get('value') for k, v in (doc.get('business_metadata') or {}).items()}
        template = doc.get('template_match') or {}
        file_info = doc.get('file') or {}
        review = doc.get('review') or {}
        rows.append({
            'i': len(rows),
            'file_name': file_info.get('file_name', ''),
            'status': PIPELINE_STATUS_GROUPS.get(status, 'SKIPPED'),
            'reason': f"{status}: {processing.get('reason')}" if processing.get('reason') else status,
            'pipeline_status': status,
            'extraction_method': processing.get('extraction_method', ''),
            'source': file_info.get('source', ''),
            'relative_path': file_info.get('relative_path', ''),
            'location_url': file_info.get('location_url', ''),
            'document_type': (doc.get('classification') or {}).get('family') or '',
            'template': '',
            'template_status': template.get('status', ''),
            'top_template_candidate': template.get('best_template') or '',
            'top_candidate_score': text(template.get('score')),
            'template_confidence': template.get('confidence') or '',
            'template_note': template.get('note') or '',
            'closest_reference_templates': text([c.get('template') for c in template.get('closest_reference_templates') or []]),
            'fields_requiring_review': text(review.get('fields_requiring_review')),
            'register_status': (doc.get('register') or {}).get('status', ''),
            'register_contract_id': text(((doc.get('register') or {}).get('record') or {}).get('ContractID')),
            'register_document_type': text(((doc.get('register') or {}).get('record') or {}).get('DocumentType')),
            'register_type_check': (doc.get('register') or {}).get('document_type_check', ''),
            'agreement_title': text(meta.get('agreement_title')),
            'type_of_document': text(meta.get('type_of_document')),
            'third_party_name': text(meta.get('third_party_name')),
            'effective_date': text(meta.get('effective_date')),
            'execution_date': text(meta.get('execution_date')),
            'related_agreement': text(meta.get('related_agreement')),
            'related_agreement_date': text(meta.get('related_agreement_date')),
            'version': text(meta.get('agreement_version')),
            'organization': text(meta.get('organization')),
            'products': text(meta.get('products')),
            'territory': text(meta.get('country_territory')),
            'protocol': text(meta.get('protocol')),
        })
    _RESULT_CACHE[key] = {'rows': rows, 'fields': PIPELINE_FIELDS}
    return {'run': chosen, 'rows': rows, 'fields': PIPELINE_FIELDS, 'runs': [r['name'] for r in runs]}


PIPELINE_STATUS_GROUPS = {'processed': 'PROCESSED', 'error': 'ERROR', 'parse_error': 'ERROR',
                          'download_error': 'ERROR', 'access_denied': 'ERROR'}
PIPELINE_FIELDS = ['file_name', 'status', 'pipeline_status', 'reason', 'extraction_method', 'source',
                   'relative_path', 'document_type', 'type_of_document', 'template_status',
                   'top_template_candidate', 'top_candidate_score', 'template_confidence', 'template_note',
                   'closest_reference_templates',
                   'fields_requiring_review', 'register_status', 'register_contract_id', 'register_document_type',
                   'register_type_check', 'agreement_title', 'third_party_name', 'effective_date',
                   'execution_date', 'related_agreement', 'related_agreement_date', 'version',
                   'organization', 'products', 'territory', 'protocol']


def runs_page():
    rows = []
    for run in list_runs():
        counts = ', '.join(f'{escape(k)}: {v}' for k, v in sorted(run.get('counts', {}).items())) or '—'
        link = (f'<a class="btn" href="/runs/{quote(run["name"])}/report.html">Open report</a> '
                f'<a class="btn" href="/runs/{quote(run["name"])}/results.csv">CSV</a>') if run['has_report'] \
            else ('<b>In progress</b> — open the overview dashboard to watch it' if run.get('in_progress') else 'No report')
        total = f'{run.get("total", 0)} / {run["expected"]}' if run.get('expected') else run.get('total', 0)
        rows.append(f'<tr><td><b>{escape(run["name"])}</b><br><small>{escape(run.get("started") or "")} UTC</small></td>'
                    f'<td>{escape(run.get("source") or "")}</td><td>{escape(run.get("location") or "")}'
                    f'<br><small>{escape(run.get("library") or "")}</small></td><td>{total}</td>'
                    f'<td>{counts}</td><td>{run.get("errors", 0)}</td><td>{link}</td></tr>')
    body = ''.join(rows) or ('<tr><td colspan="7">No runs yet. Run: python -m src.processing.document_pipeline '
                             '--source local --path documents</td></tr>')
    style = ('<style>body{font:14px/1.55 Segoe UI,Arial,sans-serif;background:#f3f6fb;color:#17263d;margin:0}'
             'header{background:#102a49;color:#fff;padding:22px 34px}header a{color:#bcd4ff}main{padding:24px 34px}'
             'table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e1e8f2;border-radius:12px}'
             'th{font-size:11px;text-transform:uppercase;color:#62758e;background:#f8fafd;text-align:left;padding:11px}'
             'td{padding:11px;border-top:1px solid #edf1f6;vertical-align:top}small{color:#64748b}'
             '.btn{display:inline-block;border:1px solid #cbd8ea;border-radius:8px;padding:5px 10px;color:#254366;'
             'text-decoration:none;font-weight:600;margin:2px 0}</style>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Pipeline runs</title>' + style +
            '</head><body><header><h1 style="margin:0">Pipeline runs</h1><p style="margin:4px 0 0">Local and '
            'SharePoint runs from output/pipeline_runs · <a href="/">Overview dashboard</a> · <a href="/document">Document journey</a> · <a href="/fields">Field extraction</a> · <a href="/data-model">Data structures</a> · <a href="/architecture">Architecture</a></p></header>'
            '<main><table><thead><tr><th>Run</th><th>Source</th><th>Location</th><th>Documents</th>'
            '<th>Status counts</th><th>Run errors</th><th>Open</th></tr></thead><tbody>' + body +
            '</tbody></table></main></body></html>').encode('utf-8')


def find_file(base, name):
    if not name or '\\' in name or '/' in name or name in ('.', '..'):
        return None
    candidate = base / name
    if candidate.is_file() and candidate.resolve().is_relative_to(base.resolve()):
        return candidate
    # Template repositories often store Word files in family subfolders.
    if base in (REPOSITORY, TEMPLATES) and base.is_dir():
        matches = [p for p in base.rglob(name) if p.is_file() and p.resolve().is_relative_to(base.resolve())]
        return matches[0] if len(matches) == 1 else None
    return None


def docx_preview(path, file_area):
    from docx import Document
    doc = Document(path)
    chunks = []
    for para in doc.paragraphs:
        if para.text.strip():
            chunks.append('<p>' + escape(para.text) + '</p>')
    for table in doc.tables:
        rows = []
        for row in table.rows:
            rows.append('<tr>' + ''.join('<td>' + escape(c.text) + '</td>' for c in row.cells) + '</tr>')
        chunks.append('<table>' + ''.join(rows) + '</table>')
    style = '<style>body{font:16px/1.6 Segoe UI,Arial,sans-serif;max-width:900px;margin:35px auto;padding:0 20px;color:#1c2c45}h1{font-size:23px}table{border-collapse:collapse;width:100%;margin:15px 0}td{border:1px solid #cbd5e1;padding:9px}p{white-space:pre-wrap}header{background:#eff6ff;padding:12px;border-radius:8px;color:#284d7a}</style>'
    return ('<!doctype html><html><head><meta charset="utf-8"><title>' + escape(path.name) +
            '</title>' + style + '</head><body><header>Read-only DOCX text preview. Original formatting may differ. <a href="/files/' + file_area + '/' + quote(path.name) + '">Open original document</a></header><h1>' + escape(path.name) + '</h1>' + ''.join(chunks) + '</body></html>').encode('utf-8')


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, content, content_type='text/plain; charset=utf-8'):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path in ('/', '/index.html'):
            return self.respond(200, (DEMO / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        if path in ('/runs', '/runs/'):
            return self.respond(200, runs_page(), 'text/html; charset=utf-8')
        if path in ('/fields', '/fields/'):
            return self.respond(200, (DEMO / 'fields.html').read_bytes(), 'text/html; charset=utf-8')
        if path in ('/architecture', '/architecture/'):
            return self.respond(200, (ROOT / 'docs' / 'architecture.html').read_bytes(), 'text/html; charset=utf-8')
        if path == '/vendor/mermaid.min.js':
            return self.respond(200, (ROOT / 'docs' / 'vendor' / 'mermaid.min.js').read_bytes(),
                                'text/javascript; charset=utf-8')
        if path.startswith('/static/'):
            name = path[len('/static/'):]
            types = {'.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8'}
            target = DEMO / 'static' / name
            if '/' in name or '\\' in name or target.suffix not in types or not target.is_file():
                return self.respond(404, b'Not found')
            return self.respond(200, target.read_bytes(), types[target.suffix])
        if path in ('/document', '/document/'):
            return self.respond(200, (DEMO / 'document.html').read_bytes(), 'text/html; charset=utf-8')
        if path in ('/data-model', '/data-model/'):
            return self.respond(200, (DEMO / 'data_model.html').read_bytes(), 'text/html; charset=utf-8')
        if path in ('/api/document', '/api/templates'):
            query = dict(parse_qsl(urlsplit(self.path).query))
            try:
                payload = (document_journey(query.get('run'), int(query.get('i', '0'))) if path == '/api/document'
                           else templates_overview(query.get('run')))
            except (OSError, ValueError) as exc:
                return self.respond(500, json.dumps({'error': f'Run unreadable: {type(exc).__name__}'}).encode(),
                                    'application/json')
            if payload is None:
                return self.respond(404, b'{"error":"No pipeline run or document found"}', 'application/json')
            return self.respond(200, json.dumps(payload, ensure_ascii=False, default=str).encode(),
                                'application/json; charset=utf-8')
        if path in ('/api/field-results', '/api/field-detail'):
            query = dict(parse_qsl(urlsplit(self.path).query))
            try:
                if path == '/api/field-results':
                    payload = field_results(query.get('run'))
                else:
                    payload = field_detail(query.get('run'), int(query.get('i', '-1')))
            except (OSError, ValueError) as exc:
                return self.respond(500, json.dumps({'error': f'Run unreadable: {type(exc).__name__}'}).encode(),
                                    'application/json')
            if payload is None:
                return self.respond(404, b'{"error":"No pipeline run or document found"}', 'application/json')
            return self.respond(200, json.dumps(payload, ensure_ascii=False, default=str).encode(),
                                'application/json; charset=utf-8')
        if path == '/api/pipeline-results':
            query = dict(parse_qsl(urlsplit(self.path).query))
            try:
                payload = run_rows(query.get('run'))
            except (OSError, ValueError) as exc:
                return self.respond(500, json.dumps({'error': f'Run unreadable: {type(exc).__name__}'}).encode(),
                                    'application/json')
            if payload is None:
                return self.respond(404, b'{"error":"No pipeline runs yet. Run python -m src.processing.document_pipeline"}',
                                    'application/json')
            return self.respond(200, json.dumps(payload, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        if path.startswith('/runs/'):
            parts = path.split('/')
            if len(parts) != 4 or parts[3] not in RUN_FILES or not parts[2] or parts[2] in ('.', '..'):
                return self.respond(404, b'Not found')
            target = PIPELINE_RUNS / parts[2] / parts[3]
            if not target.is_file() or not target.resolve().is_relative_to(PIPELINE_RUNS.resolve()):
                return self.respond(404, b'Run file not found')
            return self.respond(200, target.read_bytes(), RUN_FILES[parts[3]])
        if path == '/api/results':
            csv_path = OUTPUT / 'extraction_results.csv'
            if not csv_path.is_file():
                return self.respond(404, b'{"error":"Run bulk_processor to create output/extraction_results.csv"}', 'application/json')
            with csv_path.open(encoding='utf-8-sig', newline='') as handle:
                rows = list(csv.DictReader(handle))
            return self.respond(200, json.dumps({'rows': rows}, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        if path.startswith('/files/') or path.startswith('/preview/'):
            parts = path.split('/')
            if len(parts) != 4 or parts[2] not in ('documents', 'repository', 'templates', 'output'):
                return self.respond(404, b'Not found')
            base = {'documents': DOCUMENTS, 'repository': REPOSITORY, 'templates': TEMPLATES, 'output': OUTPUT}[parts[2]]
            target = find_file(base, parts[3])
            if target is None:
                return self.respond(404, b'File not found in local project folder')
            if path.startswith('/preview/') and target.suffix.lower() == '.docx':
                try:
                    return self.respond(200, docx_preview(target, parts[2]), 'text/html; charset=utf-8')
                except Exception as exc:
                    return self.respond(500, f'DOCX preview unavailable: {exc}'.encode())
            if target.suffix.lower() not in ('.pdf', '.docx', '.csv', '.json'):
                return self.respond(403, b'File type not allowed')
            mime = {'.pdf':'application/pdf','.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','.csv':'text/csv; charset=utf-8','.json':'application/json'}[target.suffix.lower()]
            return self.respond(200, target.read_bytes(), mime)
        return self.respond(404, b'Not found')


def main():
    print('Document dashboard: http://127.0.0.1:' + str(PORT))
    print('Local only. Ctrl+C to stop. No SharePoint access required.')
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == '__main__':
    main()
