"""Bulk PDF/DOCX metadata extraction. Run: python -m src.processing.bulk_processor"""
import csv
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx
from src.extraction.metadata_extractor import extract_metadata

DOCUMENTS = Path('documents')
OUTPUT = Path('output')
MIN_PDF_CHARS = 1000


def document_text(path):
    if path.suffix.lower() == '.pdf':
        value = read_pdf(str(path))
    else:
        value = read_docx(str(path))
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        chunks = []
        for key in ('headings', 'paragraphs', 'tables'):
            values = value.get(key, [])
            if isinstance(values, str):
                chunks.append(values)
            elif isinstance(values, list):
                chunks.extend(str(item) for item in values)
        return ' '.join(chunks)
    raise TypeError('Unsupported parser result')


def process_document(path):
    row = {
        'file_name': path.name, 'status': 'ERROR', 'reason': '',
        'document_type': None, 'template': None,
        'template_status': 'NOT_VERIFIED', 'metadata': {},
        'text_length': 0,
    }
    try:
        text = document_text(path)
        row['text_length'] = len(text.strip())
        if not text.strip():
            row.update(status='SKIPPED', reason='NO_EXTRACTABLE_TEXT')
            return row
        if path.suffix.lower() == '.pdf' and len(text.strip()) < MIN_PDF_CHARS:
            row.update(status='SKIPPED', reason='INSUFFICIENT_PDF_TEXT')
            return row
        # Existing metadata extractor prints a debug preview; suppress in bulk mode.
        with redirect_stdout(io.StringIO()):
            metadata = extract_metadata(str(path))
        if not isinstance(metadata, dict):
            raise TypeError('extract_metadata did not return a dictionary')
        row['metadata'] = metadata
        row['document_type'] = metadata.get('document_type')
        row['status'] = 'PROCESSED'
    except Exception as error:
        row['status'] = 'ERROR'
        row['reason'] = f'{type(error).__name__}: {error}'
    return row


def cell(value):
    if value is None:
        return ''
    if isinstance(value, list):
        return '; '.join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def write_csv(results):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / 'extraction_results.csv'
    columns = [
        'file_name', 'status', 'reason', 'text_length', 'document_type',
        'template', 'template_status', 'agreement_title', 'effective_date',
        'version', 'organization', 'products', 'territory', 'protocol'
    ]
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for result in results:
            metadata = result.get('metadata') or {}
            record = {
                'file_name': result.get('file_name'),
                'status': result.get('status'),
                'reason': result.get('reason'),
                'text_length': result.get('text_length'),
                'document_type': result.get('document_type'),
                'template': result.get('template'),
                'template_status': result.get('template_status'),
            }
            for field in ('agreement_title', 'effective_date', 'version',
                          'organization', 'products', 'territory', 'protocol'):
                record[field] = metadata.get(field)
            writer.writerow({field: cell(record.get(field)) for field in columns})
    return path


def process_documents():
    if not DOCUMENTS.is_dir():
        raise SystemExit(f'Missing documents folder: {DOCUMENTS.resolve()}')
    files = sorted((p for p in DOCUMENTS.iterdir()
                    if p.is_file() and p.suffix.lower() in ('.pdf', '.docx')),
                   key=lambda p: p.name.lower())
    results = []
    print(f'Found {len(files)} PDF/DOCX files')
    for index, path in enumerate(files, 1):
        result = process_document(path)
        results.append(result)
        print(f"[{index}/{len(files)}] {result['status']}: {path.name}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    json_path = OUTPUT / 'extraction_results.json'
    with json_path.open('w', encoding='utf-8') as handle:
        json.dump(results, handle, indent=2, ensure_ascii=False)
    csv_path = write_csv(results)
    print('\nBULK PROCESSING SUMMARY')
    for status in ('PROCESSED', 'SKIPPED', 'ERROR'):
        print(f"{status}: {sum(item['status'] == status for item in results)}")
    print(f'CSV: {csv_path}')
    print(f'JSON: {json_path}')
    print('Exact template identification remains NOT_VERIFIED.')


if __name__ == '__main__':
    process_documents()
