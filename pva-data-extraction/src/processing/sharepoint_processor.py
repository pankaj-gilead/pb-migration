"""Process SDEA inventory documents directly from SharePoint, in memory.

Run from the project root, for example:
    python -m src.processing.sharepoint_processor --verify-only
    python -m src.processing.sharepoint_processor --batch-size 25
    python -m src.processing.sharepoint_processor --retry-failed --batch-size 25

Per document:
  1. Resolve the inventory record (DocumentID + Name) to one SharePoint file.
  2. Fetch the file into memory (never written to disk) with bounded concurrency.
  3. Parse it with the existing PDF/DOCX parsers (Windows OCR fallback in memory).
  4. Run the existing template matching (family classification + fingerprint
     candidates) for every parsed document.
  5. Only when the inventory DocumentType is "Agreement", run the existing
     13-field metadata extraction (bulk_processor.process_document).
     Other types are marked SKIPPED_BY_DOCUMENT_TYPE.

Results go to output/sharepoint/; the local extraction outputs are untouched.
Checkpoints keyed by DocumentID + SharePoint ETag let later runs skip
unchanged documents and retry failures.
"""

import argparse
import csv
import io
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path, PurePath

from config.settings import OUTPUT_FOLDER, SUPPORTED_EXTENSIONS, TEMPLATE_REPOSITORY_FILE
from src.sharepoint import inventory as inv

SP_OUTPUT = OUTPUT_FOLDER / "sharepoint"
RESULTS_FILE = "sharepoint_results.json"
CHECKPOINT_FILE = "sharepoint_checkpoint.json"
RESULTS_CSV = "sharepoint_results.csv"
RESOLUTION_CSV = "sharepoint_inventory_resolution.csv"
SUMMARY_FILE = "sharepoint_run_summary.txt"

AGREEMENT = "Agreement"
SKIPPED_BY_DOCUMENT_TYPE = "SKIPPED_BY_DOCUMENT_TYPE"
DEFAULT_BATCH_SIZE = 10
DEFAULT_WORKERS = 3
DEFAULT_MAX_FILE_MB = 100

FIELD_LABELS = (
    "Obligation", "Third Party Type", "Third Party Category", "Country/Territory",
    "Nature of Relationship", "Therapeutic Area", "Service Line Category",
    "Type of Document", "Main Business Agreement", "Organization", "Protocol",
    "Effective Date", "Products",
)
# Outcomes that are not retried unless the SharePoint ETag changes.
FINAL_STATUSES = {"PROCESSED", "NO_EXTRACTABLE_TEXT", "UNSUPPORTED_FORMAT", "DOCUMENT_TOO_LARGE", "EMPTY_FILE"}
# Resolution failures are recomputed from the inventory each run; never fetched.
UNRESOLVED_STATUSES = {inv.DOCUMENT_NOT_FOUND, inv.AMBIGUOUS_MATCH, inv.MISSING_FILENAME}
# Formats parsed for SharePoint documents. PDF/DOCX use the existing pipeline;
# e-mail, legacy Word and text files use src/utils/message_parser.py.
PIPELINE_EXTENSIONS = tuple(SUPPORTED_EXTENSIONS)
SHAREPOINT_EXTENSIONS = PIPELINE_EXTENSIONS + (".msg", ".eml", ".doc", ".txt")
LOCK_FILE = ".run.lock"
# Bump when parsing changes so earlier results are reprocessed automatically.
# 2: e-mail/.doc/.txt parsers; OCR for scanned images wrapped in PDF Form XObjects.
PARSER_VERSION = 2


class RunLockedError(RuntimeError):
    pass


def acquire_run_lock(output_dir):
    """One processor at a time: concurrent runs would overwrite each other's
    results and checkpoints. A lock left by a process that no longer exists is replaced."""
    output_dir.mkdir(parents=True, exist_ok=True)
    lock = output_dir / LOCK_FILE
    for _ in range(2):
        try:
            handle = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                pid = int(lock.read_text().strip() or 0)
            except (OSError, ValueError):
                pid = 0
            if pid and _process_alive(pid):
                raise RunLockedError(f"Another SharePoint processor run is active (PID {pid})")
            lock.unlink(missing_ok=True)
            continue
        with os.fdopen(handle, "w") as stream:
            stream.write(str(os.getpid()))
        return lock
    raise RunLockedError("Unable to acquire the run lock")


def _process_alive(pid):
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_atomic(path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    writer(temporary)
    os.replace(temporary, path)


def _write_json(path, data):
    def write(target):
        with target.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
    _write_atomic(path, write)


def _read_json(path, default):
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def load_repository():
    try:
        with TEMPLATE_REPOSITORY_FILE.open(encoding="utf-8") as handle:
            repository = json.load(handle)
        return repository if isinstance(repository, list) else None
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------- selection
def checkpoint_state(record, sp_file, checkpoint):
    entry = checkpoint.get(str(record["document_id"]))
    if entry is None:
        return "NEW"
    if sp_file and entry.get("etag") != sp_file.get("etag"):
        return "CHANGED"
    if entry.get("parser_version", 1) < PARSER_VERSION:
        return "OUTDATED"
    if entry.get("status") in FINAL_STATUSES:
        return "UNCHANGED"
    return "FAILED"


def select_batch(plan, checkpoint, batch_size, retry_failed=False, exclude=(), reprocess_statuses=()):
    """plan: [(record, resolution)] already filtered. Returns the next batch.

    Default runs take NEW or CHANGED documents; --retry-failed takes only
    documents whose last attempt failed. Unchanged successes are never
    reprocessed, and documents already attempted in this run (`exclude`)
    are not retried again. `reprocess_statuses` re-selects documents whose
    last outcome had one of those statuses (e.g. UNSUPPORTED_FORMAT after a
    parser was added). Unresolved records are reported separately.
    """
    wanted = {"FAILED"} if retry_failed else {"NEW", "CHANGED", "OUTDATED"}
    batch = []
    for record, resolution in plan:
        if resolution["status"] != inv.RESOLVED or record["document_id"] in exclude:
            continue
        entry = checkpoint.get(str(record["document_id"])) or {}
        if reprocess_statuses and entry.get("status") in reprocess_statuses:
            batch.append((record, resolution))
            if len(batch) >= batch_size:
                break
            continue
        if checkpoint_state(record, resolution["file"], checkpoint) in wanted:
            batch.append((record, resolution))
            if len(batch) >= batch_size:
                break
    return batch


# -------------------------------------------------------------- processing
def template_record(family, candidates, status, classification=None):
    top = candidates[0] if candidates else None
    record = {
        "family": family,
        "family_method": (
            (classification or {}).get("classification_method")
            or ("existing_metadata_pipeline" if family else None)
        ),
        "family_score": (classification or {}).get("score"),
        "match_method": "fingerprint_match within detected family",
        "template_identifier": top["template"] if top else None,
        "match_score": top["score"] if top else None,
        "candidates": candidates,
        "match_status": status,
        "review_required": True,
        "review_reason": "Template candidates are unverified; the originating template is not confirmed.",
    }
    return record


def match_template_only(name, data, repository, text=None, page_texts=None):
    """Existing template matching without metadata extraction."""
    from src.processing.bulk_processor import document_text, template_candidates
    from src.template_matching.rule_based_family_matcher import classify_document

    path = PurePath(name)
    if text is None:
        text, page_texts = document_text(path, include_pages=True, content=data)
    parse = {"text_length": len(text.strip()), "pages_with_text": len(page_texts) if page_texts else None}
    if not text.strip():
        return parse, None
    with redirect_stdout(io.StringIO()):
        classification = classify_document(path.name, text=text, content=data)
    family = classification.get("family")
    candidates, status = template_candidates(text, family, repository)
    return parse, template_record(family, candidates, status, classification)


def skipped_field_statuses():
    return {label: SKIPPED_BY_DOCUMENT_TYPE for label in FIELD_LABELS}


def process_content(record, sp_file, data, repository):
    """Parse, template-match and (Agreements only) extract metadata in memory.

    Records how many pages went through Windows OCR, and marks matcher errors
    as TEMPLATE_MATCHING_FAILED (retryable) rather than processed.
    """
    from src.processing.sharepoint_status import FAILED, template_stage
    from src.utils.pdf_parser import OCR_PAGES

    token = OCR_PAGES.set([])
    try:
        outcome = _process_content(record, sp_file, data, repository)
        ocr_pages = len(set(OCR_PAGES.get()))
    finally:
        OCR_PAGES.reset(token)
    parse = outcome.setdefault("parse", {})
    if outcome["processing_status"] in ("PROCESSED", "NO_EXTRACTABLE_TEXT"):
        parse["ocr_pages"] = ocr_pages + sum(1 for p in parse.get("parts", []) if p.get("ocr"))
    if outcome["processing_status"] == "PROCESSED" and template_stage(outcome.get("template_matching")) == FAILED:
        outcome.update(
            processing_status="TEMPLATE_MATCHING_FAILED",
            processing_reason=(outcome.get("template_matching") or {}).get("match_status") or "Template matching did not run",
        )
    return outcome


def _process_content(record, sp_file, data, repository):
    from src.processing.bulk_processor import process_document
    from src.utils.message_parser import extract_text, sniff_extension

    name = sp_file["name"]
    is_agreement = record["document_type"] == AGREEMENT
    outcome = {
        "processing_status": "ERROR", "processing_reason": "", "parse": {},
        "template_matching": None,
        "metadata_extraction_status": "NOT_RUN" if is_agreement else SKIPPED_BY_DOCUMENT_TYPE,
        "metadata": {},
        "field_review_statuses": {} if is_agreement else skipped_field_statuses(),
    }
    if not data:
        outcome.update(processing_status="EMPTY_FILE", processing_reason="SharePoint file is empty (0 bytes)")
        return outcome
    suffix = PurePath(name).suffix.lower()
    if suffix not in SHAREPOINT_EXTENSIONS:
        # Missing or unusual extension: decide the format from the content.
        detected = sniff_extension(data)
        if not detected:
            outcome.update(processing_status="UNSUPPORTED_FORMAT",
                           processing_reason=f"Unrecognized file format ({suffix or 'no extension'})")
            return outcome
        name, suffix = name + detected, detected
        outcome["parse"]["detected_format"] = detected

    if suffix not in PIPELINE_EXTENSIONS:
        return _process_other_format(outcome, name, data, repository, is_agreement, extract_text)

    if is_agreement:
        result = process_document(PurePath(name), repository, content=data)
        outcome["parse"] = {"text_length": result.get("text_length", 0)}
        if result["status"] == "PROCESSED":
            metadata = result["metadata"]
            outcome.update(
                processing_status="PROCESSED",
                metadata_extraction_status="COMPLETED",
                metadata=metadata,
                field_review_statuses=metadata.get("field_review_statuses", {}),
                template_matching=template_record(
                    result.get("document_type"), result.get("template_candidates", []),
                    result.get("template_status"),
                ),
            )
            return outcome
        if result["status"] == "SKIPPED" and result.get("reason") == "INSUFFICIENT_PDF_TEXT":
            # The existing pipeline does not extract metadata from short PDFs;
            # template matching still runs on the parsed text.
            parse, template = match_template_only(name, data, repository)
            outcome.update(
                processing_status="PROCESSED", parse=parse, template_matching=template,
                processing_reason="INSUFFICIENT_PDF_TEXT",
                metadata_extraction_status="NOT_RUN_INSUFFICIENT_TEXT",
            )
            return outcome
        if result["status"] == "SKIPPED":
            outcome.update(processing_status="NO_EXTRACTABLE_TEXT", processing_reason=result.get("reason", ""))
            return outcome
        outcome.update(processing_status="PARSE_FAILED", processing_reason=result.get("reason", ""))
        return outcome

    try:
        parse, template = match_template_only(name, data, repository)
    except Exception as exc:  # parser errors are recorded per document
        outcome.update(processing_status="PARSE_FAILED", processing_reason=f"{type(exc).__name__}: {exc}"[:300])
        return outcome
    outcome["parse"] = parse
    if template is None:
        outcome.update(processing_status="NO_EXTRACTABLE_TEXT", processing_reason="NO_EXTRACTABLE_TEXT")
        return outcome
    outcome.update(
        processing_status="PROCESSED",
        template_matching=template,
        metadata_extraction_status=SKIPPED_BY_DOCUMENT_TYPE,
        field_review_statuses=skipped_field_statuses(),
    )
    return outcome


def _process_other_format(outcome, name, data, repository, is_agreement, extract_text):
    """E-mail (.msg/.eml), legacy Word (.doc) and text files: parse body and
    attachments, then run the existing template matching on the text."""
    try:
        parsed = extract_text(name, data)
    except Exception as exc:
        outcome.update(processing_status="PARSE_FAILED", processing_reason=f"{type(exc).__name__}: {exc}"[:300])
        return outcome
    parse_info = {
        **outcome["parse"],
        "format": parsed["format"],
        "parser": parsed["method"],
        "parts": parsed["parts"],
        "attachments_parsed": sum(1 for p in parsed["parts"] if p["part"] == "attachment" and p["parsed"]),
        "attachments_not_parsed": sum(1 for p in parsed["parts"] if p["part"] == "attachment" and not p["parsed"]),
    }
    if not parsed["text"].strip():
        outcome.update(processing_status="NO_EXTRACTABLE_TEXT", processing_reason="NO_EXTRACTABLE_TEXT",
                       parse={**parse_info, "text_length": 0})
        return outcome
    try:
        parse, template = match_template_only(name, data, repository, text=parsed["text"])
    except Exception as exc:
        outcome.update(processing_status="PARSE_FAILED", processing_reason=f"{type(exc).__name__}: {exc}"[:300])
        return outcome
    outcome.update(processing_status="PROCESSED", parse={**parse_info, **parse}, template_matching=template)
    if is_agreement:
        # The 13-field pipeline reads PDF/DOCX only; no Agreement in the
        # inventory currently uses another format.
        outcome.update(metadata_extraction_status="NOT_RUN_UNSUPPORTED_FORMAT_FOR_EXTRACTION",
                       processing_reason=f"13-field extraction requires PDF/DOCX ({parsed['format']})")
    return outcome


def base_result(record, resolution):
    sp_file = resolution.get("file") or {}
    return {
        "document_id": record["document_id"],
        "contract_id": record["contract_id"],
        "document_type_id": record["document_type_id"],
        "name": record["name"],
        "creation_date": record["creation_date"],
        "classtype": record["classtype"],
        "document_type": record["document_type"],
        "inventory_flags": record["flags"],
        "resolution_status": resolution["status"],
        "match_method": resolution.get("match_method"),
        "sharepoint": {
            "file_name": sp_file.get("name"),
            "unique_id": sp_file.get("unique_id"),
            "etag": sp_file.get("etag"),
            "size": sp_file.get("size"),
            "modified": sp_file.get("modified"),
        },
    }


def precheck(sp_file, max_bytes):
    """Statuses decided from listing metadata alone (no download).

    Files with an unknown or missing extension are downloaded and their
    format is detected from the content.
    """
    if sp_file.get("size") == 0:
        return "EMPTY_FILE", "SharePoint file is empty (0 bytes)"
    if sp_file.get("size") is not None and sp_file["size"] > max_bytes:
        return "DOCUMENT_TOO_LARGE", f"File size {sp_file['size']} exceeds {max_bytes} bytes"
    return None, None


_WORKER_REPOSITORY = None


def _init_worker():
    """Process-pool initializer: persistent OCR and the template repository."""
    global _WORKER_REPOSITORY
    os.environ["PVA_OCR_PERSISTENT"] = "1"
    _WORKER_REPOSITORY = load_repository()


def _worker_process(record, sp_file, data):
    # Runs in a separate process, so the pipeline's stdout redirection and
    # Windows OCR do not interfere with other documents.
    return process_content(record, sp_file, data, _WORKER_REPOSITORY)


def _build_result(record, resolution, status, reason, outcome, started):
    result = base_result(record, resolution)
    not_run = {
        "metadata_extraction_status": (
            "NOT_RUN" if record["document_type"] == AGREEMENT else SKIPPED_BY_DOCUMENT_TYPE
        ),
        "field_review_statuses": (
            {} if record["document_type"] == AGREEMENT else skipped_field_statuses()
        ),
    }
    if outcome is None:
        result.update(processing_status=status, processing_reason=reason, parse={},
                      template_matching=None, metadata={}, **not_run)
    elif isinstance(outcome, BaseException):
        result.update(processing_status="ERROR",
                      processing_reason=f"{type(outcome).__name__}: {outcome}"[:300],
                      parse={}, template_matching=None, metadata={}, **not_run)
    else:
        result.update(outcome)
    result["retrieved_in_memory"] = status is None
    result["parser_version"] = PARSER_VERSION
    result["processed_at"] = _now()
    result["processing_seconds"] = round(time.monotonic() - started, 2)
    return result


def run_batch(batch, reader, repository, max_workers, max_bytes, log=print, process_workers=1):
    """Fetch with bounded concurrency; parse, OCR, template-match and extract.

    process_workers=1 processes on the main thread (the pipeline redirects
    stdout, so threads cannot be used). process_workers>1 uses separate
    worker processes, each with a persistent Windows OCR process. Document
    bytes are held in memory only and at most 2 x process_workers documents
    are in flight.
    """
    from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
    from src.sharepoint.sp_reader import SharePointError

    results = []

    def fetch(item):
        record, resolution = item
        status, reason = precheck(resolution["file"], max_bytes)
        if status:
            return item, None, status, reason
        try:
            return item, reader.download_file(resolution["file"]["unique_id"], max_bytes), None, None
        except SharePointError as exc:
            return item, None, exc.code, str(exc)

    def finish(record, resolution, status, reason, outcome, started):
        result = _build_result(record, resolution, status, reason, outcome, started)
        results.append(result)
        log(f"[{len(results)}/{len(batch)}] {result['processing_status']}: "
            f"DocumentID {record['document_id']} ({record['document_type']})"
            + (f" - {result['processing_reason']}" if result["processing_reason"] else ""))

    if process_workers <= 1:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            pending = []
            queue = list(batch)
            while queue or pending:
                while queue and len(pending) < max_workers:
                    pending.append(pool.submit(fetch, queue.pop(0)))
                (record, resolution), data, status, reason = pending.pop(0).result()
                started = time.monotonic()
                outcome = None
                if data is not None:
                    try:
                        outcome = process_content(record, resolution["file"], data, repository)
                    except Exception as exc:
                        outcome = exc
                    finally:
                        del data  # content is held in memory only for the duration of processing
                finish(record, resolution, status, reason, outcome, started)
        return results

    limit = process_workers * 2
    with ThreadPoolExecutor(max_workers=max_workers) as fetch_pool, \
            ProcessPoolExecutor(max_workers=process_workers, initializer=_init_worker) as workers:
        queue = list(batch)
        fetching, processing = {}, {}
        while queue or fetching or processing:
            while queue and len(fetching) + len(processing) < limit:
                item = queue.pop(0)
                fetching[fetch_pool.submit(fetch, item)] = item
            done, _ = wait(list(fetching) + list(processing), return_when=FIRST_COMPLETED)
            for future in done:
                if future in fetching:
                    fetching.pop(future)
                    (record, resolution), data, status, reason = future.result()
                    if data is None:
                        finish(record, resolution, status, reason, None, time.monotonic())
                    else:
                        submitted = workers.submit(_worker_process, record, resolution["file"], data)
                        processing[submitted] = (record, resolution, time.monotonic())
                        del data
                else:
                    record, resolution, started = processing.pop(future)
                    try:
                        outcome = future.result()
                    except Exception as exc:  # worker crash: recorded as retryable ERROR
                        outcome = exc
                    finish(record, resolution, None, None, outcome, started)
    return results


# ----------------------------------------------------------------- outputs
def _field_value(metadata, label):
    keys = {
        "Third Party Type": "third_party_type", "Third Party Category": "third_party_category",
        "Country/Territory": "territory", "Nature of Relationship": "nature_of_relationship",
        "Therapeutic Area": "therapeutic_area", "Service Line Category": "service_line_category",
        "Type of Document": "document_type", "Main Business Agreement": "main_business_agreement",
        "Organization": "organization", "Protocol": "protocol", "Effective Date": "effective_date",
        "Products": "products",
    }
    if label == "Obligation":
        count = len(metadata.get("obligation") or [])
        return f"{count} obligation candidates" if count else ""
    if label == "Type of Document" and metadata.get("type_of_document"):
        return str(metadata["type_of_document"])
    value = metadata.get(keys[label])
    if isinstance(value, list):
        return "; ".join(str(v) for v in value)
    return "" if value is None else str(value)


def write_results_csv(path, documents):
    columns = [
        "DocumentID", "ContractID", "Name", "Classtype", "DocumentType", "ResolutionStatus",
        "ProcessingStatus", "ProcessingReason", "RetrievedInMemory", "TemplateFamily",
        "TemplateIdentifier", "TemplateMatchScore", "TemplateMatchStatus", "TemplateReviewRequired",
        "MetadataExtractionStatus",
    ]
    for label in FIELD_LABELS:
        columns += [label, f"{label} Status"]

    def write(target):
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            for doc in sorted(documents.values(), key=lambda d: d["document_id"]):
                template = doc.get("template_matching") or {}
                row = [
                    doc["document_id"], doc["contract_id"], doc["name"], doc["classtype"],
                    doc["document_type"], doc["resolution_status"], doc["processing_status"],
                    doc.get("processing_reason", ""), doc.get("retrieved_in_memory", False),
                    template.get("family") or "", template.get("template_identifier") or "",
                    template.get("match_score") if template.get("match_score") is not None else "",
                    template.get("match_status") or "", template.get("review_required", ""),
                    doc.get("metadata_extraction_status", ""),
                ]
                statuses = doc.get("field_review_statuses") or {}
                for label in FIELD_LABELS:
                    row += [_field_value(doc.get("metadata") or {}, label), statuses.get(label, "")]
                writer.writerow(row)
    _write_atomic(path, write)


def write_resolution_csv(path, plan, checkpoint):
    def write(target):
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow([
                "DocumentID", "ContractID", "Name", "Classtype", "DocumentType", "InventoryFlags",
                "ResolutionStatus", "MatchMethod", "SharePointFileName", "SharePointFolder",
                "UniqueId", "ETag", "Size", "CheckpointState", "ReviewCandidates",
            ])
            for record, resolution in plan:
                sp_file = resolution.get("file") or {}
                writer.writerow([
                    record["document_id"], record["contract_id"], record["name"] or "",
                    record["classtype"] or "", record["document_type"] or "",
                    "; ".join(record["flags"]), resolution["status"],
                    resolution.get("match_method") or "", sp_file.get("name", ""),
                    sp_file.get("folder", ""), sp_file.get("unique_id", ""),
                    sp_file.get("etag", ""), sp_file.get("size", ""),
                    checkpoint_state(record, sp_file or None, checkpoint)
                    if resolution["status"] == inv.RESOLVED else "",
                    "; ".join(resolution.get("candidates") or []),
                ])
    _write_atomic(path, write)


def summarize(results):
    def count(key):
        counter = {}
        for item in results:
            value = item.get(key)
            counter[value] = counter.get(value, 0) + 1
        return counter
    return {
        "documents": len(results),
        "processing_status": count("processing_status"),
        "metadata_extraction_status": count("metadata_extraction_status"),
        "document_type": count("document_type"),
        "template_matching_run": sum(1 for r in results if r.get("template_matching")),
        "retrieved_in_memory": sum(1 for r in results if r.get("retrieved_in_memory")),
    }


# --------------------------------------------------------------------- cli
def build_plan(records, files, filters=None):
    index = inv.build_file_index(files)
    plan = [
        (record, inv.resolve_record(record, index))
        for record in sorted(records, key=lambda r: (r["document_id"] is None, r["document_id"] or 0))
        if inv.eligible(record)
    ]
    return apply_filters(plan, filters or {})


def apply_filters(plan, filters):
    def keep(record):
        if filters.get("document_types") and record["document_type"] not in filters["document_types"]:
            return False
        if filters.get("classtypes") and record["classtype"] not in filters["classtypes"]:
            return False
        if filters.get("document_ids") and record["document_id"] not in filters["document_ids"]:
            return False
        if filters.get("contract_ids") and record["contract_id"] not in filters["contract_ids"]:
            return False
        return True
    return [(record, resolution) for record, resolution in plan if keep(record)]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--inventory", help="Path to SDEADocumentDetails-Active.xlsx "
                        "(defaults to PVA_DOCUMENT_REGISTER from .env)")
    parser.add_argument("--sheet", default="Sheet1")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--max-workers", type=int, default=DEFAULT_WORKERS,
                        help="Concurrent SharePoint downloads (bounded)")
    parser.add_argument("--process-workers", type=int, default=max(1, (os.cpu_count() or 2) - 1),
                        help="Documents parsed/OCR'd/extracted in parallel worker processes "
                             "(default: CPU cores - 1; 1 = sequential)")
    parser.add_argument("--max-file-mb", type=float, default=DEFAULT_MAX_FILE_MB)
    parser.add_argument("--document-type", action="append", dest="document_types",
                        choices=inv.VALID_DOCUMENT_TYPES)
    parser.add_argument("--classtype", action="append", dest="classtypes")
    parser.add_argument("--document-ids", help="Comma-separated DocumentIDs")
    parser.add_argument("--contract-ids", help="Comma-separated ContractIDs")
    parser.add_argument("--retry-failed", action="store_true",
                        help="Process only documents whose previous attempt failed")
    parser.add_argument("--all-batches", action="store_true",
                        help="Keep running batches (checkpointed after each) until none remain")
    parser.add_argument("--reprocess-status", action="append", dest="reprocess_statuses", default=[],
                        help="Also reprocess documents whose last outcome had this status "
                             "(e.g. UNSUPPORTED_FORMAT after adding a parser)")
    parser.add_argument("--verify-only", action="store_true",
                        help="Authenticate, inspect the library and resolve the inventory; no downloads")
    parser.add_argument("--output-dir", default=str(SP_OUTPUT))
    args = parser.parse_args(argv)
    if args.batch_size < 1 or args.max_workers < 1:
        parser.error("--batch-size and --max-workers must be positive")
    return args


def _ids(text):
    return {int(x) for x in text.split(",") if x.strip()} if text else None


def main(argv=None):
    from src.sharepoint.sp_auth import CertificateTokenProvider
    from src.sharepoint.sp_config import (
        SharePointConfigError, describe_configuration, load_sharepoint_config, require_complete,
    )
    from src.sharepoint.sp_reader import SharePointError, SharePointReader

    args = parse_args(argv)
    # One long-lived Windows OCR process instead of one PowerShell per page
    # (same engine and output; see src/utils/windows_ocr.py).
    os.environ["PVA_OCR_PERSISTENT"] = "1"
    output_dir = Path(args.output_dir)
    config = load_sharepoint_config()
    description = describe_configuration(config)
    print("Configuration variables set:", ", ".join(description["variables_set"]))
    print("Authentication method:", description["auth_method"])
    try:
        require_complete(config)
    except SharePointConfigError as exc:
        print(f"Configuration error: {exc}")
        return 2

    inventory_path = args.inventory or config.document_register
    if not inventory_path or not Path(inventory_path).is_file():
        print("Inventory not found. PVA_DOCUMENT_REGISTER does not point to an existing file; "
              "pass --inventory PATH.")
        return 2
    records, issues = inv.load_inventory(inventory_path, args.sheet)
    active = [r for r in records if r["active"] == 1]
    print(f"Inventory: {len(records)} records, {len(active)} active, {len(issues)} flags")

    reader = SharePointReader(config, CertificateTokenProvider(config))
    try:
        access = reader.verify_access()
        print(f"SharePoint access verified: site '{access['site_title']}', "
              f"library '{access['library_title']}' ({access['library_item_count']} items)")
        files = reader.list_library_files()
    except SharePointError as exc:
        print(f"SharePoint access failed: {exc.code}: {exc}")
        return 3
    folders = sorted({f["folder"] for f in files})
    print(f"Library files listed: {len(files)} in {len(folders)} folder(s)")
    try:
        from src.sharepoint.source_links import LINKS_FILE, refresh_source_links
        links = refresh_source_links(reader, output_dir / LINKS_FILE.name)
        print(f"Source links refreshed for {len(links)} files")
    except SharePointError as exc:
        print(f"Warning: source links not refreshed ({exc.code}); dashboard shows SOURCE_LINK_UNAVAILABLE")

    filters = {
        "document_types": set(args.document_types or []),
        "classtypes": set(args.classtypes or []),
        "document_ids": _ids(args.document_ids),
        "contract_ids": _ids(args.contract_ids),
    }
    # The resolution report always covers the whole inventory; filters only
    # narrow what this run processes.
    full_plan = build_plan(records, files, {})
    plan = apply_filters(full_plan, filters)
    checkpoint = _read_json(output_dir / CHECKPOINT_FILE, {})
    write_resolution_csv(output_dir / RESOLUTION_CSV, full_plan, checkpoint)
    resolution_counts = {}
    for _, resolution in full_plan:
        resolution_counts[resolution["status"]] = resolution_counts.get(resolution["status"], 0) + 1
    print("Resolution (whole inventory):", json.dumps(resolution_counts))
    if args.verify_only:
        from src.processing.sharepoint_status import write_reconciliation_report
        write_reconciliation_report(output_dir)
        print(f"Verification only; wrote {output_dir / RESOLUTION_CSV} and the reconciliation report")
        return 0

    repository = load_repository()
    if repository is None:
        print("Warning: template repository unavailable; template status will say so.")
    try:
        lock = acquire_run_lock(output_dir)
    except RunLockedError as exc:
        print(f"Not started: {exc}")
        return 4
    try:
        return _run_batches(args, output_dir, plan, full_plan, checkpoint, reader, repository,
                            resolution_counts, access)
    finally:
        lock.unlink(missing_ok=True)


def _run_batches(args, output_dir, plan, full_plan, checkpoint, reader, repository,
                 resolution_counts, access):
    started = time.monotonic()
    attempted = set()
    all_results = []
    batch_number = 0
    reprocess = set(args.reprocess_statuses or [])
    while True:
        batch = select_batch(plan, checkpoint, args.batch_size, args.retry_failed,
                             exclude=attempted, reprocess_statuses=reprocess)
        if not batch:
            break
        batch_number += 1
        print(f"Batch {batch_number}: {len(batch)} document(s)"
              + (" (retrying failures)" if args.retry_failed else ""), flush=True)
        attempted.update(record["document_id"] for record, _ in batch)
        results = run_batch(batch, reader, repository, args.max_workers,
                            int(args.max_file_mb * 1024 * 1024), process_workers=args.process_workers)
        all_results += results
        save_batch(output_dir, results, checkpoint, {
            "completed_at": _now(),
            "elapsed_seconds": round(time.monotonic() - started, 1),
            "batches": batch_number,
            "batch_size": args.batch_size,
            "retry_failed": args.retry_failed,
            "summary": summarize(all_results),
            "resolution": resolution_counts,
            "site": access["site_title"],
            "library": access["library_title"],
        })
        if not args.all_batches:
            break
    if not all_results:
        print("Selected 0 document(s); nothing to process.")
        return 0
    write_resolution_csv(output_dir / RESOLUTION_CSV, full_plan, checkpoint)
    print(json.dumps(summarize(all_results), indent=2))
    return 0 if all(r["processing_status"] in FINAL_STATUSES for r in all_results) else 1


def save_batch(output_dir, results, checkpoint, run):
    """Merge one batch into the stored results and checkpoint (written atomically)."""
    stored = _read_json(output_dir / RESULTS_FILE, {"documents": {}})
    documents = stored.get("documents", {})
    for result in results:
        documents[str(result["document_id"])] = result
        checkpoint[str(result["document_id"])] = {
            "etag": result["sharepoint"]["etag"],
            "unique_id": result["sharepoint"]["unique_id"],
            "status": result["processing_status"],
            "processed_at": result["processed_at"],
            "parser_version": PARSER_VERSION,
        }
    _write_json(output_dir / RESULTS_FILE, {
        "generated_at": _now(), "last_run": run, "documents": documents,
    })
    _write_json(output_dir / CHECKPOINT_FILE, checkpoint)
    write_results_csv(output_dir / RESULTS_CSV, documents)
    with (output_dir / SUMMARY_FILE).open("w", encoding="utf-8") as handle:
        handle.write("SHAREPOINT BATCH PROCESSING SUMMARY\n" + "=" * 72 + "\n")
        handle.write(json.dumps(run, indent=2) + "\n")
    from src.processing.sharepoint_status import write_reconciliation_report
    write_reconciliation_report(output_dir, documents)


if __name__ == "__main__":
    sys.exit(main())
