"""Bulk PDF/DOCX metadata extraction with unverified template candidates.
Save as src/processing/bulk_processor.py; run python -m src.processing.bulk_processor
"""
import re
from config.settings import (
    DOCUMENT_FOLDER,
    OUTPUT_FOLDER,
    TEMPLATE_REPOSITORY_FILE,
    SUPPORTED_EXTENSIONS,
    MIN_PDF_TEXT_LENGTH
)


import csv
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx
from src.extraction.metadata_extractor import extract_metadata

DOCUMENTS = DOCUMENT_FOLDER
OUTPUT = OUTPUT_FOLDER
REPOSITORY = TEMPLATE_REPOSITORY_FILE
MIN_PDF_CHARS = MIN_PDF_TEXT_LENGTH


def document_text(path):
    """
    Extract document text using the same function
    as the metadata extractor.

    This ensures consistent PDF and DOCX text
    across classification and metadata extraction.
    """

    from src.extraction.metadata_extractor import get_document_text

    return get_document_text(str(path))


def template_candidates(text, family, repository):
    """Search only the detected family. Never assert a verified origin."""
    if not family:
        return [], 'NO_FAMILY'
    if repository is None:
        return [], 'REPOSITORY_UNAVAILABLE'
    available = [t for t in repository if t.get('template_type') == family]
    if not available:
        return [], 'NO_FAMILY_TEMPLATES'
    try:
        from src.template_matching.template_fingerprint_matcher import fingerprint_match
        with redirect_stdout(io.StringIO()):
            matches = fingerprint_match(text, family, top_n=3)
        candidates = []
        for match in matches or []:
            if not isinstance(match, dict):
                continue
            name = match.get('template')
            score = match.get('fingerprint_score')
            if not name or not isinstance(score, (float, int)) or score <= 0:
                continue
            candidates.append({'template': name, 'score': round(float(score), 4)})
        return candidates, ('UNVERIFIED_CANDIDATE' if candidates else 'NO_POSITIVE_MATCH')
    except Exception as exc:
        return [], f'MATCHER_ERROR: {type(exc).__name__}: {exc}'


def validate_product_metadata(text, metadata):
    """
    Validate product identifiers after extraction.

    Keeps extracted products unchanged and records
    additional identifiers requiring review.
    """

    import re

    products = metadata.get("products") or []

    if isinstance(products, str):
        products = [products]

    products = [
        str(product).upper()
        for product in products
    ]

    # Apply special review handling only to combined-therapy documents.
    combined_therapy = re.search(
        r"Regarding\s+Combined\s+Therapy\s+of\s+"
        r"NS5A\s+Inhibitor",
        text[:5000],
        re.IGNORECASE
    )

    if combined_therapy:

        identifiers = set(
            match.upper()
            for match in re.findall(
                r"\b(?:BMS|PSI|GS)-\d{3,8}\b",
                text,
                re.IGNORECASE
            )
        )

        additional = sorted(
            identifier
            for identifier in identifiers
            if identifier not in products
        )

        return {
            "product_review_status": "REVIEW_REQUIRED",
            "product_source": "Combined Therapy Agreement Heading",
            "additional_product_identifiers": additional,
        }

    return {
        "product_review_status": (
            "EXTRACTED" if products else "NOT_FOUND"
        ),
        "product_source": None,
        "additional_product_identifiers": [],
    }

def process_document(path, repository):
    result = {
        'file_name': path.name, 'status': 'ERROR', 'reason': '',
        'text_length': 0, 'document_type': None, 'template': None,
        'template_status': 'NOT_VERIFIED', 'template_candidates': [], 'metadata': {},
    }
    try:
        text = document_text(path)
        result['text_length'] = len(text.strip())
        if not text.strip():
            result.update(status='SKIPPED', reason='NO_EXTRACTABLE_TEXT')
            return result
        if path.suffix.lower() == '.pdf' and len(text.strip()) < MIN_PDF_CHARS:
            result.update(status='SKIPPED', reason='INSUFFICIENT_PDF_TEXT')
            return result
        with redirect_stdout(io.StringIO()):
            metadata = extract_metadata(str(path), text=text)
        if not isinstance(metadata, dict):
            raise TypeError('extract_metadata did not return a dictionary')
        product_validation = validate_product_metadata(
            text,
            metadata
        )

        metadata.update(product_validation)
        result['metadata'] = metadata
        result['document_type'] = metadata.get('document_type')
        candidates, status = template_candidates(text, result['document_type'], repository)
        result['template_candidates'] = candidates
        result['template_status'] = status
        result['status'] = 'PROCESSED'
    except Exception as exc:
        result.update(status='ERROR', reason=f'{type(exc).__name__}: {exc}')
    return result


def cell(value):
    if value is None:
        return ''
    if isinstance(value, list):
        return '; '.join(str(x) for x in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def save_results(results):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with (OUTPUT / 'extraction_results.json').open('w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    columns = [
        'file_name', 'status', 'reason', 'text_length', 'document_type',
        'template', 'template_status', 'top_template_candidate', 'top_candidate_score',
        'agreement_title', 'effective_date', 'version', 'organization',
        'products', 'territory', 'protocol',"third_party_type",
        "third_party_category",
        "therapeutic_area",
        "service_line_category",
        "main_business_agreement",
        "nature_of_relationship",
        "territory_candidates",
        "territory_review_status",
        "territory_source",
        'effective_date_status',
        "product_review_status",
        "product_source",
        "additional_product_identifiers",
    ]
    # Required business metadata and appendix-review columns.
    additional_columns = [
        'third_party_type', 'third_party_category', 'therapeutic_area',
        'service_line_category', 'main_business_agreement',
        'nature_of_relationship', 'territory_candidates',
        'territory_review_status', 'territory_source',
    ]
    columns.extend(c for c in additional_columns if c not in columns)
    with (OUTPUT / 'extraction_results.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for result in results:
            metadata = result.get('metadata') or {}
            top = (result.get('template_candidates') or [{}])[0]
            row = {key: result.get(key) for key in columns}
            row['top_template_candidate'] = top.get('template')
            row['top_candidate_score'] = top.get('score')
            for key in ('agreement_title', 'effective_date',"effective_date_status", 'version',
                        'organization', 'products', 'territory', 'protocol'):
                row[key] = metadata.get(key)
            for key in additional_columns:
                row[key] = metadata.get(key)
            writer.writerow({key: cell(row.get(key)) for key in columns})


def process_documents():
    if not DOCUMENTS.is_dir():
        raise SystemExit(f'Missing documents folder: {DOCUMENTS.resolve()}')
    repository = None
    if REPOSITORY.is_file():
        try:
            with REPOSITORY.open(encoding='utf-8') as f:
                repository = json.load(f)
            if not isinstance(repository, list):
                raise ValueError('Repository is not a list')
        except (OSError, ValueError) as exc:
            print(f'Warning: template repository unavailable: {exc}')
            repository = None
    else:
        print('Warning: template repository missing; metadata processing will continue.')
    files = sorted((p for p in DOCUMENTS.iterdir()
                    if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS),
                   key=lambda p: p.name.lower())
    print(f'Found {len(files)} PDF/DOCX files')
    results = []
    for index, path in enumerate(files, 1):
        result = process_document(path, repository)
        results.append(result)
        print(f"[{index}/{len(files)}] {result['status']}: {path.name}"
              + (f" ({result['reason']})" if result['reason'] else ''))
    save_results(results)
    print('\nBULK PROCESSING SUMMARY')
    for status in ('PROCESSED', 'SKIPPED', 'ERROR'):
        print(f"{status}: {sum(x['status'] == status for x in results)}")
    print('Saved: output/extraction_results.csv and output/extraction_results.json')
    print('Template candidates are unverified; exact template field remains empty.')


if __name__ == '__main__':
    process_documents()
