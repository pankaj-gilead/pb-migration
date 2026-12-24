"""Evaluate template candidate ranking for three synthetic DOCX test fixtures.

Save as src/processing/template_identification_validator.py, then run from project root:
    python -m src.processing.template_identification_validator

IMPORTANT: These documents are shortened synthetic examples inspired by the
named model documents, NOT completed copies generated from those templates.
Results measure ranking on synthetic examples, not true source provenance.
"""

import csv
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

from src.template_matching.rule_based_family_matcher import classify_document
from src.template_matching.template_fingerprint_matcher import fingerprint_match
from src.utils.docx_parser import read_docx

DOCUMENTS = Path('documents')
OUTPUT = Path('output')
REPOSITORY = Path('repository/template_repository.json')

# Expected families and labels are based on the three synthetic test documents.
# The label is a reference target for testing, NOT proof of template derivation.
CASES = [
    {
        'file': 'TEST_CTSRP_GS-US-555-0101.docx',
        'expected_family': 'CTSRP_AGREEMENT',
        'expected_template': 'CTSRP Model Doc v7.9_20Jan2026.docx',
    },
    {
        'file': 'TEST_PVA_CONTACT_LIST_CEDARBRIDGE.docx',
        'expected_family': 'PVA_CONTACT_LIST',
        'expected_template': 'FINAL COMBINED PVA Contact List Model Doc v2.0 effective 18 June 2025.docx',
    },
    {
        'file': 'TEST_DISTRIBUTOR_PVA_WESTHAVEN.docx',
        'expected_family': 'PVA_AGREEMENT',
        'expected_template': 'FINAL Distributor PVA Model Document v25.0 Effective 06 February 2024.docx',
    },
]


def document_text(path):
    data = read_docx(str(path))
    if isinstance(data, str):
        return data
    if not isinstance(data, dict):
        raise TypeError('DOCX parser returned neither string nor dictionary')
    parts = []
    for key in ('paragraphs', 'headings', 'tables'):
        value = data.get(key, [])
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(str(x) for x in value)
    return ' '.join(parts)


def load_repository():
    with REPOSITORY.open(encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError('Template repository must be a JSON list')
    return data


def evaluate(case, repository):
    path = DOCUMENTS / case['file']
    row = {
        'file': case['file'],
        'expected_family': case['expected_family'],
        'detected_family': None,
        'family_result': 'NOT_TESTED',
        'expected_template': case['expected_template'],
        'expected_template_in_repository': False,
        'top_template': None,
        'top_score': None,
        'expected_template_rank': None,
        'ranking_result': 'NOT_TESTED',
        'top_candidates': [],
        'error': None,
    }
    if not path.is_file():
        row['error'] = 'Fixture missing from documents folder'
        return row
    try:
        with redirect_stdout(io.StringIO()):
            classification = classify_document(str(path))
        family = classification.get('family')
        row['detected_family'] = family
        row['family_result'] = 'PASS' if family == case['expected_family'] else 'FAIL'
        family_templates = [x for x in repository if x.get('template_type') == case['expected_family']]
        expected_lower = case['expected_template'].casefold()
        row['expected_template_in_repository'] = any(
            str(x.get('file_name', '')).casefold() == expected_lower for x in family_templates
        )
        if not row['expected_template_in_repository']:
            row['ranking_result'] = 'NOT_TESTED'
            row['error'] = 'Expected template missing from repository under expected family'
            return row
        text = document_text(path)
        if not text.strip():
            row['error'] = 'DOCX parser returned no text'
            row['ranking_result'] = 'FAIL'
            return row
        # Use the known family for a separate, controlled ranking test.
        # This prevents family misclassification from hiding ranking behavior.
        with redirect_stdout(io.StringIO()):
            ranked = fingerprint_match(text, case['expected_family'], top_n=len(family_templates))
        row['top_candidates'] = [
            {'template': x.get('template'), 'score': x.get('fingerprint_score')}
            for x in ranked if isinstance(x, dict)
        ]
        if row['top_candidates']:
            row['top_template'] = row['top_candidates'][0]['template']
            row['top_score'] = row['top_candidates'][0]['score']
        for index, item in enumerate(row['top_candidates'], 1):
            if str(item['template']).casefold() == expected_lower:
                row['expected_template_rank'] = index
                break
        row['ranking_result'] = 'PASS' if row['expected_template_rank'] == 1 else 'FAIL'
    except Exception as exc:
        row['error'] = f'{type(exc).__name__}: {exc}'
        if row['family_result'] == 'NOT_TESTED':
            row['family_result'] = 'ERROR'
        if row['ranking_result'] == 'NOT_TESTED' and row['expected_template_in_repository']:
            row['ranking_result'] = 'ERROR'
    return row


def main():
    if not REPOSITORY.is_file():
        raise SystemExit(f'Missing template repository: {REPOSITORY}')
    repository = load_repository()
    rows = [evaluate(case, repository) for case in CASES]
    OUTPUT.mkdir(parents=True, exist_ok=True)
    json_path = OUTPUT / 'template_identification_validation.json'
    csv_path = OUTPUT / 'template_identification_validation.csv'
    report = {
        'test_type': 'SYNTHETIC_RANKING_ONLY',
        'warning': ('Synthetic fixtures are not exact completed copies of source templates. '
                    'PASS does not prove originating-template identification.'),
        'cases': rows,
    }
    with json_path.open('w', encoding='utf-8') as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    columns = ['file', 'expected_family', 'detected_family', 'family_result',
               'expected_template', 'expected_template_in_repository',
               'top_template', 'top_score', 'expected_template_rank',
               'ranking_result', 'error']
    with csv_path.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k) for k in columns})
    print('\nTEMPLATE IDENTIFICATION VALIDATION (SYNTHETIC)')
    print('=' * 68)
    for row in rows:
        print(f"\nFile: {row['file']}")
        print(f"Family: {row['detected_family']} [{row['family_result']}]")
        print(f"Expected template: {row['expected_template']}")
        print(f"Top candidate: {row['top_template']}")
        print(f"Expected rank: {row['expected_template_rank']} [{row['ranking_result']}]")
        if row['error']:
            print(f"Note: {row['error']}")
    print(f'\nSaved: {csv_path}\nSaved: {json_path}')
    print('Exact originating-template provenance remains NOT VALIDATED.')


if __name__ == '__main__':
    main()
