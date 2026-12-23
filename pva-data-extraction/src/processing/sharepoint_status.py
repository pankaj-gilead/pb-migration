"""Stage and overall statuses for SharePoint inventory documents, and the
reconciliation report. Single source of truth for the processor, the
dashboard API and tests.

Overall status is mutually exclusive: PROCESSED, PENDING or FAILED, so
    inventory total = processed + pending + failed.

A document is PROCESSED only when it was retrieved, parsed and template
matching executed (a candidate was found or legitimately none matched) and:
  - Agreement: the 13-field metadata extraction completed;
  - other DocumentTypes: metadata extraction was SKIPPED_BY_DOCUMENT_TYPE.
DocumentType never decides whether a document is fetched, parsed or
template-matched; it only decides whether metadata extraction runs.
"""

import csv
import json
import os
from collections import Counter
from pathlib import Path

AGREEMENT = "Agreement"
SKIPPED_BY_DOCUMENT_TYPE = "SKIPPED_BY_DOCUMENT_TYPE"
PROCESSED, PENDING, FAILED = "PROCESSED", "PENDING", "FAILED"

TEMPLATE_CANDIDATE_FOUND = "CANDIDATE_FOUND"
TEMPLATE_NOT_FOUND = "TEMPLATE_NOT_FOUND"
TEMPLATE_EXECUTED = {TEMPLATE_CANDIDATE_FOUND, TEMPLATE_NOT_FOUND}
# Matcher outcomes meaning "ran, legitimately no candidate".
NO_CANDIDATE_STATUSES = {"NO_FAMILY", "NO_FAMILY_TEMPLATES", "NO_POSITIVE_MATCH"}
TEMPLATE_FAILURE_PREFIXES = ("MATCHER_ERROR", "REPOSITORY_UNAVAILABLE")

RETRIEVAL_FAILURES = {
    "AUTHENTICATION_FAILED", "PERMISSION_DENIED", "THROTTLED", "NETWORK_ERROR",
    "SHAREPOINT_ERROR", "DOCUMENT_NOT_FOUND",
}
RETRYABLE_STATUSES = RETRIEVAL_FAILURES | {"ERROR", "PARSE_FAILED", "TEMPLATE_MATCHING_FAILED"}
PARSED_STATUSES = {"PROCESSED", "TEMPLATE_MATCHING_FAILED"}

STAGES = ("resolution", "retrieval", "parsing", "ocr", "template_matching", "metadata_extraction")


def template_stage(template):
    if not template:
        return "NOT_RUN"
    if template.get("template_identifier"):
        return TEMPLATE_CANDIDATE_FOUND
    status = template.get("match_status") or ""
    if status.startswith(TEMPLATE_FAILURE_PREFIXES) or not status:
        return FAILED
    if status in NO_CANDIDATE_STATUSES or status == "UNVERIFIED_CANDIDATE":
        return TEMPLATE_NOT_FOUND
    return FAILED


def derive(result, resolution_status, document_type):
    """Stage statuses plus overall status for one inventory document.

    `result` is the stored processing result, or None if never processed.
    """
    is_agreement = document_type == AGREEMENT
    stages = {stage: "NOT_STARTED" for stage in STAGES}
    stages["resolution"] = resolution_status or "UNKNOWN"
    if result is None:
        if resolution_status != "RESOLVED":
            return _finish(stages, FAILED, "resolution", resolution_status, False)
        stages["metadata_extraction"] = "NOT_STARTED" if is_agreement else SKIPPED_BY_DOCUMENT_TYPE
        return _finish(stages, PENDING, None, "", False)

    status = result.get("processing_status") or "ERROR"
    reason = result.get("processing_reason") or status
    parse = result.get("parse") or {}
    retrieved = bool(result.get("retrieved_in_memory"))

    if retrieved:
        stages["retrieval"] = "COMPLETED"
    elif status in RETRIEVAL_FAILURES:
        stages["retrieval"] = FAILED
    elif status == "EMPTY_FILE":
        stages["retrieval"] = "NOT_REQUIRED_EMPTY_FILE"
    elif status == "DOCUMENT_TOO_LARGE":
        stages["retrieval"] = "NOT_ATTEMPTED_TOO_LARGE"
    elif status == "UNSUPPORTED_FORMAT":
        stages["retrieval"] = "NOT_ATTEMPTED"

    if status in PARSED_STATUSES:
        stages["parsing"] = "COMPLETED"
    elif status == "NO_EXTRACTABLE_TEXT":
        stages["parsing"] = "NO_TEXT"
    elif status == "UNSUPPORTED_FORMAT":
        stages["parsing"] = "UNSUPPORTED_FORMAT"
    elif status == "EMPTY_FILE":
        stages["parsing"] = "EMPTY_FILE"
    elif status in ("PARSE_FAILED", "ERROR") and retrieved:
        stages["parsing"] = FAILED

    if stages["parsing"] in ("COMPLETED", "NO_TEXT"):
        if "ocr_pages" in parse:
            stages["ocr"] = f"APPLIED ({parse['ocr_pages']} page(s))" if parse["ocr_pages"] else "NOT_REQUIRED"
        else:
            stages["ocr"] = "NOT_RECORDED"

    stages["template_matching"] = template_stage(result.get("template_matching"))
    if status == "TEMPLATE_MATCHING_FAILED":
        stages["template_matching"] = FAILED
    metadata = result.get("metadata_extraction_status") or "NOT_RUN"
    stages["metadata_extraction"] = SKIPPED_BY_DOCUMENT_TYPE if not is_agreement else metadata

    retryable = status in RETRYABLE_STATUSES
    if stages["parsing"] != "COMPLETED":
        failed_stage = "retrieval" if stages["retrieval"] in (FAILED, "NOT_ATTEMPTED_TOO_LARGE") else "parsing"
        return _finish(stages, FAILED, failed_stage, reason, retryable)
    if stages["template_matching"] not in TEMPLATE_EXECUTED:
        return _finish(stages, FAILED, "template_matching", reason, True)
    if is_agreement and metadata != "COMPLETED":
        return _finish(stages, FAILED, "metadata_extraction", reason if reason != status else metadata,
                       metadata in ("NOT_RUN", FAILED))
    return _finish(stages, PROCESSED, None, "", False)


def _finish(stages, overall, failure_stage, failure_reason, retryable):
    return {
        "stages": stages,
        "overall_status": overall,
        "failure_stage": failure_stage,
        "failure_reason": failure_reason or "",
        "retryable": retryable,
    }


def collect(results, resolution_rows):
    """Merge stored results (by DocumentID) with the whole-inventory resolution rows."""
    entries = []
    seen = set()
    for row in resolution_rows:
        if not str(row.get("DocumentID", "")).isdigit():
            continue
        document_id = int(row["DocumentID"])
        seen.add(document_id)
        result = results.get(str(document_id)) or results.get(document_id)
        entries.append(_entry(document_id, row, result))
    for key, result in results.items():
        document_id = int(key)
        if document_id not in seen:  # processed but resolution report missing
            entries.append(_entry(document_id, {}, result))
    entries.sort(key=lambda e: e["document_id"])
    return entries


def _entry(document_id, row, result):
    document_type = (result or {}).get("document_type") or row.get("DocumentType") or None
    resolution = (result or {}).get("resolution_status") or row.get("ResolutionStatus")
    return {
        "document_id": document_id,
        "document_type": document_type,
        "row": row,
        "result": result,
        **derive(result, resolution, document_type),
    }


def reconcile(entries):
    overall = Counter(e["overall_status"] for e in entries)
    stage = lambda name: Counter(e["stages"][name] for e in entries)  # noqa: E731
    template = stage("template_matching")
    agreements = [e for e in entries if e["document_type"] == AGREEMENT]
    others = [e for e in entries if e["document_type"] != AGREEMENT]
    processed = [e for e in entries if e["overall_status"] == PROCESSED]
    metrics = {
        "total_inventory_documents": len(entries),
        "successfully_processed": overall[PROCESSED],
        "pending": overall[PENDING],
        "failed": overall[FAILED],
        "template_matching_completed": sum(template[s] for s in TEMPLATE_EXECUTED),
        "template_candidate_found": template[TEMPLATE_CANDIDATE_FOUND],
        "template_not_found": template[TEMPLATE_NOT_FOUND],
        "agreements_total": len(agreements),
        "agreements_with_metadata_completed": sum(
            1 for e in agreements if e["stages"]["metadata_extraction"] == "COMPLETED"),
        "non_agreements_total": len(others),
        "non_agreements_processed_template_matching_completed": sum(
            1 for e in others if e["overall_status"] == PROCESSED),
        "retrieved_in_memory": sum(1 for e in entries if e["stages"]["retrieval"] == "COMPLETED"),
        "ocr_applied": sum(1 for e in entries if e["stages"]["ocr"].startswith("APPLIED")),
        "unsupported_formats": sum(1 for e in entries if e["stages"]["parsing"] == "UNSUPPORTED_FORMAT"),
        "empty_files": sum(1 for e in entries if e["stages"]["parsing"] == "EMPTY_FILE"),
        "sharepoint_resolution_failures": sum(1 for e in entries if e["failure_stage"] == "resolution"),
        "retrieval_failures": sum(1 for e in entries if e["failure_stage"] == "retrieval"),
        "parsing_failures": sum(1 for e in entries if e["failure_stage"] == "parsing"),
        "template_matching_failures": sum(1 for e in entries if e["failure_stage"] == "template_matching"),
        "metadata_extraction_failures": sum(1 for e in entries if e["failure_stage"] == "metadata_extraction"),
        "retryable_failures": sum(1 for e in entries if e["overall_status"] == FAILED and e["retryable"]),
    }
    checks = {
        "total_equals_processed_plus_pending_plus_failed": (
            metrics["total_inventory_documents"]
            == metrics["successfully_processed"] + metrics["pending"] + metrics["failed"]
        ),
        "every_processed_document_completed_template_matching": all(
            e["stages"]["template_matching"] in TEMPLATE_EXECUTED for e in processed),
        "every_processed_agreement_completed_metadata_extraction": all(
            e["stages"]["metadata_extraction"] == "COMPLETED"
            for e in processed if e["document_type"] == AGREEMENT),
        "every_processed_non_agreement_skipped_by_document_type": all(
            e["stages"]["metadata_extraction"] == SKIPPED_BY_DOCUMENT_TYPE
            for e in processed if e["document_type"] != AGREEMENT),
        "failure_stage_counts_equal_failed": (
            sum(metrics[k] for k in ("sharepoint_resolution_failures", "retrieval_failures",
                                     "parsing_failures", "template_matching_failures",
                                     "metadata_extraction_failures")) == metrics["failed"]
        ),
    }
    return {"metrics": metrics, "checks": checks}


def load_sources(output_dir, documents=None):
    output_dir = Path(output_dir)
    if documents is None:
        path = output_dir / "sharepoint_results.json"
        documents = {}
        if path.is_file():
            with path.open(encoding="utf-8") as handle:
                documents = json.load(handle).get("documents", {})
    rows = []
    resolution = output_dir / "sharepoint_inventory_resolution.csv"
    if resolution.is_file():
        with resolution.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    return documents, rows


def write_reconciliation_report(output_dir, documents=None):
    """Write sharepoint_reconciliation_report.csv/.txt and per-document stage CSV."""
    output_dir = Path(output_dir)
    documents, rows = load_sources(output_dir, documents)
    entries = collect(documents, rows)
    report = reconcile(entries)

    def atomic(path, write):
        temporary = path.with_name(path.name + ".tmp")
        with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
            write(handle)
        os.replace(temporary, path)

    def write_summary(handle):
        writer = csv.writer(handle)
        writer.writerow(["Metric", "Value"])
        for key, value in report["metrics"].items():
            writer.writerow([key, value])
        writer.writerow([])
        writer.writerow(["Check", "Passed"])
        for key, value in report["checks"].items():
            writer.writerow([key, value])

    def write_stages(handle):
        from src.sharepoint.source_links import load_source_links, source_link
        links = load_source_links(output_dir / "sharepoint_source_links.json")
        writer = csv.writer(handle)
        writer.writerow(["DocumentID", "ContractID", "Name", "Classtype", "DocumentType", "OverallStatus",
                         "FailureStage", "FailureReason", "Retryable", *[s.title().replace("_", "") for s in STAGES],
                         "TemplateIdentifier", "TemplateScore", "SourceLinkStatus", "SharePointWebUrl",
                         "SharePointDriveId", "SharePointItemId"])
        for e in entries:
            result = e["result"] or {}
            template = result.get("template_matching") or {}
            link = source_link((result.get("sharepoint") or {}).get("unique_id") or e["row"].get("UniqueId"), links)
            writer.writerow([
                e["document_id"], result.get("contract_id", e["row"].get("ContractID", "")),
                result.get("name") or e["row"].get("Name", ""),
                result.get("classtype") or e["row"].get("Classtype", ""), e["document_type"] or "",
                e["overall_status"], e["failure_stage"] or "", e["failure_reason"], e["retryable"],
                *[e["stages"][s] for s in STAGES],
                template.get("template_identifier") or "", template.get("match_score") or "",
                link["status"], link["web_url"] or "", link["drive_id"] or "", link["item_id"] or "",
            ])

    atomic(output_dir / "sharepoint_reconciliation_report.csv", write_summary)
    atomic(output_dir / "sharepoint_document_stages.csv", write_stages)
    with (output_dir / "sharepoint_reconciliation_report.txt").open("w", encoding="utf-8") as handle:
        handle.write("SHAREPOINT PROCESSING RECONCILIATION\n" + "=" * 72 + "\n")
        for key, value in report["metrics"].items():
            handle.write(f"{key}: {value}\n")
        handle.write("\nChecks:\n")
        for key, value in report["checks"].items():
            handle.write(f"- {key}: {'PASS' if value else 'FAIL'}\n")
        failures = Counter((e["failure_stage"], e["failure_reason"][:80]) for e in entries
                           if e["overall_status"] == FAILED)
        handle.write("\nFailures by stage and reason:\n")
        for (stage_name, reason), count in failures.most_common():
            handle.write(f"- {stage_name}: {reason} ({count})\n")
    return report


if __name__ == "__main__":
    from config.settings import OUTPUT_FOLDER
    result = write_reconciliation_report(OUTPUT_FOLDER / "sharepoint")
    print(json.dumps(result, indent=2))
