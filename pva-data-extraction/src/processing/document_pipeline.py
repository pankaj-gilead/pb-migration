"""Unified document pipeline for local folders and SharePoint.

Document discovered -> file metadata -> content parsed (in memory) ->
document classified -> template matched -> business metadata extracted ->
results validated -> JSON/CSV written.

Run from the pva-data-extraction folder, for example:

    python -m src.processing.document_pipeline --source local --path documents
    python -m src.processing.document_pipeline --source sharepoint --library ReferenceLibrary

SharePoint mode is read-only and never writes original documents to disk.
Results are appended to a .jsonl file as each document finishes, so partial
results survive interruptions.
"""

import argparse
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from config import settings
from src.extraction import reference_data
from src.extraction.business_metadata import (extract_business_metadata, fix_ocr_digits, flatten_values,
                                              review_summary)
from src.extraction.metadata_extractor import extract_metadata_from_text
from src.ingestion.document_register import RegisterIndex, compare_document_type, load_register
from src.ingestion.local_source import iter_local_documents
from src.processing.contract_enrichment import enrich_from_contract, supporting_metadata
from src.processing.extraction_matrix import write_matrix
from src.processing.html_report import render_run_report
from src.processing.run_manifest import build_run_manifest, register_coverage, write_document_manifest
from src.template_matching.template_field_map import extraction_summary, map_fields_to_template, template_for_record
from src.template_matching.template_match_service import classify, load_template_repository, match_template
from src.utils.content_parser import STATUS_OK, accept_short_text, is_supported, parse_content
from src.utils.text_normalize import normalize_text

SCHEMA_VERSION = "1.0"
CSV_BASE_COLUMNS = [
    "source", "file_name", "relative_path", "file_extension", "size_bytes", "modified",
    "document_id", "location_url", "status", "reason", "extraction_method", "content_sha256",
    "document_family", "classification_method", "best_template", "template_status",
    "template_score", "template_confidence", "template_alternatives", "extraction_rule_set",
    "fields_requiring_review", "missing_fields", "permissions_status",
]


def log(message):
    """Print progress; never fail on characters the console cannot encode."""
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        print(message.encode(encoding, errors="replace").decode(encoding), flush=True)


def utc_now():
    return datetime.now(timezone.utc)


# --------------------------------------------------------------- state

def load_state(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    temp.replace(path)


# ------------------------------------------------------------ processing

def new_record(doc):
    return {
        "file": doc.describe(),
        "source_metadata": doc.source_metadata,
        "permissions": doc.permissions,
        "processing": {"status": "pending", "reason": "", "original_saved_locally": False},
        "classification": None,
        "template_match": None,
        "extraction_scope": None,
        "legacy_metadata": None,
        "business_metadata": None,
        "review": None,
    }


def process_document(doc, repository, max_bytes, seen_hashes, ocr_engine=None, register_entry=None,
                     scope="all", text_cache=None):
    """Process one document. Never raises; failures become statuses.

    register_entry: RegisterIndex.lookup() result, used to decide the extraction scope.
    scope: "agreements" extracts business metadata only for agreements; template matching
           covers every document either way.
    text_cache: optional TextCache; parsed text is saved (live sources) or read (replay).
    """
    record = new_record(doc)
    processing = record["processing"]

    if doc.replay is not None:
        parsed = _replayed_parse(doc, record, seen_hashes, text_cache)
    else:
        parsed = _load_and_parse(doc, record, max_bytes, seen_hashes, ocr_engine, text_cache)
    if parsed is None:
        return record

    processing["parse_details"] = parsed.details
    processing["extraction_method"] = parsed.details.get("extraction_method", "embedded_text")
    if parsed.status != STATUS_OK:
        processing.update(status=parsed.status, reason=parsed.reason)
        return record

    if parsed.ocr_used:
        fixed = fix_ocr_digits(parsed.extraction_text)
        parsed.extraction_text = parsed.classification_text = parsed.matching_text = fixed
        processing["reason"] = "Text read with Windows OCR; verify values against the original"
    # Superscripts, ®/™, typographic dashes/quotes, ligatures and invisible characters -> plain text.
    parsed.extraction_text = normalize_text(parsed.extraction_text)
    parsed.classification_text = normalize_text(parsed.classification_text)
    if parsed.details.get("short_text"):
        processing["reason"] = (processing["reason"] + "; " if processing["reason"] else "") + \
            f"Short document ({parsed.details.get('text_chars')} characters)"

    try:
        register_record = (register_entry or {}).get("record") or {}
        contract_id = register_record.get("ContractID")
        contract_class = reference_data.contract_class(contract_id, register_record.get("Classtype"))
        summary, raw_classification = classify(parsed, doc.file_name, contract_class=contract_class)
        record["classification"] = summary
        legacy = extract_metadata_from_text(parsed.extraction_text, raw_classification,
                                            is_docx=doc.extension == ".docx")
        fields = extract_business_metadata(parsed.extraction_text, doc.file_name, raw_classification,
                                           legacy_metadata=legacy, source_metadata=doc.source_metadata,
                                           ocr=parsed.ocr_used, contract_id=contract_id)
        # The document type decides which model templates can apply.
        template_match = match_template(parsed, summary["family"], summary["method"], repository,
                                        document_type=fields["type_of_document"]["value"])
        if parsed.ocr_used:
            template_match["review_required"] = True
        record["template_match"] = template_match
        in_scope = in_extraction_scope(scope, register_entry, summary["family"], fields["type_of_document"]["value"])
        record["extraction_scope"] = "in_scope" if in_scope else "out_of_scope"
        if in_scope:
            record["legacy_metadata"] = legacy
        else:
            # Template mapping only: keep the document type, drop agreement data fields; a few fields
            # are kept aside to fill gaps in the contract's agreement (contract_enrichment).
            record["supporting_metadata"] = supporting_metadata(fields)
            fields = {"type_of_document": fields["type_of_document"]}
        record["business_metadata"] = fields
        review = review_summary(fields)
        record["template_fields"] = map_fields_to_template(fields, template_for_record(record, repository))
        record["extraction_summary"] = extraction_summary(fields, record["template_fields"])
        review["template_review_required"] = template_match["review_required"]
        record["review"] = review
        processing["status"] = "processed"
    except Exception as exc:
        processing.update(status="error", reason=f"{type(exc).__name__}: {str(exc)[:300]}")
    return record


def _load_and_parse(doc, record, max_bytes, seen_hashes, ocr_engine, text_cache):
    """Download/read, hash, de-duplicate and parse. Returns ParsedContent or None (status set)."""
    processing = record["processing"]
    if not is_supported(doc.extension):
        detail = f"Unsupported file type: {doc.extension}" if doc.extension else "File name has no extension"
        if doc.size_bytes == 0:
            detail += "; file is empty (0 bytes)"
        processing.update(status="unsupported_format", reason=detail)
        return None
    if doc.size_bytes is not None and doc.size_bytes > max_bytes:
        processing.update(status="skipped_size_limit", reason=f"{doc.size_bytes} bytes exceeds limit {max_bytes}")
        return None

    try:
        data = doc.load_content()
    except Exception as exc:
        status = "access_denied" if type(exc).__name__ == "SharePointAccessDenied" else "download_error"
        processing.update(status=status, reason=str(exc)[:300])
        return None

    if len(data) > max_bytes:
        processing.update(status="skipped_size_limit", reason=f"{len(data)} bytes exceeds limit {max_bytes}")
        return None

    digest = hashlib.sha256(data).hexdigest()
    processing["content_sha256"] = digest
    if digest in seen_hashes:
        processing.update(status="duplicate_content", duplicate_of=seen_hashes[digest],
                          reason="Identical content already processed in this run")
        return None
    seen_hashes[digest] = doc.relative_path

    parsed = parse_content(data, doc.extension, ocr_engine=ocr_engine)
    del data  # Release the original document bytes as early as possible.
    if text_cache is not None:
        try:
            text_cache.save(digest, parsed)
        except OSError as exc:
            processing["text_cache_error"] = str(exc)[:200]
    return parsed


def _replayed_parse(doc, record, seen_hashes, text_cache):
    """Replay mode: reuse the parsed text cached by a previous run (no download)."""
    processing = record["processing"]
    previous = doc.replay
    digest = previous.get("content_sha256")
    if digest:
        processing["content_sha256"] = digest
    if digest and digest in seen_hashes:
        processing.update(status="duplicate_content", duplicate_of=seen_hashes[digest],
                          reason="Identical content already processed in this run")
        return None
    parsed = None
    if text_cache is not None and digest:
        try:
            parsed = text_cache.load(digest)
        except Exception as exc:  # Corrupt or incompatible cache file: a per-document status, not a crash.
            processing.update(status="replay_text_unavailable",
                              reason=f"Cached text unreadable: {type(exc).__name__}")
            return None
    if parsed is None:
        previous_status = previous.get("status")
        if previous_status in REPLAY_TERMINAL_STATUSES:
            processing.update(status=previous_status, reason=f"Replayed: {previous.get('reason') or ''}".strip())
        else:
            # The document needed its text (e.g. it was processed) but the cache does not have it.
            processing.update(status="replay_text_unavailable",
                              reason=f"No cached text (previous status: {previous_status})")
        return None
    seen_hashes[digest] = doc.relative_path
    # Apply the current short-text rule to text cached under older settings.
    parsed.status, parsed.reason = accept_short_text(parsed.status, parsed.reason,
                                                     parsed.extraction_text, parsed.details)
    return parsed


AGREEMENT_FAMILIES = {"PVA_AGREEMENT", "SDEA_AGREEMENT", "CTSRP_AGREEMENT"}
# Statuses decided without document text; replay can copy them from the previous run.
REPLAY_TERMINAL_STATUSES = {"unsupported_format", "skipped_size_limit", "access_denied", "download_error",
                            "listed", "parse_error", "ocr_required", "no_extractable_text"}
AGREEMENT_DOCUMENT_TYPES = {"Pharmacovigilance Agreement", "Safety Data Exchange Agreement",
                            "Clinical Trial Safety Reporting Procedure"}


def in_extraction_scope(scope, register_entry, family, document_type):
    """Agreements only (scope "agreements") or every document ("all").

    The register DocumentType decides when the document is registered; otherwise the
    classifier's family/document type is used.
    """
    if scope == "all":
        return True
    register_type = ((register_entry or {}).get("record") or {}).get("DocumentType")
    if register_type:
        return str(register_type).strip().casefold() in settings.REGISTER_AGREEMENT_TYPES
    return family in AGREEMENT_FAMILIES or document_type in AGREEMENT_DOCUMENT_TYPES


def attach_register(record, lookup):
    """Add the register entry and compare its DocumentType with the pipeline's classification."""
    entry = dict(lookup)
    register_type = (entry.get("record") or {}).get("DocumentType")
    if register_type and record.get("business_metadata"):
        entry["document_type_check"] = compare_document_type(
            register_type, (record.get("classification") or {}).get("family"),
            record["business_metadata"]["type_of_document"]["value"])
    record["register"] = entry


def csv_row(record):
    file_info = record["file"]
    processing = record["processing"]
    classification = record.get("classification") or {}
    template = record.get("template_match") or {}
    review = record.get("review") or {}
    row = {
        "source": file_info.get("source"),
        "file_name": file_info.get("file_name"),
        "relative_path": file_info.get("relative_path"),
        "file_extension": file_info.get("file_extension"),
        "size_bytes": file_info.get("size_bytes"),
        "modified": file_info.get("modified"),
        "document_id": file_info.get("document_id"),
        "location_url": file_info.get("location_url"),
        "status": processing.get("status"),
        "reason": processing.get("reason"),
        "extraction_method": processing.get("extraction_method"),
        "content_sha256": processing.get("content_sha256"),
        "document_family": classification.get("family"),
        "classification_method": classification.get("method"),
        "best_template": template.get("best_template"),
        "template_status": template.get("status"),
        "template_score": template.get("score"),
        "template_confidence": template.get("confidence"),
        "template_alternatives": [a["template"] for a in template.get("alternatives", [])],
        "extraction_rule_set": template.get("extraction_rule_set"),
        "fields_requiring_review": review.get("fields_requiring_review"),
        "missing_fields": review.get("missing_fields"),
        "permissions_status": (record.get("permissions") or {}).get("status"),
        "fields_extracted": (record.get("extraction_summary") or {}).get("extracted"),
        "fields_total": (record.get("extraction_summary") or {}).get("fields_total"),
        "template_fields_filled": (record.get("extraction_summary") or {}).get("template_fields_filled"),
        "template_fields_linked": (record.get("extraction_summary") or {}).get("template_fields_linked"),
        "register_status": (record.get("register") or {}).get("status"),
        "register_match_basis": (record.get("register") or {}).get("match_basis"),
        "register_contract_id": ((record.get("register") or {}).get("record") or {}).get("ContractID"),
        "register_document_type": ((record.get("register") or {}).get("record") or {}).get("DocumentType"),
        "register_type_check": (record.get("register") or {}).get("document_type_check"),
        "extraction_scope": record.get("extraction_scope"),
    }
    row.update(flatten_values(record.get("business_metadata") or {}))
    return {key: _cell(value) for key, value in row.items()}


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return "; ".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def write_reports(run_dir, run_info, records):
    run_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    for record in records:
        status = record["processing"]["status"]
        counts[status] = counts.get(status, 0) + 1
    run_info["status_counts"] = counts
    run_info["document_count"] = len(records)

    json_path = run_dir / "results.json"
    json_path.write_text(json.dumps({"run": run_info, "documents": records}, indent=2,
                                    ensure_ascii=False, default=str), encoding="utf-8")

    rows = [csv_row(r) for r in records]
    columns = list(CSV_BASE_COLUMNS)
    for row in rows:
        columns.extend(k for k in row if k not in columns)
    csv_path = run_dir / "results.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    (run_dir / "report.html").write_text(render_run_report(run_info, records), encoding="utf-8")
    return json_path, csv_path


# ------------------------------------------------------------------- run

def build_sharepoint_source(args, max_bytes):
    from src.sharepoint.auth import WindowsCertificateTokenProvider
    from src.sharepoint.client import SharePointClient
    from src.sharepoint.sp_reader import iter_sharepoint_documents

    site_url = args.site_url or settings.SHAREPOINT_SITE_URL
    library = args.library or settings.SHAREPOINT_LIBRARY
    if not site_url or not library:
        raise SystemExit("SharePoint mode needs --site-url and --library (or PVA_SHAREPOINT_SITE_URL / "
                         "PVA_SHAREPOINT_LIBRARY).")
    client = SharePointClient(site_url, WindowsCertificateTokenProvider.from_settings(),
                              max_retries=settings.SHAREPOINT_MAX_RETRIES,
                              timeout=settings.SHAREPOINT_TIMEOUT_SECONDS,
                              page_size=settings.SHAREPOINT_PAGE_SIZE,
                              id_window=settings.SHAREPOINT_ID_WINDOW, log=log)
    web = client.web_info()
    log(f"SharePoint site access: PASS ({web.get('Title')})")
    documents = iter_sharepoint_documents(
        client, library, folder=args.folder if args.folder is not None else settings.SHAREPOINT_FOLDER,
        strategy=args.strategy, include_fields=args.include_fields,
        include_permissions=args.include_permissions, max_bytes=max_bytes)
    return documents, f"sharepoint|{site_url.rstrip('/').casefold()}|{library.casefold()}", client


def build_replay_source(replay_dir):
    """Documents of a previous run, reprocessed from the text cache (no download)."""
    from src.ingestion.models import SourceDocument

    replay_dir = Path(replay_dir)
    results = replay_dir / "results.json"
    if results.is_file():
        records = json.loads(results.read_text(encoding="utf-8"))["documents"]
    else:
        partial_file = replay_dir / "results.partial.jsonl"
        if not partial_file.is_file():
            raise FileNotFoundError(f"No results.json or results.partial.jsonl in {replay_dir}")
        records = [json.loads(line) for line in partial_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    def documents():
        for record in records:
            info = record["file"]
            yield SourceDocument(
                source=info.get("source") or "replay",
                document_id=info.get("document_id") or info.get("relative_path"),
                file_name=info.get("file_name") or "",
                relative_path=info.get("relative_path") or "",
                size_bytes=info.get("size_bytes"),
                created=info.get("created"),
                modified=info.get("modified"),
                version=info.get("version"),
                location={k[len("location_"):]: v for k, v in info.items() if k.startswith("location_")},
                source_metadata=record.get("source_metadata") or {},
                permissions=record.get("permissions") or {},
                replay=record.get("processing") or {},
            )
    return documents(), f"replay|{replay_dir.resolve()}".casefold()


def register_lookup(register_index, doc):
    return register_index.lookup(doc.file_name, doc.source_metadata, id_field=settings.REGISTER_ID_FIELD)


def run(args):
    started = utc_now()
    max_bytes = args.max_file_mb * 1024 * 1024
    output_root = Path(args.output) if args.output else settings.PIPELINE_OUTPUT_FOLDER
    run_dir = output_root / f"{args.source}_{started.strftime('%Y%m%d_%H%M%S')}"
    run_dir.mkdir(parents=True, exist_ok=True)
    partial_path = run_dir / "results.partial.jsonl"

    run_info = {
        "schema_version": SCHEMA_VERSION,
        "started_at_utc": started.isoformat(),
        "source": args.source,
        "list_only": args.list_only,
        "incremental": args.incremental,
        "max_file_mb": args.max_file_mb,
        "extraction_scope": args.scope,
        "exact_template_identification_verified": settings.EXACT_TEMPLATE_IDENTIFICATION_VERIFIED,
        "errors": [],
    }

    client = None
    try:
        if args.source == "local":
            root = Path(args.path or settings.DOCUMENT_FOLDER)
            documents = iter_local_documents(root, recursive=not args.no_recursive)
            state_key = f"local|{root.resolve()}".casefold()
            run_info["root"] = str(root.resolve())
        elif args.source == "replay":
            if not args.replay_run:
                raise SystemExit("--source replay needs --replay-run <previous run folder>")
            documents, state_key = build_replay_source(args.replay_run)
            run_info["replay_of"] = str(Path(args.replay_run).resolve())
            try:  # Keep the original source description (site, library) for reports.
                previous = json.loads((Path(args.replay_run) / "run_info.json").read_text(encoding="utf-8"))
                run_info.update({k: previous[k] for k in ("site_url", "library", "root") if previous.get(k)})
            except (OSError, ValueError):
                pass
        else:
            documents, state_key, client = build_sharepoint_source(args, max_bytes)
            run_info["site_url"] = client.site_url
            run_info["library"] = args.library or settings.SHAREPOINT_LIBRARY
    except Exception as exc:
        run_info["errors"].append(f"{type(exc).__name__}: {str(exc)[:400]}")
        log(f"SOURCE UNAVAILABLE: {type(exc).__name__}: {str(exc)[:300]}")
        write_reports(run_dir, run_info, [])
        return 2

    text_cache = None
    if args.source == "replay" or args.text_cache:
        from src.processing.text_cache import TextCache
        text_cache = TextCache(args.text_cache_folder or settings.TEXT_CACHE_FOLDER)
        run_info["text_cache"] = "read" if args.source == "replay" else "write"

    repository = None if args.list_only else load_template_repository()
    if not args.list_only and repository is None:
        log("Warning: template repository unavailable; template matching will be skipped.")

    ocr_engine = None
    if args.ocr and not args.list_only and args.source != "replay":
        from src.utils import windows_ocr
        if windows_ocr.is_available():
            ocr_engine = partial(windows_ocr.ocr_pdf_pages, dpi=settings.OCR_DPI)
            log(f"OCR: enabled (Windows built-in OCR, up to {settings.OCR_MAX_PAGES} pages per PDF)")
        else:
            log("OCR: requested but Windows OCR is not available on this computer; scanned PDFs stay ocr_required")
    run_info["ocr_enabled"] = ocr_engine is not None

    register_index = None
    register_path = None
    expected = None
    if args.register:
        try:
            register_path = Path(args.register)
            register_index = RegisterIndex(load_register(register_path))
            run_info["register"] = register_path.name
            log(f"Register: {len(register_index.by_id)} documents loaded from {register_path.name}")
            if register_index.duplicates:
                log(f"Register warning: {len(register_index.duplicates)} DocumentIDs appear more than once")
            if args.register_only:
                expected = len(register_index.by_id)
                run_info["register_only"] = True
                run_info["expected_documents"] = expected
        except Exception as exc:
            register_path = None
            run_info["errors"].append(f"Register unavailable: {type(exc).__name__}: {str(exc)[:200]}")
            log(f"Register unavailable: {type(exc).__name__}: {str(exc)[:200]}")
    elif args.register_only:
        log("--register-only needs --register (or PVA_DOCUMENT_REGISTER)")
        write_reports(run_dir, run_info, [])
        return 2
    run_info["manifest"] = build_run_manifest(args, register_path, register_index)
    (run_dir / "run_info.json").write_text(json.dumps(run_info, indent=2, default=str), encoding="utf-8")

    state_file = Path(args.state_file) if args.state_file else settings.PIPELINE_STATE_FILE
    all_state = load_state(state_file) if args.incremental else {}
    state = all_state.setdefault(state_key, {})

    records, seen_hashes = [], {}
    try:
        with partial_path.open("a", encoding="utf-8") as partial_file:
            index = 0
            for doc in documents:
                lookup = register_lookup(register_index, doc) if register_index is not None else None
                if lookup is not None and args.register_only and \
                        lookup["status"] in ("NOT_IN_REGISTER", "NO_DOCUMENT_ID_IN_FILE_NAME"):
                    run_info["skipped_not_in_register"] = run_info.get("skipped_not_in_register", 0) + 1
                    continue
                index += 1
                if args.max_files and index > args.max_files:
                    break
                previous = state.get(doc.document_id)
                if args.list_only:
                    record = new_record(doc)
                    record["processing"]["status"] = "listed"
                elif args.incremental and previous and previous.get("change_key") == doc.change_key \
                        and previous.get("status") == "processed":
                    record = new_record(doc)
                    record["processing"].update(status="skipped_unchanged",
                                                reason=f"Unchanged since {previous.get('processed_at')}")
                    if previous.get("supporting_metadata"):
                        # Lets contract enrichment use unchanged supporting documents.
                        record["supporting_metadata"] = previous["supporting_metadata"]
                        record["extraction_scope"] = "out_of_scope"
                        record["classification"] = {"family": previous.get("family")}
                else:
                    record = process_document(doc, repository, max_bytes, seen_hashes, ocr_engine,
                                              register_entry=lookup, scope=args.scope, text_cache=text_cache)
                    if args.incremental:
                        state[doc.document_id] = {
                            "change_key": doc.change_key,
                            "status": record["processing"]["status"],
                            "sha256": record["processing"].get("content_sha256"),
                            "processed_at": utc_now().isoformat(),
                            "family": (record.get("classification") or {}).get("family"),
                            "supporting_metadata": record.get("supporting_metadata"),
                        }
                records.append(record)
                if lookup is not None:
                    attach_register(record, lookup)
                partial_file.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                partial_file.flush()
                log(f"[{index}{'/' + str(expected) if expected else ''}] {record['processing']['status']}: "
                    f"{doc.relative_path}")
    except Exception as exc:
        # e.g. access denied or throttling during enumeration; keep partial results.
        run_info["errors"].append(f"{type(exc).__name__}: {str(exc)[:400]}")
        log(f"RUN INTERRUPTED: {type(exc).__name__}: {str(exc)[:300]}")
    finally:
        if args.incremental:
            save_state(state_file, all_state)
        run_info["finished_at_utc"] = utc_now().isoformat()
        if client is not None:
            run_info["sharepoint_requests"] = client.request_count
        if register_index is not None and args.register_only:
            run_info["register_coverage"] = register_coverage(register_index, records)
        if register_index is not None and not args.list_only:
            def refresh(record):
                record["template_fields"] = map_fields_to_template(record["business_metadata"],
                                                                   template_for_record(record, repository))
                record["extraction_summary"] = extraction_summary(record["business_metadata"],
                                                                  record["template_fields"])
            run_info["contract_enrichment_fields_filled"] = enrich_from_contract(records, refresh)
        json_path, csv_path = write_reports(run_dir, run_info, records)
        write_document_manifest(run_dir, records)
        if register_index is not None and not args.list_only:
            try:
                write_matrix(run_dir, records, run_info)
            except Exception as exc:  # The matrix is a view; never lose the run because of it.
                log(f"Extraction matrix not written: {type(exc).__name__}: {str(exc)[:200]}")

    log("\nSUMMARY")
    for status, count in sorted(run_info["status_counts"].items()):
        log(f"  {status}: {count}")
    log(f"JSON: {json_path}")
    log(f"CSV:  {csv_path}")
    log(f"HTML: {json_path.parent / 'report.html'}  (open in Edge, or run: python demo/server.py)")
    log("Template candidates are unverified unless stated otherwise; review flagged fields.")
    return 1 if run_info["errors"] else 0


def build_parser():
    parser = argparse.ArgumentParser(description="Local/SharePoint document metadata extraction and template matching.")
    parser.add_argument("--source", choices=["local", "sharepoint", "replay"], default="local",
                        help="replay: reprocess a previous run from its cached text (see --replay-run)")
    parser.add_argument("--replay-run", help="Previous run folder to reprocess (with --source replay)")
    parser.add_argument("--scope", choices=["agreements", "all"], default=settings.EXTRACTION_SCOPE,
                        help="Extract business metadata for agreements only (default) or all documents; "
                             "template matching always covers all documents (default: PVA_EXTRACTION_SCOPE)")
    parser.add_argument("--text-cache", action="store_true",
                        help="Save parsed text (not original files) so the run can be replayed; "
                             "confidential - stays in the git-ignored output folder")
    parser.add_argument("--text-cache-folder", help="Text cache folder (default: PVA_TEXT_CACHE_FOLDER)")
    parser.add_argument("--path", help="Local folder (default: config DOCUMENT_FOLDER)")
    parser.add_argument("--no-recursive", action="store_true", help="Do not search sub-folders (local mode)")
    parser.add_argument("--site-url", help="SharePoint site URL (default: PVA_SHAREPOINT_SITE_URL)")
    parser.add_argument("--library", help="SharePoint document library title")
    parser.add_argument("--folder", help="Folder inside the library, e.g. 'Templates Folder'")
    parser.add_argument("--strategy", choices=["id-range", "folders"], default="id-range",
                        help="id-range avoids the list view threshold; folders walks folder endpoints")
    parser.add_argument("--include-fields", action="store_true", help="Read SharePoint custom column values")
    parser.add_argument("--include-permissions", action="store_true", help="Try to read item permissions")
    parser.add_argument("--list-only", action="store_true", help="Discover files without downloading/processing")
    parser.add_argument("--max-files", type=int, default=0, help="Stop after N documents (0 = no limit)")
    parser.add_argument("--max-file-mb", type=int, default=settings.MAX_FILE_MB)
    parser.add_argument("--incremental", action="store_true", help="Skip documents unchanged since last run")
    parser.add_argument("--ocr", dest="ocr", action="store_true", default=settings.OCR_ENABLED,
                        help="Read scanned PDF pages with Windows OCR (default: PVA_OCR_ENABLED, on)")
    parser.add_argument("--no-ocr", dest="ocr", action="store_false", help="Do not run OCR")
    parser.add_argument("--register", default=str(settings.DOCUMENT_REGISTER_FILE or "") or None,
                        help="Document register .xlsx/.csv (DocumentID, Name, DocumentType); "
                             "attaches register data and checks document type (default: PVA_DOCUMENT_REGISTER)")
    parser.add_argument("--register-only", action="store_true",
                        help="Process only files whose DocumentID is in the register (skipped before download)")
    parser.add_argument("--state-file", help="Incremental state file path")
    parser.add_argument("--output", help="Output folder (default: output/pipeline_runs)")
    return parser


def main(argv=None):
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
