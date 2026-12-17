"""Local-only document dashboard. Run: python demo/server.py from project root."""
import csv
import json
import mimetypes
import os
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, unquote, quote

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


def list_runs():
    """Summaries of unified-pipeline runs (src/processing/document_pipeline.py)."""
    runs = []
    if not PIPELINE_RUNS.is_dir():
        return runs
    for folder in sorted((p for p in PIPELINE_RUNS.iterdir() if p.is_dir()), reverse=True):
        summary = {'name': folder.name, 'has_report': (folder / 'report.html').is_file()}
        try:
            with (folder / 'results.json').open(encoding='utf-8') as handle:
                run = json.load(handle).get('run', {})
            summary.update(source=run.get('source'), started=run.get('started_at_utc', '')[:19],
                           location=run.get('site_url') or run.get('root') or '', library=run.get('library') or '',
                           counts=run.get('status_counts') or {}, total=run.get('document_count', 0),
                           errors=len(run.get('errors') or []))
        except (OSError, ValueError):
            summary['counts'] = {}
        runs.append(summary)
    return runs


def runs_page():
    rows = []
    for run in list_runs():
        counts = ', '.join(f'{escape(k)}: {v}' for k, v in sorted(run.get('counts', {}).items())) or '—'
        link = (f'<a class="btn" href="/runs/{quote(run["name"])}/report.html">Open report</a> '
                f'<a class="btn" href="/runs/{quote(run["name"])}/results.csv">CSV</a>') if run['has_report'] else 'No report'
        rows.append(f'<tr><td><b>{escape(run["name"])}</b><br><small>{escape(run.get("started") or "")} UTC</small></td>'
                    f'<td>{escape(run.get("source") or "")}</td><td>{escape(run.get("location") or "")}'
                    f'<br><small>{escape(run.get("library") or "")}</small></td><td>{run.get("total", 0)}</td>'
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
            'SharePoint runs from output/pipeline_runs · <a href="/">Back to overview dashboard</a></p></header>'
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
