"""Reproducibility evidence for a pipeline run.

run_manifest (stored in run_info.json / results.json "run.manifest") records what produced
the results: code revision, Python and package versions, SHA-256 of the template repository,
reference data and register, and the non-secret settings in effect.

manifest.csv lists every document with its content SHA-256 and outcome, so two runs over
the same inputs can be compared (src/processing/compare_runs.py).
"""

import csv
import hashlib
import platform
import subprocess
from importlib import metadata
from pathlib import Path

from config import settings

PACKAGES = ("pypdf", "pypdfium2", "python-docx", "openpyxl", "olefile", "requests", "scikit-learn", "numpy")
MANIFEST_COLUMNS = ["register_document_id", "file_name", "relative_path", "content_sha256", "status",
                    "document_family", "type_of_document", "best_template", "template_status",
                    "extraction_scope", "register_status", "register_document_type"]


def sha256_file(path):
    path = Path(path)
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _git(*args):
    try:
        result = subprocess.run(["git", *args], cwd=settings.PROJECT_ROOT, capture_output=True, text=True,
                                timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def code_revision():
    commit = _git("rev-parse", "HEAD")
    status = _git("status", "--porcelain", "--untracked-files=no", "--", ".")
    changed = [line[3:] for line in (status or "").splitlines()
               if line.strip() and not line.rstrip().endswith(".pyc")]
    return {"commit": commit, "uncommitted_source_changes": changed[:50],
            "clean": commit is not None and not changed}


def package_versions():
    versions = {}
    for name in PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def reference_data_hashes():
    folder = settings.REFERENCE_DATA_FOLDER
    if not folder.is_dir():
        return {}
    return {p.name: sha256_file(p) for p in sorted(folder.glob("*.json"))}


def build_run_manifest(args, register_path=None, register_index=None):
    return {
        "code": code_revision(),
        "python": platform.python_version(),
        "platform": platform.platform(terse=True),
        "packages": package_versions(),
        "template_repository": {"file": settings.TEMPLATE_REPOSITORY_FILE.name,
                                "sha256": sha256_file(settings.TEMPLATE_REPOSITORY_FILE)},
        "reference_data": reference_data_hashes(),
        "register": None if register_path is None else {
            "file": Path(register_path).name, "sha256": sha256_file(register_path),
            "documents": len(register_index.by_id) if register_index else None,
            "duplicate_document_ids": sorted(register_index.duplicates)[:100] if register_index else [],
        },
        "settings": {
            "extraction_scope": getattr(args, "scope", None),
            "register_agreement_types": list(settings.REGISTER_AGREEMENT_TYPES),
            "register_id_field": settings.REGISTER_ID_FIELD or None,
            "min_pdf_text_length": settings.MIN_PDF_TEXT_LENGTH,
            "min_text_chars": settings.MIN_TEXT_CHARS,
            "ocr_page_min_chars": settings.OCR_PAGE_MIN_CHARS,
            "ocr_max_pages": settings.OCR_MAX_PAGES,
            "ocr_dpi": settings.OCR_DPI,
            "max_text_chars": settings.MAX_TEXT_CHARS,
            "max_file_mb": getattr(args, "max_file_mb", None),
            "strategy": getattr(args, "strategy", None),
            "include_fields": getattr(args, "include_fields", None),
            "max_files": getattr(args, "max_files", None),
        },
    }


def _value(record, *keys):
    current = record
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def manifest_row(record):
    return {
        "register_document_id": _value(record, "register", "document_id"),
        "file_name": _value(record, "file", "file_name"),
        "relative_path": _value(record, "file", "relative_path"),
        "content_sha256": _value(record, "processing", "content_sha256"),
        "status": _value(record, "processing", "status"),
        "document_family": _value(record, "classification", "family"),
        "type_of_document": _value(record, "business_metadata", "type_of_document", "value"),
        "best_template": _value(record, "template_match", "best_template"),
        "template_status": _value(record, "template_match", "status"),
        "extraction_scope": record.get("extraction_scope"),
        "register_status": _value(record, "register", "status"),
        "register_document_type": _value(record, "register", "record", "DocumentType"),
    }


def write_document_manifest(run_dir, records):
    path = Path(run_dir) / "manifest.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MANIFEST_COLUMNS)
        writer.writeheader()
        for record in records:
            writer.writerow({k: "" if v is None else v for k, v in manifest_row(record).items()})
    return path


def register_coverage(register_index, records, sample=200):
    """Which register documents were found in the source, and which were not."""
    found = {_value(r, "register", "document_id") for r in records}
    found.discard(None)
    expected = set(register_index.by_id)
    missing = sorted(expected - found, key=lambda v: (len(v), v))
    return {"register_documents": len(expected), "found_in_source": len(expected & found),
            "missing_from_source": len(missing), "missing_document_ids_sample": missing[:sample]}
