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
HOST = '127.0.0.1'
PORT = int(os.getenv('PVA_DEMO_PORT', '8765'))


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
