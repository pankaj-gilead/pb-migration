"""Local end-to-end smoke and regression tests for the document pipeline.

Save to src/processing/pipeline_test_runner.py. From project root run:
    python -m src.processing.pipeline_test_runner

No SharePoint credentials needed. Does not modify source documents or ground truth.
The runner executes the existing bulk processor, then checks its CSV/JSON output.
"""

import csv
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

DOCUMENTS = Path('documents')
OUTPUT = Path('output')
CSV_PATH = OUTPUT / 'extraction_results.csv'
JSON_PATH = OUTPUT / 'extraction_results.json'
REPORT_PATH = OUTPUT / 'pipeline_test_report.json'

# Known expectations based on documents already reviewed. Add cases only after
# checking the original document. These tests do not prove exact-template origin.
EXPECTED_FAMILIES = {
    '1252_Contact list 174-0196 25May2012.pdf': 'CTSRP_CONTACT_LIST',
    '1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf': 'PVA_AGREEMENT',
    'sample_agreement12.pdf': 'CTSRP_AGREEMENT',
    'sample_agreement20.pdf': 'PVA_AGREEMENT',
}
EXPECTED_METADATA = {
    '1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf': {
        'effective_date': '15thJuly2012',
        'agreement_title': 'PHARMACOVIGILANCE AGREEMENT',
    },
    'sample_agreement12.pdf': {
        'effective_date': '07 March 2011',
    },
}
REQUIRED_COLUMNS = {
    'file_name', 'status', 'reason', 'document_type', 'template',
    'template_status', 'agreement_title', 'effective_date', 'organization',
    'products', 'territory', 'protocol',
}


def test(name, outcome, detail=''):
    return {'test': name, 'result': outcome, 'detail': str(detail)}


def load_csv():
    with CSV_PATH.open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        return set(reader.fieldnames or []), list(reader)


def main():
    tests = []
    if not DOCUMENTS.is_dir():
        tests.append(test('Document folder', 'FAIL', f'Missing {DOCUMENTS}'))
        return finish(tests)

    inputs = sorted(p for p in DOCUMENTS.iterdir()
                    if p.is_file() and p.suffix.lower() in ('.pdf', '.docx'))
    tests.append(test('Local input discovery', 'PASS' if inputs else 'FAIL',
                      f'{len(inputs)} PDF/DOCX files found'))
    if not inputs:
        return finish(tests)

    print('Running existing bulk processor. This may take a few minutes...')
    try:
        run = subprocess.run(
            [sys.executable, '-m', 'src.processing.bulk_processor'],
            text=True, capture_output=True, timeout=600, check=False,
        )
        if run.returncode:
            tests.append(test('Bulk processor execution', 'FAIL',
                              (run.stderr or run.stdout)[-1500:]))
            return finish(tests)
        tests.append(test('Bulk processor execution', 'PASS', 'Exited successfully'))
    except (OSError, subprocess.TimeoutExpired) as exc:
        tests.append(test('Bulk processor execution', 'FAIL', str(exc)))
        return finish(tests)

    if not CSV_PATH.is_file() or not JSON_PATH.is_file():
        tests.append(test('CSV and JSON generated', 'FAIL',
                          f'CSV exists={CSV_PATH.is_file()}, JSON exists={JSON_PATH.is_file()}'))
        return finish(tests)
    tests.append(test('CSV and JSON generated', 'PASS'))

    try:
        columns, csv_rows = load_csv()
        with JSON_PATH.open(encoding='utf-8') as handle:
            json_rows = json.load(handle)
        if not isinstance(json_rows, list):
            raise ValueError('JSON root is not a list')
    except (OSError, ValueError, csv.Error) as exc:
        tests.append(test('Output readability', 'FAIL', str(exc)))
        return finish(tests)
    tests.append(test('Output readability', 'PASS'))

    missing_columns = sorted(REQUIRED_COLUMNS - columns)
    tests.append(test('Required CSV columns', 'FAIL' if missing_columns else 'PASS',
                      ', '.join(missing_columns)))

    filenames = [r.get('file_name', '') for r in csv_rows]
    input_names = {p.name for p in inputs}
    names_ok = (len(csv_rows) == len(inputs) == len(json_rows)
                and set(filenames) == input_names and len(set(filenames)) == len(filenames))
    tests.append(test('One named row per input', 'PASS' if names_ok else 'FAIL',
                      f'inputs={len(inputs)}, CSV={len(csv_rows)}, JSON={len(json_rows)}'))

    by_file = {r.get('file_name'): r for r in csv_rows}
    valid_status = {'PROCESSED', 'SKIPPED', 'ERROR'}
    bad_status = [r.get('file_name') for r in csv_rows
                  if r.get('status') not in valid_status]
    tests.append(test('Valid processing statuses', 'FAIL' if bad_status else 'PASS',
                      ', '.join(str(x) for x in bad_status[:5])))

    status_counts = Counter(r.get('status') for r in csv_rows)
    print('Batch status:', dict(status_counts))
    processed = [r for r in csv_rows if r.get('status') == 'PROCESSED']
    tests.append(test('At least one document processed',
                      'PASS' if processed else 'FAIL', f'{len(processed)} processed'))
    if status_counts.get('ERROR'):
        errors = [r.get('file_name', '') + ': ' + r.get('reason', '')
                  for r in csv_rows if r.get('status') == 'ERROR']
        tests.append(test('No processing errors', 'FAIL', '; '.join(errors[:5])))
    else:
        tests.append(test('No processing errors', 'PASS'))

    for filename, family in EXPECTED_FAMILIES.items():
        if filename not in input_names:
            tests.append(test(f'Family: {filename}', 'NOT_TESTED', 'Fixture absent'))
            continue
        row = by_file.get(filename, {})
        actual = row.get('document_type')
        tests.append(test(f'Family: {filename}',
                          'PASS' if actual == family else 'FAIL',
                          f'expected={family}, actual={actual}'))

    for filename, fields in EXPECTED_METADATA.items():
        if filename not in input_names:
            tests.append(test(f'Metadata: {filename}', 'NOT_TESTED', 'Fixture absent'))
            continue
        row = by_file.get(filename, {})
        differences = [f'{field}: expected {value!r}, got {row.get(field)!r}'
                       for field, value in fields.items() if row.get(field) != value]
        tests.append(test(f'Metadata: {filename}',
                          'FAIL' if differences else 'PASS', '; '.join(differences)))

    docx_inputs = [p for p in inputs if p.suffix.lower() == '.docx']
    if docx_inputs:
        bad = [p.name for p in docx_inputs if by_file.get(p.name, {}).get('status') != 'PROCESSED']
        tests.append(test('DOCX processing', 'FAIL' if bad else 'PASS',
                          f'{len(docx_inputs)} DOCX files; failed/skipped={bad[:5]}'))
    else:
        tests.append(test('DOCX processing', 'NOT_TESTED', 'Add a real DOCX to documents/'))

    skipped = [r for r in csv_rows if r.get('status') == 'SKIPPED']
    bad_skips = [r.get('file_name') for r in skipped if not r.get('reason')]
    tests.append(test('Skipped files have reasons',
                      'FAIL' if bad_skips else 'PASS',
                      f'{len(skipped)} skipped; missing reasons={bad_skips[:5]}'))

    # Provenance must not be inferred from a similarity rank.
    unsafe = [r.get('file_name') or '' for r in csv_rows
              if r.get('template') and r.get('template_status') != 'VERIFIED']
    tests.append(test('No unverified template asserted as exact',
                      'FAIL' if unsafe else 'PASS', ', '.join(unsafe[:5])))
    tests.append(test('Exact originating template identification', 'NOT_VALIDATED',
                      'Requires independently confirmed document-to-template pairs'))
    tests.append(test('SharePoint retrieval', 'NOT_TESTED',
                      'No SharePoint access required for local validation'))
    return finish(tests)


def finish(tests):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    report = {
        'generated_utc': datetime.now(timezone.utc).isoformat(),
        'summary': dict(Counter(item['result'] for item in tests)),
        'tests': tests,
    }
    with REPORT_PATH.open('w', encoding='utf-8') as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    print('\nLOCAL PIPELINE TEST RESULTS')
    print('=' * 68)
    for item in tests:
        print(f"{item['result']:13} {item['test']}")
        if item['result'] == 'FAIL':
            print('  ', item['detail'])
    print('Summary:', report['summary'])
    print('Report:', REPORT_PATH)
    return 1 if report['summary'].get('FAIL', 0) else 0


if __name__ == '__main__':
    sys.exit(main())
