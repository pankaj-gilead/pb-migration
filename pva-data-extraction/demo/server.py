"""Local-only document dashboard. Run: python demo/server.py from project root."""
import csv
import json
import mimetypes
import os
import sys
import threading
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, unquote, quote

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # shared status rules in src/processing/sharepoint_status.py
DEMO = Path(__file__).resolve().parent
DOCUMENTS = ROOT / 'documents'
REPOSITORY = ROOT / 'repository'
TEMPLATES = ROOT / 'templates' / 'downloaded_templates'
OUTPUT = ROOT / 'output'
HOST = '127.0.0.1'
PORT = int(os.getenv('PVA_DEMO_PORT', '8765'))
# Front-end assets the server may return; anything else under demo/ stays private.
STATIC_FILES = {
    'styles.css': 'text/css; charset=utf-8',
    'metadata.css': 'text/css; charset=utf-8',
    'metadata.js': 'text/javascript; charset=utf-8',
    'sharepoint.js': 'text/javascript; charset=utf-8',
}
FIELDS = (
    ('Obligation', 'obligation', None),
    ('Third Party Type', 'third_party_type', 'third_party_type_candidates'),
    ('Third Party Category', 'third_party_category', 'third_party_category_candidates'),
    ('Country/Territory', 'territory', 'territory_candidates'),
    ('Nature of Relationship', 'nature_of_relationship', 'relationship_candidates'),
    ('Therapeutic Area', 'therapeutic_area', 'therapeutic_area_candidates'),
    ('Service Line Category', 'service_line_category', 'service_line_category_candidates'),
    ('Type of Document', 'type_of_document', None),
    ('Main Business Agreement', 'main_business_agreement', 'main_business_agreement_candidates'),
    ('Organization', 'organization', None),
    ('Protocol', 'protocol', 'protocol_candidates'),
    ('Effective Date', 'effective_date', 'effective_date_candidates'),
    ('Products', 'products', 'additional_product_identifiers'),
)
OBLIGATION_KEYS = (
    'responsible_party', 'responsible_parties', 'action', 'reporting_timeline', 'timeline_value',
    'timeline_unit', 'trigger_event', 'reporting_table_reference', 'timeline_resolution',
    'additional_timeline_expressions', 'source_clause', 'normalized_clause', 'page',
    'additional_source_pages', 'ocr_flags', 'normalization_status', 'review_reasons', 'extraction_status',
)
MENTION_KEYS = ('name', 'role', 'contracting_party', 'page', 'snippet')


def _read_csv(name):
    path = OUTPUT / name
    if not path.is_file():
        return []
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def _as_list(value):
    if value in (None, '', [], {}):
        return []
    return value if isinstance(value, list) else [value]


def _evidence(metadata, key, candidate_key):
    records = metadata.get('field_evidence') or {}
    fallbacks = ('document_type',) if key == 'type_of_document' else ()
    for name in (key, candidate_key, *fallbacks):
        record = records.get(name) if name else None
        if record and record.get('snippet'):
            return {'page': record.get('page'), 'snippet': record.get('snippet'),
                    'note': record.get('note') or ''}
    return None


def _review_reasons():
    reasons = {}
    for row in _read_csv('final_six_fields_validation.csv'):
        if row.get('Review reason'):
            reasons.setdefault((row['Document'], row['Metadata field']), []).append(
                f"{row['Validation result']}: {row['Review reason']}")
    for row in _read_csv('territory_protocol_audit.csv'):
        if row.get('Missing reason'):
            reasons.setdefault((row['Document'], row['Metadata field']), []).append(
                f"{row['Classification'] or row['Current status']}: {row['Missing reason']}")
    return reasons


def _metadata_view(name, metadata, reasons):
    """All 13 fields with value, candidates, status, evidence and review reasons."""
    statuses = metadata.get('field_review_statuses') or {}
    fields = []
    for label, key, candidate_key in FIELDS:
        status = statuses.get(label, 'NOT_FOUND')
        value = metadata.get(key)
        if key == 'type_of_document' and not value:
            value = metadata.get('document_type')  # results produced before type_of_document existed
        field_reasons = list(reasons.get((name, label), []))
        record = (metadata.get('field_evidence') or {}).get(key) or {}
        if record.get('review_reason'):
            field_reasons.insert(0, record['review_reason'])
        if key == 'effective_date' and metadata.get('effective_date_review_reason'):
            field_reasons.insert(0, metadata['effective_date_review_reason'])
        if status == 'PENDING_APPROVED_MAPPING':
            field_reasons.append('Candidate awaiting an approved business mapping')
        elif status == 'INFERRED_REVIEW':
            field_reasons.append('Inferred candidate (e.g. product to therapeutic area); needs approval')
        fields.append({
            'label': label,
            'key': key,
            'value': None if key == 'obligation' else (value if value not in ('', [], {}) else None),
            'candidates': _as_list(metadata.get(candidate_key)) if candidate_key else [],
            'status': status,
            'evidence': _evidence(metadata, key, candidate_key),
            'review_reasons': list(dict.fromkeys(field_reasons)),
            'reference': ((metadata.get('reference_matching') or {}).get('fields') or {}).get(key),
        })
    obligations = [
        {k: item.get(k) for k in OBLIGATION_KEYS} for item in metadata.get('obligation') or []
    ]
    mentions = [
        {k: item.get(k) for k in MENTION_KEYS} for item in metadata.get('organization_mentions') or []
    ]
    field_statuses = [field['status'] for field in fields]
    return {
        'fields': fields,
        'obligations': obligations,
        'organization_mentions': mentions,
        'counts': {
            'extracted': field_statuses.count('EXTRACTED'),
            'review': field_statuses.count('REVIEW_REQUIRED') + field_statuses.count('INFERRED_REVIEW'),
            'pending_mapping': field_statuses.count('PENDING_APPROVED_MAPPING'),
            'missing': field_statuses.count('NOT_FOUND'),
            'not_applicable': field_statuses.count('NOT_APPLICABLE'),
            'with_value_or_candidate': sum(
                1 for field, (_, key, _) in zip(fields, FIELDS)
                if field['status'] != 'NOT_APPLICABLE'
                and (field['value'] is not None or field['candidates']
                     or (key == 'obligation' and obligations)
                     or (key == 'organization' and mentions))
            ),
        },
    }


def build_documents_payload():
    """Read-only, allow-listed view of output/extraction_results.json.

    Production documents only (synthetic TEST_* fixtures excluded). Returns
    extracted values, candidates, statuses, evidence snippets and review reasons;
    never document text or file-system paths.
    """
    json_path = OUTPUT / 'extraction_results.json'
    with json_path.open(encoding='utf-8') as handle:
        results = json.load(handle)
    reasons = _review_reasons()
    documents = []
    fixtures = 0
    for result in results:
        name = result.get('file_name', '')
        if name.startswith('TEST_'):
            fixtures += 1
            continue
        metadata = result.get('metadata') or {}
        documents.append({
            'name': name,
            'family': metadata.get('document_type') or result.get('document_type'),
            'processing_status': result.get('status'),
            'processing_reason': result.get('reason') or '',
            **_metadata_view(name, metadata, reasons),
        })
    documents.sort(key=lambda d: d['name'].casefold())
    return {
        'source': 'output/extraction_results.json',
        'generated_at': json_path.stat().st_mtime,
        'field_labels': [label for label, _, _ in FIELDS],
        'excluded_fixtures': fixtures,
        'documents': documents,
    }


SHAREPOINT_RESULTS = OUTPUT / 'sharepoint' / 'sharepoint_results.json'
SHAREPOINT_RESOLUTION = OUTPUT / 'sharepoint' / 'sharepoint_inventory_resolution.csv'
SOURCE_LINKS = OUTPUT / 'sharepoint' / 'sharepoint_source_links.json'
from config.settings import TEMPLATE_FOLDER, TEMPLATE_REPOSITORY_FILE  # noqa: E402  same inventory as the matcher
_CATALOG_CACHE = {'key': None, 'catalog': {}}


def template_catalog():
    """Catalog of the matcher's templates (template_repository.json), cached by mtime."""
    from src.template_matching.template_catalog import load_catalog
    key = (_mtime(TEMPLATE_REPOSITORY_FILE), str(TEMPLATE_FOLDER))
    if _CATALOG_CACHE['key'] != key:
        _CATALOG_CACHE.update(key=key, catalog=load_catalog(TEMPLATE_REPOSITORY_FILE, TEMPLATE_FOLDER))
    return _CATALOG_CACHE['catalog']


def template_preview(template_id):
    """(status, body, content type) for an approved template ID; never a path."""
    from src.template_matching.template_catalog import TEMPLATE_ID, resolve_template_file
    if not TEMPLATE_ID.match(template_id or ''):
        return 404, json.dumps({'error': 'UNKNOWN_TEMPLATE'}).encode(), 'application/json'
    entry = template_catalog().get(template_id)
    if entry is None:
        return 404, json.dumps({'error': 'UNKNOWN_TEMPLATE'}).encode(), 'application/json'
    path = resolve_template_file(entry['file_name'], TEMPLATE_FOLDER)
    if path is None:
        return 404, json.dumps({'error': 'TEMPLATE_FILE_MISSING'}).encode(), 'application/json'
    try:
        if path.suffix.lower() == '.pdf':
            return 200, path.read_bytes(), 'application/pdf'
        if path.suffix.lower() == '.docx':
            return 200, template_docx_html(path, entry), 'text/html; charset=utf-8'
    except PermissionError:
        # Typically the template is open in Word, which locks the file.
        return 409, template_message_html(entry, 'TEMPLATE_FILE_LOCKED',
                                          'The template file is locked (for example, open in Microsoft Word). '
                                          'Close it and reload the preview.'), 'text/html; charset=utf-8'
    except (OSError, ValueError, KeyError) as exc:
        return 422, template_message_html(entry, 'TEMPLATE_UNREADABLE',
                                          f'The template file could not be read ({type(exc).__name__}).'), 'text/html; charset=utf-8'
    return 415, json.dumps({'error': 'PREVIEW_UNSUPPORTED', 'format': entry['format']}).encode(), 'application/json'


def template_message_html(entry, code, message):
    return ('<!doctype html><html><head><meta charset="utf-8"><style>body{font:15px Segoe UI,Arial,sans-serif;margin:24px;color:#7a2e0e}'
            'b{color:#1c2c45}</style></head><body><p><b>' + escape(code) + '</b></p><p>' + escape(message)
            + '</p><p>Template: ' + escape(entry['template_name']) + '</p></body></html>').encode('utf-8')


def template_docx_html(path, entry):
    """Read-only, escaped text rendering of a DOCX template (no scripts, no links)."""
    from docx import Document
    doc = Document(path)
    chunks = [f'<p>{escape(p.text)}</p>' for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        rows = ''.join('<tr>' + ''.join(f'<td>{escape(c.text)}</td>' for c in row.cells) + '</tr>' for row in table.rows)
        chunks.append(f'<table>{rows}</table>')
    style = ('<style>body{font:15px/1.6 Segoe UI,Arial,sans-serif;margin:24px;color:#1c2c45}'
             'table{border-collapse:collapse;width:100%;margin:14px 0}td{border:1px solid #cbd5e1;padding:7px;vertical-align:top}'
             'p{white-space:pre-wrap;margin:6px 0}header{background:#eff6ff;padding:10px 12px;border-radius:8px;color:#284d7a;margin-bottom:14px}</style>')
    header = (f'<header>Local reference template (read-only text preview; layout may differ): '
              f'<b>{escape(entry["template_name"])}</b> &middot; {escape(entry["template_type"] or "")}</header>')
    return ('<!doctype html><html><head><meta charset="utf-8"><title>' + escape(entry['template_name'])
            + '</title>' + style + '</head><body>' + header + ''.join(chunks) + '</body></html>').encode('utf-8')
TEMPLATE_KEYS = (
    'family', 'family_method', 'family_score', 'match_method', 'template_identifier',
    'match_score', 'match_status', 'review_required', 'review_reason',
)
_SP_CACHE = {'key': None, 'payload': None, 'details': None}
_SP_LOCK = threading.Lock()


def _mtime(path):
    return path.stat().st_mtime if path.is_file() else None


def _sharepoint_document(result):
    template = result.get('template_matching') or None
    return {
        'document_id': result.get('document_id'),
        'contract_id': result.get('contract_id'),
        'name': result.get('name') or '',
        'classtype': result.get('classtype'),
        'document_type': result.get('document_type'),
        'creation_date': result.get('creation_date'),
        'resolution_status': result.get('resolution_status'),
        'processing_status': result.get('processing_status'),
        'processing_reason': result.get('processing_reason') or '',
        'retrieved_in_memory': bool(result.get('retrieved_in_memory')),
        'processed_at': result.get('processed_at'),
        'template': None if template is None else {
            **{k: template.get(k) for k in TEMPLATE_KEYS},
            'candidates': [
                {'template': c.get('template'), 'score': c.get('score')}
                for c in template.get('candidates') or []
            ],
        },
        'metadata_extraction_status': result.get('metadata_extraction_status'),
        'field_statuses': result.get('field_review_statuses') or {},
    }


def _pending_document(row):
    """Inventory record not processed yet (from the resolution report)."""
    resolved = row.get('ResolutionStatus') == 'RESOLVED'
    document_type = row.get('DocumentType') or None
    return {
        'document_id': int(row['DocumentID']) if row.get('DocumentID', '').isdigit() else None,
        'contract_id': int(row['ContractID']) if row.get('ContractID', '').isdigit() else None,
        'name': row.get('Name') or '',
        'classtype': row.get('Classtype') or None,
        'document_type': document_type,
        'creation_date': None,
        'resolution_status': row.get('ResolutionStatus'),
        'processing_status': 'PENDING' if resolved else row.get('ResolutionStatus'),
        'processing_reason': '' if resolved else 'Not fetched: inventory record did not resolve to exactly one SharePoint file',
        'retrieved_in_memory': False,
        'processed_at': None,
        'template': None,
        'metadata_extraction_status': 'NOT_RUN' if document_type == 'Agreement' else 'SKIPPED_BY_DOCUMENT_TYPE',
        'field_statuses': {},
    }


def _sharepoint_data():
    """(list payload, details by DocumentID), cached until either source file changes.

    The list covers every inventory record with stage statuses and a mutually
    exclusive overall status (src/processing/sharepoint_status.py); 13-field
    details for Agreements are served per document to keep the list small.
    SharePoint IDs, ETags, folder paths and document text are never returned.
    """
    from src.processing.sharepoint_status import collect, reconcile
    from src.sharepoint.source_links import load_source_links, source_link
    from src.template_matching.template_catalog import describe_candidates, verification_status

    key = (_mtime(SHAREPOINT_RESULTS), _mtime(SHAREPOINT_RESOLUTION), _mtime(SOURCE_LINKS),
           _mtime(TEMPLATE_REPOSITORY_FILE))
    with _SP_LOCK:
        if _SP_CACHE['key'] == key:
            return _SP_CACHE['payload'], _SP_CACHE['details']
    stored = {}
    if SHAREPOINT_RESULTS.is_file():
        with SHAREPOINT_RESULTS.open(encoding='utf-8') as handle:
            stored = json.load(handle)
    rows = []
    if SHAREPOINT_RESOLUTION.is_file():
        with SHAREPOINT_RESOLUTION.open(encoding='utf-8-sig', newline='') as handle:
            rows = list(csv.DictReader(handle))
    links = load_source_links(SOURCE_LINKS)
    catalog = template_catalog()
    entries = collect(stored.get('documents') or {}, rows)
    documents, details = [], {}
    for entry in entries:
        result = entry['result']
        document = _sharepoint_document(result) if result else _pending_document(entry['row'])
        unique_id = ((result or {}).get('sharepoint') or {}).get('unique_id') or entry['row'].get('UniqueId')
        template = document.get('template')
        if template is not None:
            raw = template['candidates']
            template['candidates'] = describe_candidates(raw, catalog, template.get('match_method'))
            template['verification_status'] = verification_status(raw)
        document.update(
            document_type=entry['document_type'],
            stages=entry['stages'],
            overall_status=entry['overall_status'],
            failure_stage=entry['failure_stage'],
            failure_reason=entry['failure_reason'],
            retryable=entry['retryable'],
            source=source_link(unique_id, links),
        )
        if result and result.get('metadata_extraction_status') == 'COMPLETED':
            view = _metadata_view(document['name'], result.get('metadata') or {}, {})
            details[document['document_id']] = {**document, **view}
            document['counts'] = view['counts']
        documents.append(document)
    last_run = stored.get('last_run') or {}
    payload = {
        'source': 'output/sharepoint/sharepoint_results.json + sharepoint_inventory_resolution.csv',
        'generated_at': max(m for m in key if m is not None),
        'field_labels': [label for label, _, _ in FIELDS],
        'last_run': {k: last_run.get(k) for k in ('completed_at', 'summary', 'resolution', 'site', 'library')},
        'reconciliation': reconcile(entries),
        'documents': documents,
    }
    with _SP_LOCK:
        _SP_CACHE.update(key=key, payload=payload, details=details)
    return payload, details


def build_sharepoint_payload():
    return _sharepoint_data()[0]


def build_sharepoint_document(document_id):
    payload, details = _sharepoint_data()
    if document_id in details:
        return details[document_id]
    return next((d for d in payload['documents'] if d['document_id'] == document_id), None)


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
    def respond(self, code, content, content_type='text/plain; charset=utf-8', headers=None):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def local_request(self):
        """The dashboard has no login; access is limited to this machine.

        Requests must come from the loopback interface and name a local host,
        which also blocks DNS-rebinding pages from reading the API.
        """
        host = (self.headers.get('Host') or '').rsplit(':', 1)[0].strip('[]').lower()
        return self.client_address[0] in ('127.0.0.1', '::1') and host in ('127.0.0.1', 'localhost', '::1')

    def do_GET(self):
        if not self.local_request():
            return self.respond(403, b'Forbidden: local access only')
        path = unquote(urlsplit(self.path).path)
        if path == '/api/templates':
            # Catalog entries carry template IDs and file names, never paths.
            return self.respond(200, json.dumps({'templates': list(template_catalog().values())},
                                                ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        if path.startswith('/api/templates/'):
            parts = path.split('/')
            if len(parts) != 5 or parts[4] != 'preview':
                return self.respond(404, b'{"error":"UNKNOWN_TEMPLATE"}', 'application/json')
            code, body, content_type = template_preview(parts[3])
            # The HTML preview is escaped text; its CSP blocks scripts, objects,
            # forms and every other resource type, and only this application may
            # frame it. (A CSP/iframe sandbox makes browsers refuse the frame.)
            headers = {'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'",
                       'X-Frame-Options': 'SAMEORIGIN'}
            if content_type == 'application/pdf':
                headers = {'Content-Security-Policy': "frame-ancestors 'self'", 'X-Frame-Options': 'SAMEORIGIN',
                           'Content-Disposition': 'inline'}
            return self.respond(code, body, content_type, headers)
        if path in ('/', '/index.html'):
            return self.respond(200, (DEMO / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        if path in ('/metadata', '/metadata.html'):
            return self.respond(200, (DEMO / 'metadata.html').read_bytes(), 'text/html; charset=utf-8')
        if path in ('/sharepoint', '/sharepoint.html'):
            return self.respond(200, (DEMO / 'sharepoint.html').read_bytes(), 'text/html; charset=utf-8')
        if path == '/api/sharepoint/documents':
            if not (SHAREPOINT_RESULTS.is_file() or SHAREPOINT_RESOLUTION.is_file()):
                return self.respond(404, b'{"error":"No SharePoint results yet. Run python -m src.processing.sharepoint_processor"}', 'application/json')
            try:
                payload = build_sharepoint_payload()
            except (OSError, ValueError) as exc:
                return self.respond(500, json.dumps({'error': f'Unable to read SharePoint results: {type(exc).__name__}'}).encode(), 'application/json')
            return self.respond(200, json.dumps(payload, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        if path.startswith('/api/sharepoint/documents/'):
            identifier = path.rsplit('/', 1)[-1]
            if not identifier.isdigit():
                return self.respond(404, b'{"error":"Unknown document"}', 'application/json')
            try:
                document = build_sharepoint_document(int(identifier))
            except (OSError, ValueError) as exc:
                return self.respond(500, json.dumps({'error': f'Unable to read SharePoint results: {type(exc).__name__}'}).encode(), 'application/json')
            if document is None:
                return self.respond(404, b'{"error":"Unknown document"}', 'application/json')
            return self.respond(200, json.dumps(document, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        if path.startswith('/static/'):
            name = path[len('/static/'):]
            if name not in STATIC_FILES:
                return self.respond(404, b'Not found')
            return self.respond(200, (DEMO / name).read_bytes(), STATIC_FILES[name])
        if path == '/api/documents':
            if not (OUTPUT / 'extraction_results.json').is_file():
                return self.respond(404, b'{"error":"Run bulk_processor to create the extraction results"}', 'application/json')
            try:
                payload = build_documents_payload()
            except (OSError, ValueError) as exc:
                return self.respond(500, json.dumps({'error': f'Unable to read extraction results: {type(exc).__name__}'}).encode(), 'application/json')
            return self.respond(200, json.dumps(payload, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        if path == '/api/results':
            csv_path = OUTPUT / 'extraction_results.csv'
            if not csv_path.is_file():
                return self.respond(404, b'{"error":"Run bulk_processor to create output/extraction_results.csv"}', 'application/json')
            with csv_path.open(encoding='utf-8-sig', newline='') as handle:
                # Obligation evidence can exceed csv's default 128 KB field limit.
                csv.field_size_limit(max(csv.field_size_limit(), 16 * 1024 * 1024))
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


class LocalServer(ThreadingHTTPServer):
    """Exclusive port binding: a second copy fails to start instead of
    sharing the port (Windows SO_REUSEADDR would let both answer)."""
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    print('Document dashboard: http://127.0.0.1:' + str(PORT))
    print('Local only. Ctrl+C to stop. The server reads result files only; it never contacts SharePoint.')
    try:
        server = LocalServer((HOST, PORT), Handler)
    except OSError as exc:
        raise SystemExit(f'Port {PORT} is already in use ({exc}). Stop the other dashboard server or set PVA_DEMO_PORT.')
    server.serve_forever()


if __name__ == '__main__':
    main()
