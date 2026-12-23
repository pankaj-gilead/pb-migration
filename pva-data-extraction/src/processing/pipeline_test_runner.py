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
REVIEW_QUEUE_PATH = OUTPUT / 'metadata_review_queue.csv'
COVERAGE_PATH = OUTPUT / 'metadata_coverage_report.csv'
SUMMARY_PATH = OUTPUT / 'processing_summary.txt'
REPORT_PATH = OUTPUT / 'pipeline_test_report.json'

# Known expectations based on documents already reviewed. Add cases only after
# checking the original document. These tests do not prove exact-template origin.
EXPECTED_FAMILIES = {
    '1252_Contact list 174-0196 25May2012.pdf': 'CTSRP_CONTACT_LIST',
    '1253_BMS Amendment 21JUNE12.pdf': 'AMENDMENT',
    '1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf': 'AMENDMENT',
    '1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf': 'PVA_AGREEMENT',
    'sample_agreement12.pdf': 'CTSRP_AGREEMENT',
    'sample_agreement20.pdf': 'SDEA_AGREEMENT',
}
EXPECTED_METADATA = {
    '1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf': {
        'effective_date': '2012-07-15',
        'agreement_title': 'PHARMACOVIGILANCE AGREEMENT',
        'territory': '',
        'territory_candidates': (
            'Bangladesh; Bhutan; Cambodia; China; Indonesia; Laos; Maldives; '
            'Mongolia; Myanmar; Nepal; Pakistan; Philippines; Sri Lanka; Thailand'
        ),
    },
    '1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf': {
        'main_business_agreement': 'Clinical Collaboration Agreement dated January 7, 2011',
        'nature_of_relationship': 'Collaboration',
    },
    '137_CSC Pharmaceuticals SDEA Summary multiple products effective 17 Sept 07.pdf': {
        'products': 'AMBISOME; EMTRIVA; TRUVADA; VIREAD; Hepsera',
    },
    'sample_agreement12.pdf': {
        'effective_date': '2011-03-07',
        'main_business_agreement': 'Master Services Agreement dated 15 Oct 2007',
        'protocol': 'GS-US-174-0121; GS-US-174-0115',
    },
    'sample_agreement4.pdf': {
        'main_business_agreement': 'Distribution Agreement dated 01 April 2002',
    },
    'sample_agreement5.pdf': {
        'main_business_agreement': 'Distribution Agreement dated 30 May 2000',
    },
    'sample_agreement17.pdf': {
        'main_business_agreement': 'Distribution Agreement dated 1 October 1992',
    },
    'sample_agreement19.pdf': {
        'main_business_agreement': 'Distribution Agreement dated 01 May 2007',
    },
    '133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf': {
        'main_business_agreement': 'Access Distribution Agreement dated August 11, 2006',
    },
    'sample_agreement6.pdf': {
        'products': 'AMBISOME; EMTRIVA; TRUVADA; VIREAD; Hepsera',
        'organization': 'Gilead Sciences International Ltd; UCB Pharma S.A',
    },
    'sample_agreement8.pdf': {
        'territory': 'Mexico',
    },
    '1256_CTSRP GS-US-334-0110 sigs.pdf': {
        'territory': 'United States',
    },
}
REQUIRED_COLUMNS = {
    'file_name', 'status', 'reason', 'document_type', 'template',
    'template_status', 'agreement_title', 'effective_date', 'organization',
    'products', 'territory', 'territory_candidates',
    'territory_review_status', 'protocol', 'protocol_candidates', 'field_evidence',
    'field_review_statuses',
}
EXPECTED_TERRITORY_STATUS = {
    '1248_CTSRP GS-US-312-0117 v1 0 sigs.pdf': 'EXTRACTED',
    '130_Aspen SDEA for TDF TDV effect 17Mar08.pdf': 'EXTRACTED',
    '139_Diatos SDEA for Dx v3.0 effect 17Mar08.pdf': 'REVIEW_REQUIRED',
    'sample_agreement1.pdf': 'EXTRACTED',
    'sample_agreement8.pdf': 'EXTRACTED',
    'sample_agreement17.pdf': 'EXTRACTED',
    '1256_CTSRP GS-US-334-0110 sigs.pdf': 'EXTRACTED',
    'sample_agreement4.pdf': 'EXTRACTED',
    'sample_agreement5.pdf': 'EXTRACTED',
    'sample_agreement19.pdf': 'EXTRACTED',
    '133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf': 'REVIEW_REQUIRED',
    '1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf': 'REVIEW_REQUIRED',
}
BUSINESS_CLASSIFICATION_FIELDS = (
    'third_party_type', 'third_party_category',
    'therapeutic_area', 'service_line_category',
)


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

    missing_outputs = [
        path.name for path in (
            CSV_PATH, JSON_PATH, REVIEW_QUEUE_PATH, COVERAGE_PATH, SUMMARY_PATH
        ) if not path.is_file()
    ]
    tests.append(test(
        'All requested deliverables generated',
        'FAIL' if missing_outputs else 'PASS',
        ', '.join(missing_outputs),
    ))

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

        expected_field_statuses = {
            'Third Party Type', 'Third Party Category', 'Country/Territory',
            'Nature of Relationship', 'Therapeutic Area', 'Service Line Category',
            'Type of Document', 'Main Business Agreement', 'Organization',
            'Protocol', 'Effective Date', 'Products',
        }
        valid_field_statuses = {
            'EXTRACTED', 'REVIEW_REQUIRED', 'NOT_FOUND', 'NOT_APPLICABLE',
            'PENDING_APPROVED_MAPPING',
        }
        status_gaps = []
        for row in csv_rows:
            if row.get('status') != 'PROCESSED':
                continue
            try:
                statuses = json.loads(row.get('field_review_statuses') or '{}')
            except ValueError:
                status_gaps.append(f"{row.get('file_name')}: invalid status JSON")
                continue
            if set(statuses) != expected_field_statuses:
                status_gaps.append(f"{row.get('file_name')}: expected 12 field statuses")
            if not set(statuses.values()) <= valid_field_statuses:
                status_gaps.append(f"{row.get('file_name')}: invalid field status")
        tests.append(test(
            'All 12 metadata fields have review statuses',
            'FAIL' if status_gaps else 'PASS',
            '; '.join(status_gaps[:10]),
        ))

        coverage_gaps = []
        try:
            with COVERAGE_PATH.open(encoding='utf-8-sig', newline='') as handle:
                coverage_rows = list(csv.DictReader(handle))
            if len(coverage_rows) != len(expected_field_statuses):
                coverage_gaps.append(
                    f"expected 12 rows, found {len(coverage_rows)}"
                )
            for row in coverage_rows:
                counted = sum(int(row[column]) for column in (
                    'Extracted', 'Candidate Only', 'Review Required', 'Not Found',
                    'Not Applicable', 'Pending Mapping', 'Errors',
                ))
                if counted != int(row['Total Documents']):
                    coverage_gaps.append(
                        f"{row['Metadata Field']}: status totals {counted} "
                        f"do not equal {row['Total Documents']}"
                    )
        except (OSError, KeyError, ValueError, csv.Error) as exc:
            coverage_gaps.append(str(exc))
        tests.append(test(
            'Coverage report accounts for all 12 fields',
            'FAIL' if coverage_gaps else 'PASS',
            '; '.join(coverage_gaps[:10]),
        ))

        queue_gaps = []
        try:
            with REVIEW_QUEUE_PATH.open(encoding='utf-8-sig', newline='') as handle:
                review_rows = list(csv.DictReader(handle))
        except (OSError, csv.Error) as exc:
            review_rows = []
            queue_gaps.append(str(exc))
        required_review_columns = (
            'File Name', 'Metadata Field', 'Candidate Value', 'Review Reason',
            'Evidence',
        )
        for row in review_rows:
            missing = [
                column for column in required_review_columns
                if not row.get(column)
            ]
            if missing:
                queue_gaps.append(
                    f"{row.get('File Name')}: {row.get('Metadata Field')} "
                    f"missing {', '.join(missing)}"
                )
            if (
                str(row.get('File Name', '')).lower().endswith('.pdf')
                and row.get('Evidence')
                and not row.get('Page Number')
            ):
                queue_gaps.append(
                    f"{row.get('File Name')}: {row.get('Metadata Field')} "
                    "missing PDF page number"
                )
            if row.get('Metadata Field') in (
                'Organization', 'Main Business Agreement'
            ) and row.get('Review Reason') == 'REVIEW_REQUIRED':
                if row.get('Extracted Value') != row.get('Candidate Value'):
                    queue_gaps.append(
                        f"{row.get('File Name')}: {row.get('Metadata Field')} "
                        "review candidate differs from the extracted value"
                    )
        required_party_reviews = {
            ('1253_BMS Amendment 21JUNE12.pdf', 'Organization'),
            ('1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf', 'Organization'),
        }
        actual_party_reviews = {
            (row.get('File Name'), row.get('Metadata Field'))
            for row in review_rows
            if row.get('Review Reason') == 'REVIEW_REQUIRED'
        }
        for missing in sorted(required_party_reviews - actual_party_reviews):
            queue_gaps.append(
                f"{missing[0]}: missing review row for {missing[1]}"
            )
        tests.append(test(
            'Review queue includes complete candidate evidence',
            'FAIL' if queue_gaps else 'PASS',
            '; '.join(queue_gaps[:10]),
        ))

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

    for filename, expected_status in EXPECTED_TERRITORY_STATUS.items():
        if filename not in input_names:
            tests.append(test(f'Territory review: {filename}', 'NOT_TESTED',
                              'Fixture absent'))
            continue
        row = by_file.get(filename, {})
        actual_status = row.get('territory_review_status')
        territory = row.get('territory') or ''
        candidates = row.get('territory_candidates') or ''
        correct_value_state = (
            bool(territory) if expected_status == 'EXTRACTED'
            else not bool(territory) and bool(candidates)
        )
        passed = actual_status == expected_status and correct_value_state
        tests.append(test(
            f'Territory review: {filename}',
            'PASS' if passed else 'FAIL',
            f'expected status={expected_status}, actual={actual_status}, '
            f'final={territory!r}, candidates={candidates!r}',
        ))

    evidence_gaps = []
    classification_values = []
    for row in processed:
        try:
            evidence = json.loads(row.get('field_evidence') or '{}')
        except ValueError:
            evidence_gaps.append(f"{row.get('file_name')}: invalid evidence JSON")
            continue
        for field, record in evidence.items():
            if field == 'country_territory' or not record.get('value'):
                continue
            values = record['value'] if isinstance(record['value'], list) else [record['value']]
            if not record.get('snippet'):
                evidence_gaps.append(f"{row.get('file_name')}: {field} has no snippet")
            item_evidence = record.get('item_evidence') or {}
            for value in values:
                item_record = item_evidence.get(str(value)) or {}
                if not item_record.get('snippet'):
                    evidence_gaps.append(
                        f"{row.get('file_name')}: {field} item {value!r} has no snippet"
                    )
                if row.get('file_name', '').lower().endswith('.pdf') and (
                    item_record.get('page') is None
                ):
                    evidence_gaps.append(
                        f"{row.get('file_name')}: {field} item {value!r} has no PDF page"
                    )
        for field in BUSINESS_CLASSIFICATION_FIELDS:
            if row.get(field):
                classification_values.append(
                    f"{row.get('file_name')}: {field}={row[field]}"
                )
    tests.append(test(
        'Populated metadata has item evidence and PDF pages',
        'FAIL' if evidence_gaps else 'PASS',
        '; '.join(evidence_gaps[:10]),
    ))
    tests.append(test(
        'Final business classifications remain empty',
        'FAIL' if classification_values else 'PASS',
        '; '.join(classification_values[:10]),
    ))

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
    unsafe = [r.get('file_name') for r in csv_rows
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
